# Enterprise Context prototype

**Prototype for evaluation only. Not production ready.** Please read [PROTOTYPE-NOTICE.md](PROTOTYPE-NOTICE.md) first.

This web app runs on MongoDB. It holds a library of 20 documents (4 FCU specifications plus 16 simulated documents), turns them into a knowledge graph with search, and answers these kinds of question:

* What is affected if a rule changes?
* Which documents contradict each other?
* What is missing before a product goes live?
* What did we believe on a given date?
* Which passages and facts should an AI agent be given?

Edit a document in the browser, click "Ingest changes", and every view updates.

## Contents

| Path | What it is |
|---|---|
| `guide/Implementation Guide.md` | How the prototype works, and how to build the production version |
| `guide/Architecture Blueprint.html` | Interactive architecture diagram. Open it in a browser and use Print to save a PDF |
| `app.py`, `web/`, `poc/` | The prototype: web app, extraction, storage and queries |
| `docs/v1`, `docs/v2` | Sample documents and a bi-weekly change drop |

## Run it (Docker, about 2 minutes on first start)

```
docker compose up -d            # local MongoDB container + the app
docker compose logs -f app      # wait for "Enterprise Context prototype on http://localhost:8000"
```

Open http://localhost:8000. Both ports are bound to 127.0.0.1, so they can't be reached from other machines.

## Run it without Docker for the app

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d mongodb    # or set MONGODB_URI to your own cluster
python app.py
```

## Check it

```
python selftest.py                        # engine checks, no database needed
docker compose exec app python smoke_test_app.py   # end-to-end checks (edits the library, then resets it)
```

## Optional: embeddings and an LLM

There are no built-in endpoints. To use your own approved models, copy `.env.example` to `.env`, fill in `EMBED_*` and/or `LLM_*`, then run `docker compose up -d` again. Without them, the app uses a local keyword embedder, and the Ask page shows retrieved passages and facts instead of a written answer.
