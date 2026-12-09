#!/usr/bin/env python3
"""Offline self-test: runs the full demo (v1 ingest, v2 change drop) against the in-memory stand-in and asserts
the expected outcomes. Run it before the customer demo:  python selftest.py      (no MongoDB needed)
Then run the same steps against real MongoDB with run_demo.sh."""
import datetime as dt, os, sys, tempfile
os.environ["POC_OFFLINE_DB"] = os.path.join(tempfile.mkdtemp(), "selftest.pkl")
from poc.store import connect, ingest
from poc import queries as Q
from poc.search import HashEmbedder

D = dt.datetime.fromisoformat
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   ({detail})" if detail and not cond else ""))


db = connect(offline=True)
emb = HashEmbedder()
quiet = lambda *a, **k: None
print("v1 ingest (20 docs)")
r1, s1 = ingest(db, "docs/v1", as_of=D("2026-10-20"), embedder=emb, log=quiet)
check("20 sources ingested", s1["sources"] == 20, s1)
check("graph has >100 entities and >500 edges",
      db.entities.count_documents({}) > 100 and db.edges.count_documents({}) > 500)
check("every chunk has an embedding", db.chunks.count_documents({"embedding": {"$exists": False}}) == 0)
_, s1b = ingest(db, "docs/v1", as_of=D("2026-10-21"), embedder=emb, log=quiet)
check("re-ingesting unchanged docs is a no-op (hash skip)", s1b["sources"] == 0, s1b)

print("Scenario 1: impact of the UCL 'Refer' manager-review rule")
imp = Q.impact(db, "status:refer", 3)
ids = {i["entity"]: i["hop"] for i in imp["impacted"]}
check("hop 1 reaches UCL and PL", ids.get("product:ucl") == 1 and ids.get("product:pl") == 1, ids)
check("reaches FCU completion gate and MOM decision D1", "rule:fcu-manager/fcu-completion-gate" in ids
      and "decision:mom-2026-10-15-d1" in ids)
check("reaches the FCU Manager module at hop 3", ids.get("module:fcu-manager") == 3, ids.get("module:fcu-manager"))
check("docs to review include catalogue + fcu_Manager.yaml",
      {"enterprise/product_catalogue.md", "platforms/fcu_Manager.yaml"} <= {d["sourceId"] for d in imp["docs_to_review"]})
imp2 = Q.impact(db, "topic:sfdc-create-fcu", 3)
ids2 = {i["entity"]: i["hop"] for i in imp2["impacted"]}
check("SFDC_CREATE_FCU change reaches fcu-service (1), LoanGuard + Prism (2)",
      ids2.get("service:fcu-service") == 1 and ids2.get("platform:loanguard") == 2 and ids2.get("platform:prism") == 2, ids2)

print("Scenario 4: same event, two producers (CC vs CDS)")
fl = Q.flow_disagreements(db)
check("fcu-service trigger: CDS vs Credit Central resolved via PART_OF",
      any(f["receiver"] == "service:fcu-service" and f["detail"] == "service:crx-credit-decision-service PART_OF platform:credit-central" for f in fl))
check("no business-rule conflicts in v1", Q.conflicts(db) == [], Q.conflicts(db))

print("Scenario 5: integration gaps")
tg = Q.transport_gaps(db)
check("5 documented hops with UNKNOWN transport (Sampler/Agency/Manager specs)", len(tg) == 5, len(tg))

print("Scenario 3 (v1): gaps")
g = {x["product"]: x for x in Q.gaps(db)}
check("Gold Loan PLANNED: route, allocation and manager review missing",
      g["product:gold-loan"]["missing_rules"] == ["FCU_ROUTE", "ALLOCATION_MODEL", "MANAGER_REVIEW_ON"])

