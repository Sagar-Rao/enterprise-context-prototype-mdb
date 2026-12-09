"""Tiny in-memory stand-in for the pymongo subset this PoC uses, so the SAME ingest and query code can be
smoke-tested without a database (python selftest.py / --offline). It is NOT a MongoDB replacement:
use a real MongoDB / Atlas Local for the customer demo. Supported: find/insert/update (with $set, $setOnInsert,
$push, $pull, $addToSet) and aggregate stages $match, $graphLookup, $unwind, $lookup, $project, $addFields, $sort,
$group, $limit, $count, $replaceRoot."""
import copy, itertools, pickle
from pathlib import Path

_MISSING = object()
_ids = itertools.count(1)


def _get(doc, path):
    cur = [doc]
    for part in path.split("."):
        nxt = []
        for c in cur:
            if isinstance(c, list):
                for x in c:
                    if isinstance(x, dict) and part in x:
                        nxt.append(x[part])
            elif isinstance(c, dict) and part in c:
                nxt.append(c[part])
        cur = nxt
    return cur


def _get_expr(doc, path):
    """Aggregation-expression semantics: "$a.b" over an array of subdocs yields an array."""
    cur, arr = doc, False
    for part in path.split("."):
        if isinstance(cur, list):
            arr = True
            cur = [x.get(part) for x in cur if isinstance(x, dict) and part in x]
            cur = [y for x in cur for y in (x if isinstance(x, list) else [x])] if any(isinstance(x, list) for x in cur) else cur
        elif isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        else:
            return None
    return cur


def _vals(doc, path):
    out = []
    for v in _get(doc, path):
        out.extend(v if isinstance(v, list) else [v])
        if isinstance(v, list):
            out.append(v)
    return out


def _cmp_ok(v, op, arg):
    try:
        return {"$gt": lambda: v > arg, "$gte": lambda: v >= arg, "$lt": lambda: v < arg, "$lte": lambda: v <= arg}[op]()
    except TypeError:
        return False


def match(doc, q):
    for k, cond in q.items():
        if k == "$or":
            if not any(match(doc, c) for c in cond):
                return False
            continue
        if k == "$and":
            if not all(match(doc, c) for c in cond):
                return False
            continue
        vals = _vals(doc, k)
        if isinstance(cond, dict) and any(c.startswith("$") for c in cond):
            for op, arg in cond.items():
                if op == "$in":
                    ok = any(v in arg for v in vals) or (None in arg and not vals)
                elif op == "$nin":
                    ok = not any(v in arg for v in vals) and not (None in arg and not vals)
                elif op == "$ne":
                    ok = (arg not in vals) if not (arg is None) else any(v is not None for v in vals)
                elif op == "$exists":
                    ok = bool(vals) == bool(arg)
                elif op == "$elemMatch":
                    ok = any(isinstance(v, dict) and match(v, arg) for v in vals)
                elif op == "$size":
                    ok = any(isinstance(v, list) and len(v) == arg for v in _get(doc, k))
                elif op == "$regex":
                    import re
                    ok = any(isinstance(v, str) and re.search(arg, v, re.I if "i" in cond.get("$options", "") else 0) for v in vals)
                elif op == "$options":
                    ok = True
                else:
                    ok = any(_cmp_ok(v, op, arg) for v in vals if v is not None)
                if not ok:
                    return False
        else:
            if cond is None:
                if any(v is not None for v in vals):
                    return False
            elif cond not in vals:
                return False
    return True


def _expr(doc, e):
    if isinstance(e, str) and e.startswith("$"):
        return copy.deepcopy(_get_expr(doc, e[1:]))
    if isinstance(e, dict) and len(e) == 1 and next(iter(e)).startswith("$"):
        op, arg = next(iter(e.items()))
        if op == "$size":
            v = _expr(doc, arg)
            return len(v or [])
        if op == "$concat":
            return "".join(str(_expr(doc, a)) for a in arg)
        if op == "$ifNull":
            v = _expr(doc, arg[0])
            return v if v is not None else _expr(doc, arg[1])
        if op == "$setUnion":
            out = []
            for a in arg:
                for x in _expr(doc, a) or []:
                    if x not in out:
                        out.append(x)
            return out
        if op == "$map":
            arr = _expr(doc, arg["input"]) or []
            name = arg.get("as", "this")
            return [_expr({**doc, name: x}, arg["in"].replace("$$" + name, "$" + name) if isinstance(arg["in"], str) else arg["in"]) for x in arr]
        if op == "$concatArrays":
            return [x for a in arg for x in (_expr(doc, a) or [])]
        if op == "$literal":
            return arg
        raise NotImplementedError(op)
    if isinstance(e, dict):
        return {k: _expr(doc, v) for k, v in e.items()}
    if isinstance(e, list):
        return [_expr(doc, x) for x in e]
    return e


