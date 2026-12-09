# Enterprise Context: implementation guide

**Prototype notice.** This guide describes a prototype built for evaluation. It is not production ready, and it is not a supported product. "Production-readiness gaps" (section 8) lists what must change before production use. See also PROTOTYPE-NOTICE.md.

## 1. Purpose

Product, engineering and QA teams today spend 1–2 days gathering business context by hand. It is spread across specs, PRDs, meeting notes and tickets, and it is often stale or contradictory. The target is to cut that effort by 70–80% for questions such as:

* What is affected if this rule changes?
* How does this product journey work?
* What is missing before a product goes live?

The prototype shows that one MongoDB database can hold the documents, a knowledge graph built from them and the search indexes over them. It keeps all three consistent as documents change, and every answer can be traced to a source file, version and sentence.

The architecture, the build path and who owns each part are shown in `guide/Architecture Blueprint.html`. Open it in a browser and use the Phase and Trace buttons.

## 2. What the prototype demonstrates

| Question | How it is answered | Where in the app |
|---|---|---|
| If we change rule X, what is affected? | Reverse `$graphLookup` over typed links, up to 3 hops, plus the owners of every document to re-read | Impact |
| Where does each rule come from? | Each link stores every source that states it, with version and exact quote | Explore |
| Do our documents contradict each other? | Business-rule links are grouped by source and compared | Quality |
| What is missing before a product goes live? | Required-rule checklist per product, by lifecycle stage | Quality |
| Do the documents match the code? | Links derived from a code map compared with links from documents | Quality |
| What changed in this drop, and who must act? | Versioned ingest: hash check, evidence diff, change log, stale-document alerts, live feed through a change stream | Library, Changes |
| What did we believe on a given date? | Start and end dates on every link and every piece of evidence | "As of" date in the header |
| Which context should an AI agent get? | Hybrid search (`$vectorSearch` + `$search`), then a 2-hop graph expansion, returned as a context pack with sources | Ask |

## 3. Architecture

Five layers sit on one database:

1. **Sources.** Specifications (YAML and Markdown), PRDs, product catalogues, meeting notes and a code map. In the prototype these are files in a folder.
2. **Ingest and extract.** Unchanged files are detected and skipped. Structured fields are parsed, names are resolved to entity IDs, and the result is compared with what each file said last time.
3. **MongoDB.** Seven collections, plus indexes for graph traversal, full-text search and vector search.
4. **Access.** A JSON API with named operations (impact, explore, quality, changes, context pack), and a change stream that drives alerts.
5. **Users.** The web app today. In production, AI agents through an MCP server and the existing portals.

### 3.1 Collections

| Collection | One document is | Used for |
|---|---|---|
| `sources` | One file, with its hash and current version | Change detection |
| `source_versions` | The full text of every version ingested | Diffs and audit |
| `entities` | One thing: product, module, service, topic, status, decision and so on | Graph nodes |
| `edges` | One relationship, with its evidence | Graph links |
| `chunks` | A text passage, the entities it mentions and an embedding | Search and LLM context |
| `change_log` | One change: link opened or closed, evidence retired | Alerts, live feed, history |
| `runs` | One ingest run, with counts and parse errors | Run history |

### 3.2 A link is a document, and its evidence says who states it

```
{
  _id: "piramal|product:ucl|MANAGER_REVIEW_ON|status:refer|0",
  tenant: "piramal", src: "product:ucl", rel: "MANAGER_REVIEW_ON", dst: "status:refer",
  kind: "CLAIM",                                   // STRUCT | CLAIM | SOFT
  impFrom: "status:refer", impTo: "product:ucl",   // impact direction, followed by $graphLookup
  evidence: [
    { sourceId: "platforms/fcu_Manager.yaml", origin: "structured", confidence: "OBSERVED",
      quote: "PL & UCL: managerReviewTriggers [Suspect Fraud, Negative, Refer]", sourceVersion: 1 }
  ],
  retiredEvidence: [ { sourceId: "enterprise/product_catalogue.md", retiredAt: ISODate("2026-11-20") } ],
  validFrom: ISODate("2026-10-20"), validTo: null
}
```

* **STRUCT** links come from structure: YAML fields, tables and the code map (for example, a service publishes a topic).
* **CLAIM** links are business rules, such as routing, allocation, manager-review triggers and lifecycle. Sources can disagree about these, and that is what the conflict check looks for.
* **SOFT** links come from a one-line mention in prose. They mean "re-read this", and they do not cascade through impact analysis.

### 3.3 Design rules to keep in production

* **A closed ontology** (`poc/ontology.py`): a fixed list of entity types and relationships. New types are added on purpose, which keeps queries predictable.
* **Evidence on every link**: who states it, in which version, with the exact sentence.
* **Close, never delete**: when no source states a link any more, it gets `validTo`. History, audit and time travel come from this.
* **Mentions don't cascade**: only STRUCT and CLAIM links chain through impact, which keeps 3–4-hop answers small and explainable.

