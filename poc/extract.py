"""Turn raw documents into (definitions, edges, chunks). Pure Python, no database access.

Pass 1, define(): entity definitions + aliases, used to build the resolver.
Pass 2, extract(): edges (with evidence) and chunks (for vector/text search).
Edges are assertions made by ONE source version. The store merges them across sources and versions."""
import hashlib, json, re
from pathlib import Path
import yaml
from .ontology import GENERIC_ALIASES, TABLE_COLUMNS, EMPTY_VALUES
from .resolver import Resolver

HUBS = {"org", "platform", "product", "variant", "class", "lifecycle", "status", "route", "allocation",
        "concept", "role", "doc"}

# Seed vocabulary for business values used in tables / structured fields
SEED_ENTITIES = [
    ("lifecycle:live", "LIVE", ["=LIVE"]), ("lifecycle:pilot", "PILOT", ["=PILOT"]),
    ("lifecycle:planned", "PLANNED", ["=PLANNED"]), ("lifecycle:retired", "RETIRED", ["=RETIRED"]),
    ("route:loanguard-prism", "LoanGuard + Prism", ["LoanGuard + Prism", "LG + Prism"]),
    ("route:prism-only", "Prism only", ["Prism only", "Prism-only"]),
    ("allocation:branch-mapped", "Branch-mapped", ["Branch-mapped", "branch mapped"]),
    ("allocation:common-queue", "Common queue", ["Common queue"]),
    ("class:secured", "Secured products", ["secured products", "secured product"]),
    ("class:unsecured", "Unsecured products", ["unsecured products", "unsecured product"]),
]


def slug(s):
    s = re.sub(r"\(.*?\)", "", str(s))
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "x"


def etype(eid):
    return eid.split(":", 1)[0]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def content_date(text):
    """Business date of the content (used for staleness): max of verifiedAt / Last reviewed / Version / Date."""
    found = []
    for m in re.finditer(r"(?:verifiedAt|Last reviewed|Version|Date)\s*:?\s*\"?(\d{4}-\d{2}(?:-\d{2})?)", text):
        d = m.group(1)
        found.append(d if len(d) == 10 else d + "-01")
    return max(found) if found else None


class Doc:
    def __init__(self, source_id, text):
        self.source_id = source_id
        self.text = text
        self.kind = Path(source_id).suffix.lower().lstrip(".")
        self.hash = sha(text)
        self.doc_id = "doc:" + source_id
        self.title = Path(source_id).name
        m = re.search(r"^#\s+(.+)$", text, re.M) if self.kind in ("md", "txt") else None
        if m:
            self.title = m.group(1).strip()
        m = re.search(r"^Owner:\s*([^·\n]+)", text, re.M)
        self.owner = m.group(1).strip() if m else None
        self.content_date = content_date(text)
        self.data = None
        if self.kind in ("yaml", "yml"):
            self.data = yaml.safe_load(text) or {}
        elif self.kind == "json":
            self.data = json.loads(text)


# ---------------------------------------------------------------- pass 1: definitions
def _defn(defs, eid, name, aliases=(), source=None, **attrs):
    d = defs.setdefault(eid, {"_id": eid, "type": etype(eid), "name": name, "aliases": [], "attrs": {}, "definedIn": []})
    for a in [name] + list(aliases or []):
        if a and a not in d["aliases"]:
            d["aliases"].append(a)
    d["attrs"].update({k: v for k, v in attrs.items() if v is not None})
    if source and source not in d["definedIn"]:
        d["definedIn"].append(source)
    return d


def seed_definitions():
    defs = {}
    for eid, name, aliases in SEED_ENTITIES:
        _defn(defs, eid, name, aliases)
    return defs


def _clean_aliases(aliases):
    return [a for a in (aliases or []) if isinstance(a, str) and a.lower() not in GENERIC_ALIASES and len(a) > 2]


def _yaml_root(doc, res):
    d = doc.data
    spec = d.get("module") if isinstance(d.get("module"), dict) else d
    name = spec.get("name", Path(doc.source_id).stem)
    known = res.lookup(name) if res else None
    if known:
        rid = known
    elif "module" in d:
        rid = "module:" + slug(name)
    else:
        rid = "platform:" + slug(name)
    return spec, name, rid


