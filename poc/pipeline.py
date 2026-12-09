"""Database-free pipeline: read a docs folder -> definitions -> resolver -> per-source extraction.
Shared by ingest.py (MongoDB) and selftest.py (offline)."""
from pathlib import Path
from .extract import Doc, define, seed_definitions, build_resolver, extract

PRIORITY = ("enterprise/glossary", "code/", "enterprise/product_catalogue")


EXTS = (".yaml", ".yml", ".md", ".txt", ".json")


def load_docs(folder, errors=None):
    """Read every supported file. Files that fail to parse are reported in `errors` (and keep their last good version)."""
    root = Path(folder)
    docs = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in EXTS or any(part.startswith(".") for part in p.relative_to(root).parts):
            continue
        sid = str(p.relative_to(root)).replace("\\", "/")
        try:
            docs.append(Doc(sid, p.read_text(encoding="utf-8")))
        except Exception as ex:          # YAML/JSON syntax error, bad encoding...
            if errors is None:
                raise
            errors.append({"sourceId": sid, "error": f"{type(ex).__name__}: {str(ex)[:300]}"})
    return sorted(docs, key=lambda d: next((i for i, k in enumerate(PRIORITY) if d.source_id.startswith(k)), 9))


def merge_defs(into, new):
    for k, v in new.items():
        cur = into.get(k)
        if cur is None:
            into[k] = {**v, "aliases": list(v["aliases"]), "definedIn": list(v["definedIn"]), "attrs": dict(v["attrs"])}
            continue
        for a in v["aliases"]:
            if a not in cur["aliases"]:
                cur["aliases"].append(a)
        for s in v["definedIn"]:
            if s not in cur["definedIn"]:
                cur["definedIn"].append(s)
        cur["attrs"].update(v["attrs"])
    return into


def resolve_all(docs, existing_entities=()):
    """Round 1: glossary/code/catalogue (authoritative). Round 2: everything, using the round-1 resolver."""
    defs = seed_definitions()
    for e in existing_entities:
        merge_defs(defs, {e["_id"]: {**e, "attrs": e.get("attrs", {}), "definedIn": e.get("definedIn", [])}})
    for d in docs:
        if d.source_id.startswith(PRIORITY):
            merge_defs(defs, define(d, None))
    res = build_resolver(defs.values())
    for d in docs:
        merge_defs(defs, define(d, res))
        res = build_resolver(defs.values())
    return defs, res


def run(docs, res):
    return {d.source_id: extract(d, res) for d in docs}