### 3.4 Indexes

* `edges {tenant, impFrom, rel, validTo}`: the field `$graphLookup` follows. This is the most important index.
* `edges {tenant, src, rel, validTo}` and `{tenant, dst, rel, validTo}`: neighbourhood and fact lookups.
* `edges {tenant, evidence.sourceId, validTo}`: the per-source comparison during ingest.
* `chunks`: a vector index `chunks_vector` (filters: tenant, current, entities) and a full-text index `chunks_text`.

The app creates all of them at startup. `setup_indexes.py` does the same from the command line.

## 4. How ingest works

For each run (`poc/store.py`, `ingest()`):

1. **Change detection.** Each file's hash is compared with the stored one, and unchanged files are skipped. New, modified and deleted files are recorded, and every version's text is stored in `source_versions`.
2. **Definitions.** Each file declares the entities it defines (modules, journeys, APIs, topics and so on) together with their aliases. The glossary adds more aliases.
3. **Resolution.** Every name and acronym is mapped to one entity ID (`poc/resolver.py`), so "CC", "Credit Central" and "CCOS" become one node. Short or `=`-prefixed aliases are case-sensitive, and alias collisions are reported.
4. **Extraction** (`poc/extract.py`). YAML structure, Markdown tables, JSON and text mentions become links with evidence, and passages become chunks.
5. **Evidence comparison.** For each changed file, the links it states now are compared with the links it stated before:
   * Links it still states keep their evidence.
   * Links it no longer states have their evidence moved to `retiredEvidence`.
   * A link with no remaining evidence is closed (`validTo`).
   * New links are opened (`validFrom`).
6. **Change log.** Every change is written to `change_log`, and a change stream pushes it to the live feed.
7. **Stale check.** If a business rule lost one source but another source still states it, the remaining source is flagged as possibly stale.

Files that fail to parse are reported in the run, and the last good version is kept.

## 5. How the main queries work

All queries are in `poc/queries.py`. The same queries in plain MQL are in `queries.mongodb.js`.

* **Impact.** One aggregation on `entities` with two `$graphLookup` stages. The first follows STRUCT and CLAIM links through `impFrom` → `impTo` for up to 3 hops, filtered by relationship type and date. The second collects SOFT mentions of anything in that chain, one hop only. `$unwind` and `$replaceRoot` return one row per link, which avoids the 16 MB document limit.
* **Conflicts.** For each product and rule type, current evidence is grouped by source, and the sources' values are compared.
* **Gaps.** Each product is checked against the rules its lifecycle requires (`REQUIRED_PRODUCT_CLAIMS` in the ontology), and open-item sentences found in the text are added.
* **Drift.** Links from the code map are compared with links from documents.
* **Time travel.** Every query takes an optional date and adds "`validFrom` ≤ date and (`validTo` is null or > date)".
* **Context pack (Ask).** `$vectorSearch` and `$search` run on `chunks`, and the two lists are merged by reciprocal rank fusion in application code. The entities in the top passages are then expanded 2 hops with `$graphLookup`, so the result holds passages and exact facts, each with its source.

## 6. Running the prototype

Requirements: Docker Desktop, plus Python 3.9 or later if you run the app outside Docker. Ports 8000 and 27017 must be free. The first start needs internet access to pull images and packages.

* `docker compose up -d` starts a local MongoDB container (with search) and the app. Then open http://localhost:8000.
* `POC_OFFLINE=1 python app.py` runs the same UI against an in-memory stand-in, for trying the UI without a database. It is for testing only.
* `python selftest.py` runs the engine checks. `python smoke_test_app.py` runs end-to-end checks against a running app; it edits the library and then resets it.
* `run_demo.sh` and `demo.py` provide the same scenarios from the command line.

### 6.1 Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MONGODB_URI` | local container | Database connection, used by `python app.py` |
| `POC_DB` | `enterprise_context` | Database name |
| `POC_TENANT` | `piramal` | Tenant value stored on every record |
| `EMBED_API_KEY`, `EMBED_BASE_URL`, `EMBED_MODEL` | not set | Optional embedding endpoint; all three are required |
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | not set | Optional OpenAI-compatible chat endpoint; all three are required |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Address and port the app listens on |
| `POC_OFFLINE` | not set | `1` uses the in-memory stand-in |

There are no built-in endpoints or keys. The embedding endpoint must accept `POST {base}/embeddings` with `{"input": [...], "model": ..., "input_type": "document" | "query"}` and return `{"data": [{"embedding": [...]}]}`. After the embedding model changes, the app re-embeds existing chunks and rebuilds the vector index for the new dimensions.

## 7. Building the production version

Each step ends with something users can try.