def define(doc, res=None):
    """Entity definitions declared by a document (ids + aliases)."""
    defs = {}
    sid = doc.source_id
    _defn(defs, doc.doc_id, doc.title, [Path(sid).name], sid, owner=doc.owner, path=sid, contentDate=doc.content_date)
    if doc.kind == "txt" and "::" in doc.text:
        for line in doc.text.splitlines():
            if line.startswith("#") or " :: " not in line:
                continue
            term, expansion, eid, aliases, desc = [p.strip() for p in line.split(" :: ")]
            _defn(defs, eid, expansion, [a.strip() for a in aliases.split(",")], sid, description=desc, term=term)
    elif doc.kind in ("yaml", "yml"):
        spec, name, rid = _yaml_root(doc, res)
        _defn(defs, rid, name, _clean_aliases(spec.get("aliases")), sid)
        for s in spec.get("services", []) or []:
            sname = re.sub(r"\s*\(ARCHIVED.*$", "", s["name"]).strip()
            _defn(defs, "service:" + slug(sname), sname, [], sid, repo=s.get("repo"), language=s.get("language"),
                  status="ARCHIVED" if "ARCHIVED" in s["name"] else "ACTIVE")
        for sm in spec.get("subModules", []) or []:
            mid = res.lookup(sm["name"]) if res and res.lookup(sm["name"]) else "module:" + slug(sm["name"])
            _defn(defs, mid, sm["name"], _clean_aliases(sm.get("aliases")), sid)
        for p in doc.data.get("products", []) or []:
            pid = res.lookup(p["id"]) if res else None
            if not pid:
                _defn(defs, "variant:" + slug(p["id"]), p["id"], ["=" + p["id"]], sid)
    elif doc.kind == "md":
        for _, header, rows in _md_tables(doc.text):
            if header and header[0].lower() == "product":
                for r in rows:
                    prod = r[0]
                    pid = (res.lookup(prod) if res else None) or "product:" + slug(prod)
                    _defn(defs, pid, prod, [], sid)
                    codes = r[header.index("Scheme codes")] if "Scheme codes" in header else ""
                    for code in re.split(r"[,\s]+", codes):
                        if code and code.lower() not in EMPTY_VALUES and (not res or res.lookup(code) != pid):
                            _defn(defs, "variant:" + slug(code), code, ["=" + code], sid)
        for m in re.finditer(r"^#{2,4}\s+Initiative:\s*(.+)$", doc.text, re.M):
            _defn(defs, "initiative:" + slug(m.group(1)), m.group(1).strip(), [m.group(1).strip()], sid)
        m = re.search(r"\b(INC-[A-Z]+-\d{4}-\d{4})\b", doc.title)
        if m:
            _defn(defs, "incident:" + m.group(1).lower(), m.group(1), ["=" + m.group(1)], sid)
    elif doc.kind == "json":
        for s in doc.data.get("services", []):
            _defn(defs, "service:" + slug(s["name"]), s["name"], [], sid, repo=s.get("repo"))
            for t in s.get("produces", []) + s.get("consumes", []):
                _defn(defs, "topic:" + slug(t), t, ["=" + t], sid)
            for f in s.get("featureFlags", []):
                _defn(defs, "flag:" + slug(f), f, ["=" + f], sid)
            for e in s.get("exposes", []):
                _defn(defs, api_id(e["method"], e["path"]), f'{e["method"]} {e["path"]}', [], sid)
    if doc.kind in ("yaml", "yml", "md", "txt"):
        for m in re.finditer(r"topic:\s*\"?([A-Z][A-Z0-9_]{3,})", doc.text):
            _defn(defs, "topic:" + slug(m.group(1)), m.group(1), ["=" + m.group(1)], sid)
        if doc.kind == "txt":
            for m in re.finditer(r"^DECISION (D\d+):", doc.text, re.M):
                date = re.search(r"^Date:\s*(\S+)", doc.text, re.M)
                _defn(defs, f"decision:mom-{date.group(1) if date else 'x'}-{m.group(1).lower()}", f"MOM decision {m.group(1)}", [], sid)
    return defs


