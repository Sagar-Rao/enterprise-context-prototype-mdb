"""Alias-based entity resolution: longest match first, word boundaries, and "-"/space treated as equivalent.
Short (<=4 chars) or "="-prefixed aliases are case-sensitive, so "CC" does not match "cc" or "CC_CREATE_FCU"."""
import re

B_L, B_R = r"(?<![A-Za-z0-9_])", r"(?![A-Za-z0-9_])"


def norm(a):
    return re.sub(r"[\s\-]+", " ", a.strip().lower())


class Resolver:
    def __init__(self):
        self.ci, self.cs = {}, {}          # alias key -> entity id
        self.ambiguous = []                # (alias, kept, rejected)
        self._rx = None
        self.known = set()                 # all entity ids

    def add(self, alias, eid, case_sensitive=None):
        alias = alias.strip()
        if alias.startswith("="):
            alias, case_sensitive = alias[1:], True
        if not alias:
            return
        if case_sensitive is None:
            case_sensitive = len(alias) <= 4
        table, key = (self.cs, alias) if case_sensitive else (self.ci, norm(alias))
        if key in table and table[key] != eid:
            self.ambiguous.append((alias, table[key], eid))
            return
        table[key] = eid
        self._rx = None

    def lookup(self, name):
        if name is None:
            return None
        n = str(name).strip()
        return self.cs.get(n) or self.ci.get(norm(n))

    def _pattern(self, alias, ci):
        parts = re.split(r"[\s\-]+", alias.strip())
        body = r"[\s\-]+".join(re.escape(p) for p in parts if p)
        return body

    def _compile(self):
        def build(table, ci):
            keys = sorted(table, key=len, reverse=True)
            if not keys:
                return None
            return re.compile(B_L + "(" + "|".join(self._pattern(k, ci) for k in keys) + ")" + B_R,
                              re.IGNORECASE if ci else 0)
        self._rx = (build(self.ci, True), build(self.cs, False))

    def find(self, text):
        """Returns [(start, end, entity_id, surface)] non-overlapping, longest-first."""
        if self._rx is None:
            self._compile()
        cands = []
        for rx, table, ci in ((self._rx[0], self.ci, True), (self._rx[1], self.cs, False)):
            if rx is None:
                continue
            for m in rx.finditer(text):
                s = m.group(1)
                eid = table.get(norm(s)) if ci else table.get(s)
                if eid is None and not ci:
                    eid = table.get(re.sub(r"[\s\-]+", " ", s))
                if eid:
                    cands.append((m.start(1), m.end(1), eid, s))
        cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
        out, last = [], -1
        for c in cands:
            if c[0] >= last:
                out.append(c)
                last = c[1]
        return out

    def ids(self, text, types=None):
        seen = []
        for _, _, eid, _ in self.find(text or ""):
            if (types is None or eid.split(":", 1)[0] in types) and eid not in seen:
                seen.append(eid)
        return seen