print("Scenario 2: v2 change drop (3 changed docs)")
r2, s2 = ingest(db, "docs/v2", as_of=D("2026-11-20"), embedder=emb, log=quiet)
check("only the 3 changed docs are re-processed", s2["sources"] == 3, s2)
ch = {(c["change"], c["key"]) for c in Q.changes(db, r2)}
check("Gold Loan PLANNED edge closed, PILOT added",
      ("edge_closed", "product:gold-loan|LIFECYCLE|lifecycle:planned") in ch and
      ("edge_added", "product:gold-loan|LIFECYCLE|lifecycle:pilot") in ch)
check("UCL Refer: catalogue evidence removed, edge stays open (fcu_Manager.yaml still says it)",
      ("evidence_removed", "product:ucl|MANAGER_REVIEW_ON|status:refer") in ch)
st = Q.stale_assertions(db, r2)
check("fcu_Manager.yaml flagged as possibly stale",
      any(s["edge"] == "product:ucl|MANAGER_REVIEW_ON|status:refer" and s["stillAssertedBy"] == ["platforms/fcu_Manager.yaml"] for s in st))
cf = Q.conflicts(db)
check("conflict: UCL manager review triggers differ (catalogue vs fcu_Manager.yaml)",
      any(c["entity"] == "product:ucl" and c["rel"] == "MANAGER_REVIEW_ON" for c in cf), cf)
check("nothing deleted: closed edges are kept", db.edges.count_documents({"validTo": {"$ne": None}}) >= 3)

print("Scenario 3 (v2): Gold Loan gaps")
g = Q.gaps(db, "product:gold-loan")[0]
check("Gold Loan now PILOT and HIGH severity: manager review still missing",
      g["lifecycle"] == "lifecycle:pilot" and g["severity"] == "HIGH" and g["missing_rules"] == ["MANAGER_REVIEW_ON"], g)
texts = " ".join(c["text"] for c in g["open_items_in_text"])
check("open items found in text: LEO gold triggers not built, manager triggers not defined",
      "not built" in texts and "not defined" in texts)

print("Scenario 6: docs vs code drift")
dr = Q.topic_drift(db)
check("SC_DOCUMENT_UPLOADED: code still uses it, docs renamed it",
      any(d["topic"] == "SC_DOCUMENT_UPLOADED" and d["issue"].startswith("code still") for d in dr), dr)
check("SC_FCU_DOCUMENT_UPLOADED: in docs, not in code",
      any(d["topic"] == "SC_FCU_DOCUMENT_UPLOADED" and d["issue"] == "in docs, not in code" for d in dr))
cd = Q.code_doc_drift(db)
check("Gold Loan Prism-only not in prism.only.products config", any(c["product"] == "product:gold-loan" for c in cd))

print("Time travel")
before = {(e["rel"], e["dst"]) for e in Q.facts(db, "product:gold-loan", D("2026-11-01"))}
now = {(e["rel"], e["dst"]) for e in Q.facts(db, "product:gold-loan")}
check("Gold Loan as of 2026-11-01 = PLANNED; now = PILOT",
      ("LIFECYCLE", "lifecycle:planned") in before and ("LIFECYCLE", "lifecycle:pilot") in now
      and ("LIFECYCLE", "lifecycle:planned") not in now)
ucl_old = [e for e in Q.facts(db, "product:ucl", D("2026-11-01")) if e["dst"] == "status:refer"][0]
check("UCL Refer as of 2026-11-01 was asserted by the catalogue too",
      "enterprise/product_catalogue.md" in {x["sourceId"] for x in ucl_old["evidenceAt"]})

print("GraphRAG context pack")
pk = Q.context_pack(db, "Which Agency statuses send a UCL case to FCU Manager review?", emb, offline=True)
check("passages come from fcu_Manager.yaml", any(p["sourceId"] == "platforms/fcu_Manager.yaml" for p in pk["passages"]))
check("graph facts include UCL MANAGER_REVIEW_ON", any(f["fact"].startswith("product:ucl MANAGER_REVIEW_ON") for f in pk["graph_facts"]))

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