def api_id(method, path):
    path = re.sub(r"\s*\(.*$", "", str(path)).strip()
    return f"api:{method.upper()} {path}"


def build_resolver(entity_docs):
    """Glossary/seed aliases are authoritative; YAML alias lists were already cleaned in define()."""
    res = Resolver()
    for e in entity_docs:
        res.known.add(e["_id"])
        if etype(e["_id"]) == "api":
            continue
        for a in e.get("aliases", []):
            res.add(a, e["_id"])
    return res


# ---------------------------------------------------------------- pass 2: edges + chunks
class Out:
    def __init__(self, doc, res):
        self.doc, self.res = doc, res
        self.edges, self.chunks, self.new_entities = {}, [], {}

    def ent(self, eid, name, **attrs):
        if eid not in self.new_entities:
            self.new_entities[eid] = {"_id": eid, "type": etype(eid), "name": name, "aliases": [], "attrs": attrs,
                                      "definedIn": [self.doc.source_id]}
        return eid

    def edge(self, src, rel, dst, origin, confidence, quote="", **attrs):
        if not src or not dst or src == dst:
            return
        key = f"{src}|{rel}|{dst}"
        ev = {"sourceId": self.doc.source_id, "origin": origin, "confidence": confidence,
              "quote": re.sub(r"\s+", " ", quote or "").strip()[:240]}
        if attrs:
            ev["attrs"] = attrs
        cur = self.edges.get(key)
        if cur is None or _rank(ev) > _rank(cur):
            self.edges[key] = ev

    def mentions(self, anchor, text, rel="REFERS_TO", exclude=()):
        if not text:
            return []
        hits = []
        for s, e, eid, surf in self.res.find(text):
            if eid == anchor or eid in exclude or eid == self.doc.doc_id:
                continue
            r = "REFERENCES" if etype(eid) == "doc" else rel
            line = _sentence(text, s, e)
            self.edge(anchor, r, eid, "mention", "MENTION", line)
            hits.append(eid)
        return hits

    def chunk(self, anchor, path, text):
        text = re.sub(r"[ \t]+", " ", (text or "")).strip()
        if len(text) < 20:
            return
        for i, part in enumerate(_split(text, 1400)):
            self.chunks.append({"anchor": anchor, "path": path, "text": part, "part": i,
                                "entities": [x for x in self.res.ids(part)]})


def _rank(ev):
    from .ontology import ORIGIN_RANK, CONF_RANK
    return (ORIGIN_RANK.get(ev["origin"], 0), CONF_RANK.get(ev["confidence"], 0))


def _sentence(text, s, e):
    a = max(text.rfind(".", 0, s), text.rfind("\n", 0, s)) + 1
    b_candidates = [i for i in (text.find(".", e), text.find("\n", e)) if i != -1]
    b = min(b_candidates) if b_candidates else len(text)
    return text[a:b + 1].strip()


def _split(text, n):
    if len(text) <= n:
        return [text]
    parts, cur = [], ""
    for para in re.split(r"(?<=[.\n])\s+", text):
        if len(cur) + len(para) > n and cur:
            parts.append(cur.strip())
            cur = ""
        cur += para + " "
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _conf(*objs, default="OBSERVED"):
    for o in objs:
        if isinstance(o, dict):
            p = o.get("provenance", o)
            if isinstance(p, dict) and p.get("confidence"):
                return p["confidence"]
    return default


def _endpoints(res, s):
    """Resolve an integration-hop endpoint string, e.g. 'fcu-agency tray (fcu-service / fcu-dashboard-service)'."""
    s = str(s)
    main = re.sub(r"\(.*?\)", "", s).strip()
    paren = " ".join(re.findall(r"\((.*?)\)", s))
    ids = res.ids(main)
    if not ids:
        direct = res.lookup(main)
        ids = [direct] if direct else []
    if not ids and main:
        t = "service" if re.search(r"-(service|web|ui|app)$", main) else "platform"
        ids = [f"{t}:{slug(main)}"]
    hint = [x for x in res.ids(paren) if etype(x) in ("service", "platform", "module")]
    return ids, hint


