"""Embeddings + hybrid retrieval.
* EMBED_API_KEY + EMBED_BASE_URL + EMBED_MODEL set -> semantic vectors from YOUR embedding endpoint.
  The endpoint must accept POST {base}/embeddings with {"input": [...], "model": ..., "input_type": "document"|"query"}
  and return {"data": [{"embedding": [...], "index": i}, ...]}. Dimensions are detected on startup.
  No endpoint is built in: point it at a model your security team has approved (e.g. one hosted in your region).
* otherwise a deterministic local "hashing" embedder (256 dims) so $vectorSearch works with no external model.
  It is lexical, not semantic: fine for showing the mechanics, not for retrieval quality."""
import hashlib, json, math, os, re, time, urllib.error, urllib.request
from urllib.parse import urlparse

TOKEN = re.compile(r"[A-Za-z0-9_]+")
STOP = set("the a an and or of to in for on is are be by with from as at this that it its into via not no".split())


def tokens(text):
    return [t.lower() for t in TOKEN.findall(text or "") if t.lower() not in STOP and len(t) > 1]


def http_error_text(ex):
    """Readable message from an urllib HTTPError (includes the provider's error message)."""
    try:
        body = ex.read().decode("utf-8", "replace")
        try:
            j = json.loads(body)
            err = j.get("error", j)
            msg = (err.get("message") or err.get("detail")) if isinstance(err, dict) else err
            body = str(msg or body)
        except ValueError:
            pass
    except Exception:
        body = ""
    return f"HTTP {ex.code} {ex.reason}: {body[:300]}".strip()


class HashEmbedder:
    name, dims, note = "local-hash-256", 256, ""

    def embed(self, texts, input_type="document"):
        out = []
        for t in texts:
            v = [0.0] * self.dims
            toks = tokens(t)
            for tok in toks + [a + "_" + b for a, b in zip(toks, toks[1:])]:
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                v[h % self.dims] += 1.0 if (h >> 8) % 2 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out

    def describe(self):
        return "local-hash-256 (lexical stand-in" + (f"; {self.note}" if self.note else "; set EMBED_* for semantic") + ")"


class HttpEmbedder:
    BATCH = 64

    def __init__(self, key, base, model):
        self.key, self.name = key, model
        self.base = re.sub(r"/embeddings/?$", "", base.rstrip("/"))
        try:
            self.dims = len(self._call(["dimension probe"], "document")[0])
        except urllib.error.HTTPError as ex:
            raise RuntimeError(f"{urlparse(self.base).netloc}: {http_error_text(ex)}")
        except Exception as ex:
            raise RuntimeError(f"{urlparse(self.base).netloc}: {type(ex).__name__}: {ex}")

    def _call(self, texts, input_type):
        req = urllib.request.Request(self.base + "/embeddings", data=json.dumps(
            {"input": texts, "model": self.name, "input_type": input_type}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read())
        return [x["embedding"] for x in sorted(d["data"], key=lambda x: x.get("index", 0))]

    def embed(self, texts, input_type="document"):
        out = []
        for i in range(0, len(texts), self.BATCH):
            for attempt in range(5):
                try:
                    out += self._call(texts[i:i + self.BATCH], input_type)
                    break
                except urllib.error.HTTPError as ex:
                    if ex.code in (429, 500, 502, 503) and attempt < 4:
                        time.sleep(2 * 2 ** attempt)
                        continue
                    raise RuntimeError(f"embedding request failed: {http_error_text(ex)}")
        return out

    def describe(self):
        return f"{self.name} · {self.dims} dims · {urlparse(self.base).netloc}"


def get_embedder():
    key = os.environ.get("EMBED_API_KEY", "").strip()
    base = os.environ.get("EMBED_BASE_URL", "").strip()
    model = os.environ.get("EMBED_MODEL", "").strip()
    if key or base or model:
        missing = [n for n, v in (("EMBED_API_KEY", key), ("EMBED_BASE_URL", base), ("EMBED_MODEL", model)) if not v]
        if missing:
            h = HashEmbedder()
            h.note = "embedding endpoint not used: missing " + ", ".join(missing)
            print(f"  ! {h.note}; using local hash embedder")
            return h
        try:
            return HttpEmbedder(key, base, model)
        except Exception as ex:
            print(f"  ! embedding endpoint unavailable ({ex}); using local hash embedder")
            h = HashEmbedder()
            h.note = f"embedding endpoint failed: {str(ex)[:160]}"
            return h
    return HashEmbedder()


def search_index_definitions(dims):
    return [
        {"name": "chunks_vector", "type": "vectorSearch", "definition": {"fields": [
            {"type": "vector", "path": "embedding", "numDimensions": dims, "similarity": "cosine"},
            {"type": "filter", "path": "tenant"}, {"type": "filter", "path": "current"},
            {"type": "filter", "path": "entities"}]}},
        {"name": "chunks_text", "type": "search", "definition": {"mappings": {"dynamic": False, "fields": {
            "text": {"type": "string", "analyzer": "lucene.english"},
            "path": {"type": "string"}, "tenant": {"type": "token"}, "entities": {"type": "token"},
            "sourceId": {"type": "token"}, "current": {"type": "boolean"}}}}},
    ]


def hybrid_search(db, question, embedder, tenant, k=8, offline=False):
    """Reciprocal-rank fusion of (a) $vectorSearch and (b) Atlas Search full text. Offline: local cosine + BM25-lite."""
    qv = embedder.embed([question], input_type="query")[0]
    vec = txt = None
    if not offline:
        try:
            vec, txt = _atlas(db, question, qv, tenant)
            if not vec and not txt:        # indexes still building
                vec = txt = None
        except Exception as ex:   # community mongod / index not built yet -> same ranking client-side
            print(f"  ! Atlas Search unavailable ({type(ex).__name__}: {str(ex)[:80]}); ranking client-side")
    if vec is None:
        chunks = list(db.chunks.find({"tenant": tenant, "validTo": None}))
        vec = sorted(chunks, key=lambda c: -sum(a * b for a, b in zip(qv, c.get("embedding") or [0] * len(qv))))[:20]
        qt = set(tokens(question))
        txt = sorted(chunks, key=lambda c: -sum(1 for t in tokens(c["text"] + " " + c["path"]) if t in qt))[:20]
    scores, by_id = {}, {}
    for lst in (vec, txt):
        for rank, c in enumerate(lst):
            scores[c["_id"]] = scores.get(c["_id"], 0) + 1.0 / (60 + rank)
            by_id[c["_id"]] = c
    return [by_id[i] for i in sorted(scores, key=lambda i: -scores[i])[:k]]


def _atlas(db, question, qv, tenant):
    if True:
        vec = list(db.chunks.aggregate([
            {"$vectorSearch": {"index": "chunks_vector", "path": "embedding", "queryVector": qv, "numCandidates": 200,
                               "limit": 20, "filter": {"tenant": tenant, "current": True}}},
            {"$project": {"embedding": 0}}]))
        txt = list(db.chunks.aggregate([
            {"$search": {"index": "chunks_text", "compound": {
                "must": [{"text": {"query": question, "path": ["text", "path"]}}],
                "filter": [{"equals": {"path": "tenant", "value": tenant}}, {"equals": {"path": "current", "value": True}}]}}}, {"$limit": 20}, {"$project": {"embedding": 0}}]))
        return vec, txt
