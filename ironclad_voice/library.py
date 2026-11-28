"""Offline library search.

* Local files in ~/OfflineLibrary (PDF via pdftotext, .txt/.md/.html) are chunked into
  a SQLite index with FTS5 keyword search plus nomic-embed-text vectors (via local Ollama).
* Kiwix .zim files (Wikipedia, WikiMed, iFixit...) are opened in place with libzim's built-in
  full-text index; nothing is copied. An optional routed search (kiwix.py: topic -> books from
  ~/OfflineLibrary/catalog.json, via a loopback kiwix-serve) is used first when that module is
  installed; the public release does not include it.
"""
import json
import array
import html
import math
import os
import re
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import expand

TEXT_EXT = {".txt", ".md", ".rst", ".log", ".csv"}
HTML_EXT = {".html", ".htm"}
PDF_EXT = {".pdf"}


@dataclass
class Passage:
    source: str
    text: str
    score: float = 0.0
    kind: str = "file"
    meta: dict = field(default_factory=dict)


# ---------------------------------------------------------------- text helpers
def strip_html(s):
    s = re.sub(r"(?is)<(head|script|style|nav|footer)\b[^>]*>.*?</\1\s*>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()


def chunk_text(text, size=900, overlap=120):
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:  # very long paragraph: hard split
            head, p = p[:size], p[size - overlap:]
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(head)
        if len(cur) + len(p) + 2 <= size:
            cur = (cur + "\n\n" + p).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = (cur[-overlap:] + "\n\n" + p).strip() if cur and overlap else p
    if cur:
        chunks.append(cur)
    return chunks


def extract_text(path, run=subprocess.run):
    ext = Path(path).suffix.lower()
    if ext in PDF_EXT:
        try:
            p = run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300)
            return (p.stdout or b"").decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            return ""
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    return strip_html(raw) if ext in HTML_EXT else raw


def terms(q):
    stop = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "what",
            "how", "do", "i", "my", "with", "at", "it", "me", "can", "you", "about"}
    return [w for w in re.findall(r"[a-z0-9]+", q.lower()) if w not in stop and len(w) > 1]