def extract_yaml(o):
    doc, res = o.doc, o.res
    spec, name, rid = _yaml_root(doc, res)
    d = doc.data
    root_conf = _conf(d, spec)
    for p in (spec.get("platform") or []):
        pid = res.lookup(p)
        if pid:
            o.edge(rid, "PART_OF", pid, "structured", root_conf, f"{name} platform: {p}")
    for fld in ("valueChainPosition", "description"):
        o.mentions(rid, spec.get(fld) or d.get(fld))
        o.chunk(rid, name, f"{name}: {spec.get(fld) or d.get(fld) or ''}")
    for s in spec.get("services", []) or []:
        sname = re.sub(r"\s*\(ARCHIVED.*$", "", s["name"]).strip()
        sidn = "service:" + slug(sname)
        parent = rid if etype(rid) == "platform" else (res.lookup((spec.get("platform") or [None])[0]) or rid)
        if sidn != parent:
            o.edge(sidn, "PART_OF", parent, "structured", root_conf, f"{sname} — {s.get('repo', '')}")
        o.mentions(sidn, s.get("role"))
        o.chunk(sidn, f"{name} > service {sname}", f"Service {sname} ({s.get('repo', '')}): {s.get('role', '')}")
    for sm in spec.get("subModules", []) or []:
        mid = res.lookup(sm["name"]) or "module:" + slug(sm["name"])
        mconf = _conf(sm, default=root_conf)
        o.edge(mid, "PART_OF", rid, "structured", mconf, f"{sm['name']} is a sub-module of {name}")
        mpath = f"{name} > {sm['name']}"
        o.mentions(mid, sm.get("description"))
        o.mentions(mid, sm.get("notes"))
        o.chunk(mid, mpath, f"{mpath}: {sm.get('description') or ''} {sm.get('notes') or ''}")
        for j in sm.get("journeys", []) or []:
            jid = o.ent(f"journey:{slug(name)}/{slug(sm['name'])}/{slug(j['name'])}", j["name"])
            o.edge(jid, "PART_OF", mid, "structured", mconf, f"Journey '{j['name']}' in {sm['name']}")
            _journey_products(o, jid, j["name"], mconf)
            for st in j.get("steps", []) or []:
                stid = o.ent(f"{jid.replace('journey:', 'step:')}/{st.get('order', 0)}", f"{j['name']} — step {st.get('order')}")
                o.edge(stid, "PART_OF", jid, "structured", mconf, f"Step {st.get('order')} of {j['name']}")
                desc = st.get("description", "")
                o.mentions(stid, desc)
                texts = [desc]
                for a in st.get("actions", []) or []:
                    _action(o, stid, a, mconf)
                    texts.append(f"Action: {a.get('name', '')}. {a.get('notes') or ''} "
                                 f"{(a.get('startingPoint') or {}).get('repoHint', '')} {(a.get('apiHint') or {}).get('method', '')} "
                                 f"{(a.get('apiHint') or {}).get('path', '')}")
                o.chunk(stid, f"{mpath} > {j['name']} > step {st.get('order')}", " ".join(texts))
            for c in j.get("conditions", []) or []:
                _condition(o, jid, f"{mpath} > {j['name']}", c, mconf)
        for c in sm.get("conditions", []) or []:
            _condition(o, mid, mpath, c, mconf)
    gate = spec.get("fcuCompletionGate") or d.get("fcuCompletionGate")
    if gate:
        gid = o.ent(f"rule:{slug(name)}/fcu-completion-gate", f"{name} — FCU completion gate")
        o.edge(gid, "PART_OF", rid, "structured", root_conf, "fcuCompletionGate")
        o.mentions(gid, gate.get("description"))
        lines = [gate.get("description", "")]
        for p in gate.get("products", []) or []:
            prods = [x for x in res.ids(p["product"]) if etype(x) in ("product", "variant")]
            for pid in prods:
                o.edge(gid, "APPLIES_TO", pid, "structured", root_conf, f"completion gate: {p['product']}")
                for stt in p.get("managerReviewTriggers", []) or []:
                    sid_ = res.lookup(stt)
                    o.edge(pid, "MANAGER_REVIEW_ON", sid_, "structured", root_conf,
                           f"{p['product']}: managerReviewTriggers {p.get('managerReviewTriggers')}")
            lines.append(f"{p['product']}: manager review on {p.get('managerReviewTriggers')}; "
                         f"no manager review on {p.get('noManagerReview')}")
        o.chunk(gid, f"{name} > FCU completion gate", " ".join(lines))
    for role, rules in (spec.get("visibilityRules") or d.get("visibilityRules") or {}).items():
        o.chunk(rid, f"{name} > visibility ({role})", f"{name} visibility for {role}: " + json.dumps(rules))
    for stt in d.get("fcuStates", []) or []:
        o.chunk(rid, f"{name} > states", f"{name} state {stt.get('name')}: {stt.get('when')}")
    for h in (spec.get("integrationHops") or d.get("integrationHops") or []):
        senders, s_hint = _endpoints(res, h.get("from"))
        receivers, r_hint = _endpoints(res, h.get("to"))
        transport = str(h.get("transport", "UNKNOWN"))
        q = f"{h.get('from')} -> {h.get('to')}: {h.get('trigger', '')} [{transport}]"
        for snd in senders:
            for rcv in receivers + r_hint:
                o.edge(rcv, "TRIGGERED_BY", snd, "structured", _conf(h, default=root_conf), q,
                       transport=transport, trigger=h.get("trigger"))
        o.chunk(rid, f"{name} > integration hop", f"Integration hop {q}. {h.get('notes') or ''}")
    for p in d.get("products", []) or []:
        pid = res.lookup(p["id"])
        route = "route:prism-only" if p.get("prismOnly") else ("route:loanguard-prism" if p.get("lgApplicable") else None)
        if pid and route:
            o.edge(pid, "FCU_ROUTE", route, "structured", root_conf, f"products: {p['id']} lgApplicable={p.get('lgApplicable')} prismOnly={p.get('prismOnly')}")
        o.chunk(rid, f"{name} > products", f"Product {p['id']}: lgApplicable={p.get('lgApplicable')}, prismOnly={p.get('prismOnly')}. {p.get('notes', '')}")