1. **Agree the ontology** (1–2 workshops). Start from `poc/ontology.py`: about 20 entity types, about 15 structural relationships and 4–6 business-rule relationships. Keep the list closed and versioned.
2. **Make the glossary the master alias list, with a named owner.** Every acronym and system name gets an entity ID and its aliases. This affects link quality more than any other step.
3. **Connect the structured sources first.** Pull specs, OpenAPI files and configuration (Kafka topics, feature flags) from your repositories. Extend the existing parsers to map them to the ontology. This produces most structural links with no LLM.
4. **Add LLM extraction for prose** (meeting notes, PRDs, post-mortems):
   * Constrain the model to the ontology and to existing entity IDs.
   * Store its output as `origin: llm, confidence: INFERRED`.
   * Send it to SME review before it counts in conflict checks.
5. **Choose what to store and what to fetch live.** Store specs, PRDs and decisions. Fetch fast-changing items, such as tickets, live through the agent's tools.
6. **Run ingest in CI/CD on each release.** Keep the hash check, evidence comparison, change log and close-not-delete rule as they are.
7. **Route alerts.** A change stream on `change_log` notifies document owners (for example in Teams or Jira) and opens an SME task for stale rules and conflicts.
8. **Expose the context layer to agents.** Build an MCP server with a few read-only tools (impact, explore, context pack) on top of the query layer. Give each tool a tight scope.
9. **Add security.** Use SSO for users and a read-only database role for the app and the MCP server. Connect over a private network, and store an access label on each source that every query filters on.
10. **Measure.** Before the pilot starts, agree 10–20 real PM questions with expected answers and sources, and score every release against them. Time 2–3 research tasks with and without the tool to check the 70–80% target.
11. **Scale test.** Run `python bench.py --nodes 200000 --fanout 4` on the target cluster tier. Then re-run with your real link distribution and hop counts.

Reuse as is: the data model, indexes, queries, versioned ingest, the structured parsers and the tests. Build new: the source connectors, LLM extraction with review, the MCP server, SSO and permissions, alert routing, and the scored question set.

## 8. Production-readiness gaps

These are known limits of the prototype. Each one must be closed, or explicitly accepted, before production use.

| Area | Prototype today | Needed for production |
|---|---|---|
| Authentication and access | None. Binds to 127.0.0.1 by default. `tenant` is the only data separation | SSO, roles, an access label per source enforced in every query, audit of user actions |
| Transport security | Plain HTTP | TLS everywhere, private network to the database |
| Secrets | Environment variables or a local `.env` file | A secrets manager, rotation, no secrets on disk |
| Web server | Python standard-library HTTP server, single process. A lock serialises writes | A hardened service behind a gateway, designed for concurrent users |
| Ingest | Runs inside the web request, with no job queue or retries. Not tested for failure mid-run | A background job in CI/CD, with retries, idempotency checks and monitoring |
| Extraction | Rule-based. Prose produces mentions only | LLM extraction constrained to the ontology, with SME review |
| Sources | A local folder | Connectors to the agreed systems, with their permissions |
| Search | Entity search uses a regex. Hybrid ranking is merged in application code. Ask ignores the "As of" date | A full-text index for entity search, ranking tuned on the question set, date-aware retrieval if needed |
| Input handling | YAML/JSON validation, path checks and a 5 MB request limit | Full input validation, upload scanning, rate limiting |
| Offline mode | `POC_OFFLINE=1` stores data in a local pickle file | Testing only. Never load a file you did not create |
| Containers | Images use `latest` tags, and packages install at container start | Pinned image versions, built images, health checks for the app |
| Operations | Console logs only, no backups configured | Logging, metrics and alerting, backup and retention matching your audit policy |
| Data | 4 real specs and 16 simulated documents | Real sources only |
| Testing | Engine self-test and end-to-end checks on sample data | Scored question set, load test on your cluster tier, security review |

## 9. Repository layout

```
app.py                    web app + JSON API (library, ingest, impact, explore, changes, quality, ask, live feed)
web/                      single-page UI (plain HTML/CSS/JS, no build step, no external scripts)
poc/ontology.py           closed ontology and impact direction rules
poc/resolver.py           alias-based entity resolution
poc/extract.py            YAML / Markdown / text / JSON -> entities, links, chunks
poc/pipeline.py           two-pass definition and resolution, tolerant file loading
poc/store.py              collections, indexes, versioned evidence-based ingest
poc/queries.py            impact, conflicts, gaps, drift, time travel, context pack, explorer helpers
poc/search.py             optional embedding endpoint or local embedder, hybrid search
poc/minimongo.py          in-memory stand-in for tests and offline mode only
ingest.py, demo.py        command-line ingest and scenarios (run_demo.sh runs them in order)
setup_indexes.py          creates the database and search indexes
watch.py                  change-stream listener that prints an impact report
queries.mongodb.js        the same queries in plain MQL, for mongosh
bench.py                  synthetic $graphLookup scale test (uses a separate database)
selftest.py               engine checks, no database needed
smoke_test_app.py         end-to-end checks against the running app
docker-compose.yml        local MongoDB container + the app, bound to 127.0.0.1
docs/v1, docs/v2          sample documents and a change drop (the app works on a copy in ./workspace)
guide/                    this guide and the architecture blueprint
```