def best_excerpt(text, query, max_chars=450):
    """Pick the sentences that mention the most query terms, in original order."""
    from .lang import split_sentences
    ts = set(terms(query))
    sents = split_sentences(re.sub(r"\s+", " ", text))
    if not sents:
        return ""

    def score_sent(s):
        sl = s.lower()
        words = re.findall(r"[a-z0-9]+", sl)
        count = sum(1 for t in ts if any(w.startswith(t[:5]) or t.startswith(w[:5]) for w in words))
        if re.search(r"\b(first|next|then|finally|step|adjust|apply|zero|span|set|turn|press|clean|connect)\b", sl):
            count += 0.5
        return count

    scored = sorted(range(len(sents)), key=lambda i: (-score_sent(sents[i]), i))
    keep, total = [], 0
    for i in scored:
        if score_sent(sents[i]) == 0 and keep:
            continue
        if total + len(sents[i]) > max_chars:
            if not keep:
                keep.append(i)
                break
            continue
        keep.append(i)
        total += len(sents[i]) + 1
    return " ".join(sents[i] for i in sorted(keep))[: max_chars + 50]


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------- local index
class LibraryIndex:
    def __init__(self, cfg, client=None, run=subprocess.run):
        self.root = Path(expand(cfg["library_dir"]))
        self.db_path = expand(cfg["index_path"])
        self.embed_model = cfg.get("embed_model", "nomic-embed-text")
        # Library notes about the library itself (README, CATALOG) match almost every question,
        # so they are kept out of the knowledge index. Set in config "index_exclude".
        self.exclude = set(cfg.get("index_exclude", []))
        # Embedding matches below this cosine are unrelated (calibrated on the stress cases; the
        # nomic model scores unrelated text around 0.50-0.59 and real matches 0.66 and up).
        self.min_similarity = float(cfg.get("min_similarity", 0.62))
        self.use_query_embeddings = bool(cfg.get("use_query_embeddings", False))
        self.client = client
        self.run = run

    def _db(self, readonly=False):
        if readonly:
            return sqlite3.connect(self.db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS docs(path TEXT PRIMARY KEY, mtime REAL, title TEXT);
            CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, path TEXT, title TEXT,
                                              text TEXT, emb BLOB);
            CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
            CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, content='chunks', content_rowid='id');
        """)
        return db

    def files(self):
        if not self.root.is_dir():
            return []
        out = []
        for p in sorted(self.root.rglob("*")):
            # zim/ holds the Kiwix books (searched with libzim, or by the optional routed search), and its
            # download logs are not knowledge: skip both, they made the index run for hours.
            rel = p.relative_to(self.root).parts
            if rel and rel[0] == "zim":
                continue
            if p.name in self.exclude:
                continue
            if p.is_file() and p.suffix.lower() in TEXT_EXT | HTML_EXT | PDF_EXT and p.suffix.lower() != ".log":
                out.append(p)
        return out

    def build(self, progress=print, embed=True):
        """Incremental: only new/changed files are re-read. Returns (files, chunks) added."""
        db = self._db()
        seen, nfiles, nchunks = set(), 0, 0
        for path in self.files():
            sp = str(path)
            seen.add(sp)
            mtime = path.stat().st_mtime
            row = db.execute("SELECT mtime FROM docs WHERE path=?", (sp,)).fetchone()
            if row and abs(row[0] - mtime) < 1e-6:
                continue
            self._remove(db, sp)
            title = path.stem.replace("_", " ").replace("-", " ")
            chunks = chunk_text(extract_text(path, self.run))
            vecs = self._embed_all(chunks, progress) if (embed and chunks) else [None] * len(chunks)
            for text, vec in zip(chunks, vecs):
                blob = array.array("f", vec).tobytes() if vec else None
                cur = db.execute("INSERT INTO chunks(path,title,text,emb) VALUES(?,?,?,?)", (sp, title, text, blob))
                db.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, text))
            db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?)", (sp, mtime, title))
            db.commit()
            nfiles += 1
            nchunks += len(chunks)
            progress(f"indexed {path.name}: {len(chunks)} chunks")
        for (sp,) in db.execute("SELECT path FROM docs").fetchall():
            if sp not in seen:
                self._remove(db, sp)
        db.commit()
        db.close()
        return nfiles, nchunks

    def _remove(self, db, sp):
        for (cid, text) in db.execute("SELECT id,text FROM chunks WHERE path=?", (sp,)).fetchall():
            db.execute("INSERT INTO fts(fts,rowid,text) VALUES('delete',?,?)", (cid, text))
        db.execute("DELETE FROM chunks WHERE path=?", (sp,))
        db.execute("DELETE FROM docs WHERE path=?", (sp,))

    def _embed_all(self, chunks, progress):
        if self.client is None:
            return [None] * len(chunks)
        out = []
        try:
            for i in range(0, len(chunks), 16):
                out.extend(self.client.embed(self.embed_model, ["search_document: " + c for c in chunks[i:i + 16]]))
        except Exception as exc:
            progress(f"embeddings skipped ({exc}); keyword search still works")
            return [None] * len(chunks)
        return out

    def search(self, query, k=4):
        if not os.path.exists(self.db_path):
            return []
        db = self._db(readonly=True)
        try:
            results = {}
            ts = terms(query)
            if ts:
                fq = " OR ".join('"%s"*' % t if len(t) >= 4 else '"%s"' % t for t in ts)
                try:
                    rows = db.execute("SELECT c.id,c.path,c.title,c.text,bm25(fts) FROM fts JOIN chunks c ON c.id=fts.rowid "
                                      "WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?", (fq, k * 4)).fetchall()
                except sqlite3.Error:
                    rows = []
                # Keyword hits need at least two different query words/prefixes in the passage (or all of them,
                # for a one-word question). One generic word such as "tie" is not a match.
                need = min(2, len(ts))
                prefixes = [t[:4] if len(t) >= 5 else t for t in ts]
                rows = [r for r in rows if sum(1 for pfx in prefixes if pfx in (r[2] + " " + r[3]).lower()) >= need]
                for rank, (cid, path, title, text, _) in enumerate(rows):
                    results[cid] = [path, title, text, 1.0 / (rank + 1)]
            qv = None
            if self.use_query_embeddings and self.client is not None:
                try:
                    qv = self.client.embed(self.embed_model, ["search_query: " + query])[0]
                except Exception:
                    qv = None
            if qv:
                scored = []
                for cid, path, title, text, blob in db.execute("SELECT id,path,title,text,emb FROM chunks WHERE emb IS NOT NULL"):
                    v = array.array("f")
                    v.frombytes(blob)
                    scored.append((cosine(qv, v), cid, path, title, text))
                scored.sort(reverse=True)
                scored = [x for x in scored if x[0] >= self.min_similarity]
                for rank, (sim, cid, path, title, text) in enumerate(scored[: k * 3]):
                    r = results.setdefault(cid, [path, title, text, 0.0])
                    r[3] += 1.0 / (rank + 1) + sim  # reciprocal-rank fusion + similarity
            ranked = sorted(results.values(), key=lambda r: -r[3])[:k]
            return [Passage(source=Path(p).name, text=t, score=s, kind="file", meta={"path": p, "title": ti})
                    for p, ti, t, s in ranked]
        finally:
            db.close()


# ---------------------------------------------------------------- Kiwix ZIM
class ZimLibrary:
    def __init__(self, cfg, opener=None, search_fn=None, retriever=None):
        self.root = Path(expand(cfg["library_dir"]))
        self.hints = [h.lower() for h in cfg.get("emergency_zim_hints", [])]
        self.opener = opener        # tests: callable(path) -> archive-like
        self.search_fn = search_fn or libzim_paths  # tests: callable(archive, query, k) -> [entry paths]
        self._archives = {}
        self.cfg = cfg
        self._retriever = retriever  # tests: object with .retrieve(question, ...) and .catalog
        self.catalog = self._load_catalog()
        self.last_info = {}

    # -- catalog.json (written by a separate catalog tool)
    def _load_catalog(self):
        if self._retriever is not None:
            return getattr(self._retriever, "catalog", {}) or {}
        p = Path(expand(self.cfg.get("catalog_path") or (self.root / "catalog.json")))
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def excluded_files(self):
        return {Path(b["file"]).name for b in self.catalog.get("books", []) if b.get("exclude") and b.get("file")}

    def medical_books(self):
        r = self.catalog.get("routes", {}).get("medical", {})
        return list(r.get("books", []))

    def retriever(self):
        """Routed kiwix-serve retriever, or None (no catalog, disabled, or server down)."""
        if self._retriever is not None:
            return self._retriever
        if not self.cfg.get("use_kiwix_serve", True) or not self.catalog:
            return None
        try:
            from . import kiwix as kx
            timeout = float(self.cfg.get("kiwix_timeout", 1.5))
            r = kx.Retriever(self.catalog, kiwix=kx.Kiwix(self.cfg.get("kiwix_url", "http://127.0.0.1:8080"), timeout=timeout))
        except Exception:
            return None
        if not r.kiwix.up():
            return None
        self._retriever = r
        return r

    def zim_files(self, medical_only=False):
        if not self.root.is_dir():
            return []
        skip = self.excluded_files()
        zims = [z for z in sorted(self.root.rglob("*.zim")) if z.name not in skip]
        if medical_only:
            zims = [z for z in zims if any(h in z.name.lower() for h in self.hints)]
        return zims

    def _routed(self, query, k, medical_only, time_budget, books=None):
        r = self.retriever()
        if r is None:
            return None
        if books is None and medical_only:
            books = self.medical_books()
        if medical_only and not books:
            return None
        try:
            passages, info = r.retrieve(query, budget_chars=max(1300, 650 * k), time_budget=time_budget,
                                        books=books)
        except Exception:
            return None
        self.last_info = info
        out = []
        for p in passages:
            out.append(Passage(source=f"{p.book_title}: {p.title}", text=p.text, score=p.score, kind="zim",
                               meta={"book": p.book, "url": p.url, "section": p.section, "path": p.url}))
        if medical_only:
            # medical_only callers want a medical answer or nothing (they then retry without it)
            out = [p for p in out if p.meta["book"] in books]
        return out[:k]

    def _open(self, path):
        if path not in self._archives:
            if self.opener:
                self._archives[path] = self.opener(path)
            else:
                from libzim.reader import Archive  # optional dependency
                self._archives[path] = Archive(str(path))
        return self._archives[path]

    def search(self, query, k=3, medical_only=False, time_budget=8.0, books=None):
        routed = self._routed(query, k, medical_only, time_budget, books=books)
        if routed is not None:
            return routed
        out, start = [], time.time()
        for z in self.zim_files(medical_only):
            if time.time() - start > time_budget:
                break
            try:
                out.extend(self._search_one(z, query, k))
            except Exception:
                continue  # broken/unsupported ZIM never breaks the answer
        out.sort(key=lambda p: -p.score)
        return out[:k]

    def _search_one(self, zpath, query, k):
        arc = self._open(zpath)
        paths = self.search_fn(arc, query, k)
        name = zpath.stem.split("_")[0] if "_" in zpath.stem else zpath.stem
        out = []
        for rank, p in enumerate(paths):
            entry = arc.get_entry_by_path(p)
            item = entry.get_item()
            text = strip_html(bytes(item.content).decode("utf-8", "replace"))
            out.append(Passage(source=f"{name}: {entry.title}", text=text[:20000],
                               score=1.0 / (rank + 1), kind="zim", meta={"zim": str(zpath), "path": p}))
        return out


def _results(search, k):
    """libzim 3.x used getResults(); 4.x uses get_results() returning SearchResult objects."""
    fn = getattr(search, "get_results", None) or getattr(search, "getResults")
    return [getattr(r, "path", r) for r in fn(0, k)]


def libzim_paths(arc, query, k):
    """Full-text search (Kiwix ZIMs usually have an index), else title suggestions.

    libzim matches ALL words, so a spoken question like "snake bite treatment" can miss;
    then we retry with each keyword and rank pages by how many keywords hit."""
    words = terms(query)
    if getattr(arc, "has_fulltext_index", False):
        from libzim.search import Query, Searcher
        searcher = Searcher(arc)
        paths = _results(searcher.search(Query().set_query(" ".join(words) or query)), k)
        if paths or len(words) < 2:
            return paths
        hits = {}
        for w in sorted(words, key=len, reverse=True)[:5]:
            for rank, p in enumerate(_results(searcher.search(Query().set_query(w)), k)):
                hits[p] = hits.get(p, 0) + 1 + 1.0 / (rank + 2)
        return [p for p, _ in sorted(hits.items(), key=lambda x: -x[1])][:k]
    if getattr(arc, "has_title_index", False):
        from libzim.suggestion import SuggestionSearcher
        ss = SuggestionSearcher(arc)
        for q in [query] + sorted(words, key=len, reverse=True)[:3]:
            paths = _results(ss.suggest(q), k)
            if paths:
                return paths
    return []