def _set_path(doc, path, value):
    parts = path.split(".")
    cur = doc
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


class Cursor:
    """One-shot and always truthy, like a pymongo cursor (so offline tests catch double-iteration bugs)."""
    def __init__(self, docs):
        self._it = iter(docs)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._it)


class Collection:
    def __init__(self, name):
        self.name, self.docs = name, []

    # ---- writes
    def create_index(self, *a, **k):
        return "noop"

    def insert_one(self, doc):
        doc = copy.deepcopy(doc)
        doc.setdefault("_id", next(_ids))
        if any(d["_id"] == doc["_id"] for d in self.docs):
            raise ValueError("duplicate _id " + str(doc["_id"]))
        self.docs.append(doc)
        return type("R", (), {"inserted_id": doc["_id"]})

    def insert_many(self, docs):
        for d in docs:
            self.insert_one(d)

    def _apply(self, doc, upd, inserting=False):
        for op, fields in upd.items():
            for k, v in fields.items():
                if op == "$set" or (op == "$setOnInsert" and inserting):
                    _set_path(doc, k, copy.deepcopy(v))
                elif op == "$push":
                    doc.setdefault(k, []).append(copy.deepcopy(v))
                elif op == "$addToSet":
                    arr = doc.setdefault(k, [])
                    for x in (v["$each"] if isinstance(v, dict) and "$each" in v else [v]):
                        if x not in arr:
                            arr.append(copy.deepcopy(x))
                elif op == "$pull":
                    doc[k] = [x for x in doc.get(k, []) if not (match(x, v) if isinstance(v, dict) else x == v)]
                elif op == "$setOnInsert":
                    pass
                else:
                    raise NotImplementedError(op)

    def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if match(d, q):
                self._apply(d, upd)
                return type("R", (), {"matched_count": 1, "upserted_id": None})
        if upsert:
            new = {k: v for k, v in q.items() if not k.startswith("$") and not isinstance(v, dict)}
            self._apply(new, upd, inserting=True)
            r = self.insert_one(new)
            return type("R", (), {"matched_count": 0, "upserted_id": r.inserted_id})
        return type("R", (), {"matched_count": 0, "upserted_id": None})

    def update_many(self, q, upd):
        n = 0
        for d in self.docs:
            if match(d, q):
                self._apply(d, upd)
                n += 1
        return type("R", (), {"modified_count": n})

    # ---- reads
    def _find(self, q=None):
        return [copy.deepcopy(d) for d in self.docs if match(d, q or {})]

    def find(self, q=None, projection=None):
        return Cursor(self._find(q))

    def find_one(self, q=None, projection=None):
        r = self._find(q)
        return r[0] if r else None

    def count_documents(self, q):
        return len(self._find(q))

    def drop(self):
        self.docs = []

    def aggregate(self, pipeline):
        docs = self._find({})
        for st in pipeline:
            (name, spec), = st.items()
            if name in ("$vectorSearch", "$search"):
                raise NotImplementedError(name + " needs Atlas / Atlas Local")
            docs = getattr(self, "_" + name[1:])(docs, spec)
        return Cursor(docs)

    def _match(self, docs, q):
        return [d for d in docs if match(d, q)]

    def _limit(self, docs, n):
        return docs[:n]

    def _count(self, docs, name):
        return [{name: len(docs)}]

    def _sort(self, docs, spec):
        for k, direc in reversed(list(spec.items())):
            docs = sorted(docs, key=lambda d: (lambda v: (v is None, str(v) if not isinstance(v, (int, float)) else v))(_expr(d, "$" + k)),
                          reverse=direc < 0)
        return docs

    def _unwind(self, docs, spec):
        path = (spec if isinstance(spec, str) else spec["path"])[1:]
        out = []
        for d in docs:
            for x in (_get(d, path) or [[]])[0]:
                nd = copy.deepcopy(d)
                _set_path(nd, path, x)
                out.append(nd)
        return out

    def _project(self, docs, spec):
        out = []
        for d in docs:
            if all(v in (0, False) for v in spec.values()):
                nd = copy.deepcopy(d)
                for k in spec:
                    nd.pop(k, None)
            else:
                nd = {"_id": d.get("_id")} if spec.get("_id", 1) not in (0, False) else {}
                for k, v in spec.items():
                    if k == "_id" and v in (0, 1, True, False):
                        continue
                    _set_path(nd, k, _expr(d, "$" + k) if v in (1, True) else _expr(d, v))
            out.append(nd)
        return out

    def _addFields(self, docs, spec):
        for d in docs:
            for k, v in spec.items():
                _set_path(d, k, _expr(d, v))
        return docs

    def _replaceRoot(self, docs, spec):
        return [_expr(d, spec["newRoot"]) for d in docs]

    def _group(self, docs, spec):
        groups = {}
        for d in docs:
            key = _expr(d, spec["_id"])
            hk = repr(key)
            g = groups.setdefault(hk, {"_id": key, "_rows": []})
            g["_rows"].append(d)
        out = []
        for g in groups.values():
            res = {"_id": g["_id"]}
            for f, acc in spec.items():
                if f == "_id":
                    continue
                (op, e), = acc.items()
                vals = [_expr(r, e) for r in g["_rows"]]
                if op == "$push":
                    res[f] = vals
                elif op == "$addToSet":
                    res[f] = []
                    for v in vals:
                        if v not in res[f]:
                            res[f].append(v)
                elif op == "$first":
                    res[f] = vals[0]
                elif op == "$min":
                    res[f] = min(v for v in vals if v is not None)
                elif op == "$max":
                    res[f] = max(v for v in vals if v is not None)
                elif op == "$sum":
                    res[f] = sum(v if isinstance(v, (int, float)) else 0 for v in vals)
                else:
                    raise NotImplementedError(op)
            out.append(res)
        return out

    def _lookup(self, docs, spec):
        other = self.db[spec["from"]]
        for d in docs:
            locals_ = _vals(d, spec["localField"])
            d[spec["as"]] = [o for o in other._find({}) if any(v in locals_ for v in _vals(o, spec["foreignField"]))]
        return docs

    def _graphLookup(self, docs, spec):
        other = self.db[spec["from"]]
        pool = other._find(spec.get("restrictSearchWithMatch", {}))
        maxd = spec.get("maxDepth", 10 ** 9)
        for d in docs:
            start = _expr(d, spec["startWith"])
            frontier = start if isinstance(start, list) else [start]
            seen, results, depth = set(), [], 0
            while frontier and depth <= maxd:
                found = [o for o in pool if o["_id"] not in seen and any(v in frontier for v in _vals(o, spec["connectToField"]))]
                for o in found:
                    seen.add(o["_id"])
                    r = copy.deepcopy(o)
                    if spec.get("depthField"):
                        r[spec["depthField"]] = depth
                    results.append(r)
                frontier = [v for o in found for v in _vals(o, spec["connectFromField"])]
                depth += 1
            d[spec["as"]] = results
        return docs


class Database:
    def __init__(self, path=None):
        self.path, self.cols = path, {}
        if path and Path(path).exists():
            self.cols = pickle.loads(Path(path).read_bytes())
            for c in self.cols.values():
                c.db = self

    def __getitem__(self, name):
        if name not in self.cols:
            c = Collection(name)
            c.db = self
            self.cols[name] = c
        return self.cols[name]

    def __getattr__(self, name):
        if name.startswith("_") or name in ("path", "cols"):
            raise AttributeError(name)
        return self[name]

    def list_collection_names(self):
        return list(self.cols)

    def drop_all(self):
        self.cols = {}

    def save(self):
        if self.path:
            Path(self.path).write_bytes(pickle.dumps(self.cols))
