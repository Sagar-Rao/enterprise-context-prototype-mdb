#!/usr/bin/env python3
"""Create B-tree indexes + the Atlas Vector Search and Atlas Search indexes on `chunks`, then wait until queryable.
Works on Atlas and on Atlas Local (docker compose). Re-run after switching embedder (dimensions change)."""
import time
from pymongo.operations import SearchIndexModel
from poc.store import connect, ensure_indexes
from poc.search import get_embedder, search_index_definitions

db = connect()
ensure_indexes(db)
print("B-tree indexes ok:", sorted(db.edges.index_information()))
if "chunks" not in db.list_collection_names():
    db.create_collection("chunks")
emb = get_embedder()
existing = {i["name"]: i for i in db.chunks.list_search_indexes()}
for d in search_index_definitions(emb.dims):
    if d["name"] in existing:
        dims = (existing[d["name"]].get("latestDefinition", {}).get("fields") or [{}])[0].get("numDimensions")
        if d["type"] == "vectorSearch" and dims and dims != emb.dims:
            print(f"  dropping {d['name']} ({dims} dims -> {emb.dims})")
            db.chunks.drop_search_index(d["name"])
            time.sleep(5)
        else:
            print(f"  {d['name']} exists")
            continue
    db.chunks.create_search_index(SearchIndexModel(definition=d["definition"], name=d["name"], type=d["type"]))
    print(f"  created {d['name']} ({d['type']})")
for _ in range(60):
    st = {i["name"]: i.get("queryable") for i in db.chunks.list_search_indexes()}
    if all(st.get(d["name"]) for d in search_index_definitions(emb.dims)):
        print("search indexes queryable:", st)
        break
    time.sleep(3)
else:
    print("search indexes still building (they will catch up):", st)