def _journey_products(o, jid, jname, conf):
    m = re.search(r"\(([^)]*)\)", jname)
    if not m:
        return
    prods = [x for x in o.res.ids(m.group(1)) if etype(x) == "product"]
    alloc = [x for x in o.res.ids(jname) if etype(x) == "allocation"]
    for pid in prods:
        o.edge(jid, "APPLIES_TO", pid, "structured", conf, jname)
        for a in alloc:
            o.edge(pid, "ALLOCATION_MODEL", a, "structured", conf, jname)


def _action(o, stid, a, conf):
    res = o.res
    sp, ah = a.get("startingPoint") or {}, a.get("apiHint") or {}
    aconf = _conf(a, default=conf)
    hint = str(sp.get("repoHint", ""))
    hops = [h.strip() for h in re.sub(r"\(.*?\)", "", hint).split("->")]
    method, path = str(ah.get("method", "")).upper(), str(ah.get("path", ""))
    if method == "KAFKA":
        m = re.search(r"topic:\s*([A-Z][A-Z0-9_]{3,})", path)
        if m:
            tid = "topic:" + slug(m.group(1))
            o.edge(stid, "USES", tid, "structured", aconf, f"{a.get('name')}: {path}")
            if len(hops) >= 2:
                for p in res.ids(hops[0]):
                    if etype(p) in ("service", "platform"):
                        o.edge(p, "PUBLISHES", tid, "structured", aconf, f"{hint}: {path}")
                for c in res.ids(hops[-1]):
                    if etype(c) in ("service", "platform"):
                        o.edge(c, "CONSUMES", tid, "structured", aconf, f"{hint}: {path}")
    elif path.startswith("/"):
        api = api_id(method, path)
        inferred = "inferred" in path.lower()
        clean = re.sub(r"\s*\(.*$", "", path)
        o.ent(api, f"{method} {clean}")
        o.edge(api, "IMPLEMENTS", stid, "structured", "INFERRED" if inferred else aconf, f"{a.get('name')}: {method} {path}")
        owners = [x for x in res.ids(hops[-1] if hops else "") if etype(x) == "service"]
        for svc in owners:
            o.edge(svc, "EXPOSES", api, "structured", "INFERRED" if inferred else aconf, f"{hint}: {method} {path}")
    o.mentions(stid, " ".join(str(x) for x in (sp.get("reference"), a.get("notes")) if x))


def _condition(o, parent, path, c, conf):
    rid = o.ent(f"rule:{parent.split(':', 1)[1]}/{slug(c['name'])}", c["name"])
    o.edge(rid, "PART_OF", parent, "structured", conf, f"Condition '{c['name']}'")
    o.mentions(rid, f"{c['name']}. {c.get('description', '')}")
    o.chunk(rid, f"{path} > rule: {c['name']}", f"Rule '{c['name']}': {c.get('description', '')}")


def _md_tables(text):
    tables, lines = [], text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1]):
            header = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            rows, j = [], i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            tables.append((i, header, rows))
            i = j
        else:
            i += 1
    return tables


def extract_md(o):
    doc, res = o.doc, o.res
    sections, cur = [], {"title": doc.title, "level": 1, "lines": []}
    for line in doc.text.splitlines():
        m = re.match(r"^(#{1,4})\s+(.+)$", line)
        if m:
            sections.append(cur)
            cur = {"title": m.group(2).strip(), "level": len(m.group(1)), "lines": []}
        else:
            cur["lines"].append(line)
    sections.append(cur)
    for sec in sections:
        body = "\n".join(sec["lines"]).strip()
        m = re.match(r"Initiative:\s*(.+)", sec["title"])
        anchor = doc.doc_id
        if m:
            anchor = "initiative:" + slug(m.group(1))
            o.edge(anchor, "PART_OF", doc.doc_id, "structured", "OBSERVED", sec["title"])
            for pid in res.ids(sec["title"] + " " + body.split(".")[0]):
                if etype(pid) in ("product", "platform"):
                    o.edge(anchor, "TARGETS", pid, "structured", "OBSERVED", sec["title"])
        prose = "\n".join(l for l in sec["lines"] if not l.strip().startswith("|"))
        o.mentions(anchor, prose, rel="MENTIONS" if anchor == doc.doc_id else "REFERS_TO")
        o.chunk(anchor, f"{doc.title} > {sec['title']}", f"{sec['title']}. {body}")
    inc = re.search(r"\b(INC-[A-Z]+-\d{4}-\d{4})\b", doc.title)
    if inc:
        iid = "incident:" + inc.group(1).lower()
        o.edge(iid, "PART_OF", doc.doc_id, "structured", "OBSERVED", doc.title)
        o.mentions(iid, doc.text)
    for _, header, rows in _md_tables(doc.text):
        if not header or header[0].lower() != "product":
            continue
        hl = [h.lower() for h in header]
        for r in rows:
            pid = res.lookup(r[0]) or "product:" + slug(r[0])
            row_q = "| " + " | ".join(r) + " |"
            for col, (rel, vtype) in TABLE_COLUMNS.items():
                if col not in hl:
                    continue
                val = r[hl.index(col)].strip()
                if val.lower() in EMPTY_VALUES:
                    continue
                if rel == "IN_CLASS":
                    tgt = ["class:secured"] if val.lower().startswith("y") else ["class:unsecured"]
                elif rel == "MANAGER_REVIEW_ON":
                    tgt = [res.lookup(v) for v in re.split(r",", val)]
                else:
                    tgt = [res.lookup(val)]
                for t in tgt:
                    if t:
                        o.edge(pid, rel, t, "structured", "VERIFIED", f"{header[0]} {r[0]}: {header[hl.index(col)]} = {val}")
            if "scheme codes" in hl:
                for code in re.split(r"[,\s]+", r[hl.index("scheme codes")]):
                    vid = res.lookup(code) if code and code.lower() not in EMPTY_VALUES else None
                    if vid and vid != pid:
                        o.edge(vid, "VARIANT_OF", pid, "structured", "VERIFIED", row_q)


def extract_txt(o):
    doc, res = o.doc, o.res
    if " :: " in doc.text:        # glossary
        for line in doc.text.splitlines():
            if " :: " in line and not line.startswith("#"):
                term, expansion, eid, aliases, desc = [p.strip() for p in line.split(" :: ")]
                o.mentions(eid, desc)
                o.chunk(eid, f"Glossary > {term}", f"{term} ({expansion}): {desc}")
        return
    date = re.search(r"^Date:\s*(\S+)", doc.text, re.M)
    date = date.group(1) if date else "x"
    para = []
    for line in doc.text.splitlines():
        m = re.match(r"^DECISION (D\d+):\s*(.+)$", line)
        a = re.match(r"^(AI-\d+):\s*(.+)$", line)
        if m:
            did = f"decision:mom-{date}-{m.group(1).lower()}"
            o.edge(did, "PART_OF", doc.doc_id, "structured", "OBSERVED", line)
            for pid in res.ids(m.group(2)):
                if etype(pid) == "product":
                    o.edge(did, "TARGETS", pid, "structured", "OBSERVED", line)
            o.mentions(did, m.group(2))
            o.chunk(did, f"{doc.title} > Decision {m.group(1)}", line)
        elif a:
            aid = o.ent(f"action:mom-{date}-{a.group(1).lower()}", f"{a.group(1)} (MOM {date})", dueAfter=date)
            o.edge(aid, "PART_OF", doc.doc_id, "structured", "OBSERVED", line)
            o.mentions(aid, a.group(2))
            o.chunk(aid, f"{doc.title} > {a.group(1)}", line)
        else:
            para.append(line)
    o.mentions(doc.doc_id, "\n".join(para), rel="MENTIONS")
    o.chunk(doc.doc_id, doc.title, "\n".join(para))


def extract_json(o):
    doc, res = o.doc, o.res
    for s in doc.data.get("services", []):
        sid_ = "service:" + slug(s["name"])
        if s.get("platform"):
            o.edge(sid_, "PART_OF", s["platform"], "code", "VERIFIED", f"{s['name']} platform={s['platform']}")
        for e in s.get("exposes", []):
            o.edge(sid_, "EXPOSES", api_id(e["method"], e["path"]), "code", "VERIFIED", f"{s['name']} exposes {e['method']} {e['path']}")
        for t in s.get("produces", []):
            o.edge(sid_, "PUBLISHES", "topic:" + slug(t), "code", "VERIFIED", f"{s['name']} produces {t}")
        for t in s.get("consumes", []):
            o.edge(sid_, "CONSUMES", "topic:" + slug(t), "code", "VERIFIED", f"{s['name']} consumes {t}")
        for c in s.get("calls", []):
            tgt = res.lookup(c) or next((f"{t}:{slug(c)}" for t in ("service", "platform")
                                         if f"{t}:{slug(c)}" in res.known), "service:" + slug(c))
            o.edge(sid_, "CALLS", tgt, "code", "VERIFIED", f"{s['name']} calls {c}")
        for f in s.get("featureFlags", []):
            o.edge(sid_, "HAS_FLAG", "flag:" + slug(f), "code", "VERIFIED", f"{s['name']} flag {f}")
        for k, v in (s.get("config") or {}).items():
            if k == "prism.only.products":
                for code in str(v).split(","):
                    pid = res.lookup(code.strip())
                    if pid:
                        o.edge(pid, "FCU_ROUTE", "route:prism-only", "code", "VERIFIED", f"{s['name']} config {k}={v}")
        o.chunk(sid_, f"code > {s['name']}", f"Service {s['name']} (repo {s.get('repo')}) exposes "
                f"{[e['method'] + ' ' + e['path'] for e in s.get('exposes', [])]}; produces {s.get('produces')}; "
                f"consumes {s.get('consumes')}; calls {s.get('calls')}; flags {s.get('featureFlags', [])}; config {s.get('config', {})}")


def extract(doc, res):
    o = Out(doc, res)
    {"yaml": extract_yaml, "yml": extract_yaml, "md": extract_md, "txt": extract_txt, "json": extract_json}[doc.kind](o)
    return o
