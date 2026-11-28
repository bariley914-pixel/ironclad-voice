"""Routed, passage-level retrieval over the IRONCLAD offline library.

Shares its book-search code with the offline-ask project (standard library only), so both
search the books the same way. The copy here must be kept in sync with that project.

Sources it searches, all on this laptop:
  * kiwix-serve on 127.0.0.1 (loopback only) for ZIMs that have a full-text index
    (Wikipedia, WikiMed, iFixit, Stack Exchange, Appropedia)
  * a local SQLite FTS5 index of the PDF books inside the zimgit ZIMs
    (water, food, knots, field medicine, post-disaster), which Kiwix cannot full-text search

Flow: route the question to books by topic (catalog.json) -> title + full-text search
per book -> rank candidate articles -> fetch the top few -> HTML to text -> split into
passages -> keep the passages that best match the question, within a character budget.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .circuit import CircuitBreaker

LIBRARY = Path(os.environ.get("OFFLINE_LIBRARY", Path.home() / "OfflineLibrary"))
CATALOG_PATH = Path(os.environ.get("OFFLINE_CATALOG", LIBRARY / "catalog.json"))
KIWIX_URL = os.environ.get("KIWIX_SERVE_URL", "http://127.0.0.1:8080").rstrip("/")
LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")

STOP = set("""a an the of and or to in on for is are was were be been being what whats which who whom whose
how do does did i my me we our you your it its this that these those with at by from as can could
should would will shall may might must about into over under than then there here when where why
tell explain describe please give show list need want get got use using used way ways best good
some any all much many more most also just like make made does dont do doesnt im ive if so not no
yes up out one two step steps help know""".split())
# words that carry meaning even though they look like stopwords in this domain
KEEP = {"over", "under", "up", "down"}
# action/generic words: still searched, but weigh little when matching titles
GENERIC = {stem_ for stem_ in """treat treating treatment fix fixing repair replace replacing replacement find finding
make making cause caused causes work works working mean means set setup safe safely guide tutorial change check
stop start prevent use do does get done happen happened""".split()}


# ------------------------------------------------------------------ text helpers
def _unaccent(text: str) -> str:
    """médico -> medico, ñ -> n: so Spanish words match the same way as English ones."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9\-\.]*[a-z0-9]|[a-z0-9]", _unaccent(text).lower())


def keywords(question: str) -> list[str]:
    out, seen = [], set()
    for w in words(question):
        w = w.strip(".-")
        if not w or (w in STOP) or (len(w) < 2 and not w.isdigit()):
            continue
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def stem(w: str) -> str:
    w = w.lower()
    if w.isdigit() or len(w) <= 4:
        return w.rstrip("s") if len(w) > 3 else w
    for suf in ("ications", "ication", "ations", "ation", "ments", "ment", "ings", "ing", "ies", "ied", "ers",
                "er", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            w = w[: -len(suf)]
            break
    w = w.rstrip("yie") if len(w) > 5 else w  # purify / purifying / purification -> purif
    return w[:6]


def stems(text: str) -> list[str]:
    return [stem(w) for w in words(text)]


SKIP_TAGS = {"script", "style", "head", "nav", "footer", "noscript", "svg", "math", "button", "form", "select", "sup"}
SKIP_CLASS = re.compile(
    r"(^|\s)(comment[s\w-]*|js-comment[\w-]*|navbox[\w-]*|reflist|references|mw-references-wrap|"
    r"mw-editsection|hatnote|metadata|noprint|sidebar|s-user-card[\w-]*|post-tag|post-taglist|"
    r"user-info|user-details|votecell|js-vote[\w-]*|actionbar[\w-]*|stepImage[\w-]*|"
    r"comments-container|comments-button-container|footer[\w-]*|share[\w-]*|"
    r"mw-cite-backlink|reference|ambox[\w-]*)(\s|$)")
STOP_SECTIONS = re.compile(r"^(references|see[ _]also|notes|external[ _]links|further[ _]reading|bibliography|"
                           r"citations|sources|footnotes|works[ _]cited)$", re.I)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
BLOCK = {"p", "div", "li", "tr", "br", "section", "pre", "blockquote", "dd", "dt", "table", "ul", "ol", "article"}


class _Extract(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0          # depth inside skipped element
        self.stack: list[tuple[str, bool]] = []
        self.stopped = False
        self.in_heading = None
        self.hbuf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if self.stopped:
            return
        if tag in VOID:
            if tag == "br" and not self.skip:
                self.out.append("\n")
            return
        a = dict(attrs)
        skipping = bool(self.skip) or tag in SKIP_TAGS or bool(SKIP_CLASS.search(a.get("class") or "")) \
            or (a.get("role") == "navigation")
        self.stack.append((tag, skipping and not self.skip))
        if skipping:
            self.skip += 1
            return
        if tag in ("h1", "h2", "h3", "h4"):
            hid = (a.get("id") or "").strip()
            if tag in ("h2", "h3") and STOP_SECTIONS.match(hid):
                self.stopped = True
                return
            self.in_heading, self.hbuf = tag, []
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self.stopped or tag in VOID:
            return
        # pop to the matching tag (tolerates sloppy HTML)
        while self.stack:
            t, _ = self.stack.pop()
            if self.skip:
                self.skip -= 1
            if t == tag:
                break
        if self.skip:
            return
        if self.in_heading == tag:
            text = " ".join("".join(self.hbuf).split())
            self.in_heading = None
            if STOP_SECTIONS.match(text):
                self.stopped = True
                return
            if text:
                self.out.append(f"\n\n## {text}\n")
        elif tag in BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self.stopped or self.skip:
            return
        if self.in_heading:
            self.hbuf.append(data)
        else:
            self.out.append(data)


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<!--.*?-->", " ", raw)
    p = _Extract()
    try:
        p.feed(raw)
        p.close()
    except Exception:
        pass
    text = "".join(p.out)
    text = re.sub(r"\[\s*(\d+|edit|citation needed)\s*\]", "", text)
    text = re.sub(r"[ \t\r\f\v\u00a0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_passages(text: str, size: int = 700) -> list[tuple[str, str]]:
    """-> [(section, passage)] of roughly `size` chars, paragraph-aligned."""
    out, section, cur = [], "", ""
    for para in re.split(r"\n\s*\n|\n(?=## )", text):
        para = para.strip()
        if not para:
            continue
        if para.startswith("## "):
            head = para[3:].split("\n", 1)[0].strip()
            head = re.sub(r"^\d+\s+Answers?\d*$", "Answers", head)
            rest = para.split("\n", 1)[1].strip() if "\n" in para else ""
            if cur and len(cur) < size * 0.45:
                # short sections (iFixit steps, Tools, Parts): keep them together with their headings
                cur = f"{cur} {head}:"
            else:
                if cur:
                    out.append((section, cur))
                cur = ""
                section = head
            if not rest:
                continue
            para = rest
        para = re.sub(r"\s*\n\s*", " ", para) if len(para) > 200 else para.replace("\n", " ")
        while len(para) > size * 1.5:
            cut = para.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 3 else size
            if cur:
                out.append((section, cur))
                cur = ""
            out.append((section, para[:cut].strip()))
            para = para[cut:].strip()
        if len(cur) + len(para) + 1 <= size:
            cur = (cur + " " + para).strip()
        else:
            if cur:
                out.append((section, cur))
            cur = para
    if cur:
        out.append((section, cur))
    return out


def lexical_score(qstems: list[str], text: str, idf: dict | None = None, title: str = "") -> float:
    if not qstems:
        return 0.0
    ts = stems(text)
    if not ts:
        return 0.0
    counts: dict[str, int] = {}
    for t in ts:
        counts[t] = counts.get(t, 0) + 1
    score, hit = 0.0, 0
    L = len(ts)
    for q in set(qstems):
        tf = counts.get(q, 0)
        if tf:
            hit += 1
            w = (idf or {}).get(q, 1.0)
            score += w * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * L / 120))  # BM25-ish, avg len 120 words
    cover = hit / len(set(qstems))
    letters = sum(c.isalpha() for c in text)
    noise = 1.0
    if letters / max(1, len(text)) < 0.6:          # tables, logs, hex dumps
        noise *= 0.5
    if len(ts) > 30 and len(set(ts)) / len(ts) < 0.35:  # repetitive (log lines, indexes)
        noise *= 0.5
    return score * (0.5 + cover) * noise  # reward passages that cover more of the question


def best_window(text: str, qstems: list[str], max_chars: int = 650, idf: dict | None = None) -> str:
    """Trim a passage to the contiguous run of sentences that best matches the question."""
    if len(text) <= max_chars:
        return text
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])", text)
    if len(sents) <= 1:
        return text[:max_chars].rsplit(" ", 1)[0] + " …"
    qs = set(qstems)
    sc = [sum((idf or {}).get(t, 1.0) for t in set(stems(x)) if t in qs) for x in sents]
    best, best_i, best_j = -1.0, 0, 1
    for i in range(len(sents)):
        total, j, n = 0.0, i, 0
        while j < len(sents) and n + len(sents[j]) <= max_chars:
            total += sc[j]
            n += len(sents[j]) + 1
            j += 1
        if j == i:
            continue
        if total > best + 1e-9:
            best, best_i, best_j = total, i, j
    out = " ".join(sents[best_i:best_j])
    return ("… " if best_i else "") + out + (" …" if best_j < len(sents) else "")


# ------------------------------------------------------------------ data
@dataclass
class Passage:
    book: str           # catalog name, e.g. wikipedia_en_medicine
    book_title: str     # "WikiMed Medical Encyclopedia"
    title: str          # article / document title
    text: str
    url: str = ""
    section: str = ""
    score: float = 0.0
    meta: dict = field(default_factory=dict)

    @property
    def source(self) -> str:
        s = f"{self.book_title} — {self.title}"
        return s + (f" § {self.section}" if self.section and self.section.lower() != self.title.lower() else "")


def load_catalog(path: Path | str | None = None) -> dict:
    p = Path(path or CATALOG_PATH).expanduser()
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


# ------------------------------------------------------------------ routing
def route(question: str, catalog: dict, max_books: int = 4) -> tuple[list[str], list[tuple[str, float]]]:
    """-> (matched categories, [(book name, weight)]) best first; general fallback last."""
    q = " " + " ".join(words(question)) + " "
    scores: dict[str, float] = {}
    for cat, spec in catalog.get("routes", {}).items():
        s = 0.0
        for kw in spec.get("keywords", []):
            kw = kw.lower()
            pat = r"(?<![a-z0-9])" + re.escape(kw.rstrip("*")) + (r"" if kw.endswith("*") else r"(?![a-z0-9])")
            if re.search(pat, q):
                s += 1.0 + 0.3 * kw.count(" ")
        if s:
            scores[cat] = s * spec.get("boost", 1.0)
    cats = sorted(scores, key=lambda c: -scores[c])
    books: dict[str, float] = {}
    if cats:
        top = scores[cats[0]]
        for cat in cats[:3]:
            rel = scores[cat] / top
            if rel < 0.34:
                continue
            for i, b in enumerate(catalog["routes"][cat]["books"]):
                w = rel * (1.0 - 0.12 * i)
                books[b] = max(books.get(b, 0.0), w)
    fallback = catalog.get("fallback", ["wikipedia_en_all"])
    for b in fallback:
        books.setdefault(b, 0.55 if cats else 1.0)
    valid = {b["name"] for b in catalog.get("books", []) if not b.get("exclude")}
    ordered = [(b, w) for b, w in sorted(books.items(), key=lambda x: -x[1]) if b in valid]
    keep = ordered[:max_books]
    for b in fallback:  # always keep the general fallback in the set
        if b in valid and b not in [k for k, _ in keep]:
            keep.append((b, books[b]))
    return cats, keep


# ------------------------------------------------------------------ kiwix (loopback only)
class Kiwix:
    def __init__(self, base: str = KIWIX_URL, timeout: float = 1.5, circuit: CircuitBreaker | None = None):
        host = urllib.parse.urlparse(base).hostname or ""
        if host not in LOOPBACK and host.strip("[]") not in LOOPBACK:
            raise ValueError(f"refusing non-loopback Kiwix URL {base!r}")
        self.base, self.timeout = base.rstrip("/"), float(timeout)
        self.circuit = circuit or CircuitBreaker("kiwix", failure_threshold=1, recovery_s=15.0, call_timeout_s=self.timeout)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._up_until = 0.0
        self._count_cache: dict[tuple[str, str], int] = {}
        self._suggest_cache: dict[tuple[str, str, int], list[dict]] = {}

    def _get(self, path: str, timeout: float | None = None) -> str:
        if not self.circuit.can_attempt():
            raise RuntimeError(f"Kiwix circuit open: {self.base} is unresponsive")
        try:
            with self.opener.open(self.base + path, timeout=timeout or self.timeout) as r:
                res = r.read().decode("utf-8", "replace")
                self.circuit.record_success()
                return res
        except Exception:
            self.circuit.record_failure()
            raise

    def _get_bytes(self, path: str, timeout: float | None = None) -> bytes:
        if not self.circuit.can_attempt():
            raise RuntimeError(f"Kiwix circuit open: {self.base} is unresponsive")
        try:
            with self.opener.open(self.base + path, timeout=timeout or self.timeout) as r:
                res = r.read()
                self.circuit.record_success()
                return res
        except Exception:
            self.circuit.record_failure()
            raise

    def up(self) -> bool:
        if not self.circuit.can_attempt():
            return False
        now = time.time()
        if now < self._up_until:
            return True
        try:
            self._get("/", timeout=self.timeout)
            self._up_until = now + 30.0
            return True
        except Exception:
            return False

    def fulltext(self, content: str, pattern: str, n: int = 6) -> list[dict]:
        qs = urllib.parse.urlencode({"content": content, "pattern": pattern, "format": "xml", "pageLength": n})
        body = self._get("/search?" + qs)
        out = []
        for m in re.finditer(r"<item>\s*<title>(.*?)</title>\s*<link>(.*?)</link>(.*?)</item>", body, re.S):
            title = html.unescape(html.unescape(m.group(1))).strip()
            link = html.unescape(m.group(2)).strip()
            wc = re.search(r"<wordCount>(\d+)", m.group(3))
            out.append({"title": title, "link": link, "words": int(wc.group(1)) if wc else 0})
        return out

    def count(self, content: str, pattern: str) -> int:
        key = (content, pattern)
        if key in self._count_cache:
            return self._count_cache[key]
        qs = urllib.parse.urlencode({"content": content, "pattern": pattern, "format": "xml", "pageLength": 1})
        m = re.search(r"totalResults>([\d,]+)", self._get("/search?" + qs, timeout=5))
        val = int(m.group(1).replace(",", "")) if m else 0
        self._count_cache[key] = val
        return val

    def suggest(self, content: str, term: str, n: int = 5) -> list[dict]:
        key = (content, term, n)
        if key in self._suggest_cache:
            return list(self._suggest_cache[key])
        qs = urllib.parse.urlencode({"content": content, "term": term, "count": n})
        try:
            data = json.loads(self._get("/suggest?" + qs))
        except Exception:
            return []
        out = []
        for d in data:
            if d.get("kind") == "path" and d.get("path"):
                out.append({"title": html.unescape(d.get("value", "")), "link": f"/content/{content}/{d['path']}"})
        self._suggest_cache[key] = out
        return list(out)

    def page_text(self, link: str) -> str:
        return html_to_text(self._get(urllib.parse.quote(link, safe="/:%+?=&()',;~")))


JUNK_TITLE = re.compile(r"^(category:|_categories|user |highest voted|newest |questions tagged|portal:|template:|"
                        r"file:|help:|wikipedia:|list of .* \(disambiguation\))", re.I)
JUNK_LINK = re.compile(r"/(users?|tags?|questions/tagged)/|_categories_|/Category:|_page=\d", re.I)


# ------------------------------------------------------------------ PDF books inside zimgit ZIMs
class PdfIndex:
    """SQLite FTS5 index of the PDFs inside title-only ZIMs (built once, read-only after)."""

    def __init__(self, path: Path | str):
        self.path = Path(path).expanduser()

    def exists(self) -> bool:
        return self.path.exists()

    def search(self, question: str, books: list[str], n: int = 6) -> list[Passage]:
        if not self.exists() or not books:
            return []
        kws = [k for k in keywords(question) if len(k) > 1][:8]
        if not kws:
            return []
        terms = " OR ".join('"' + k.replace('"', "") + '"*' if len(k) >= 4 else '"' + k + '"' for k in kws)
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            qm = ",".join("?" * len(books))
            rows = con.execute(
                f"SELECT book, book_title, doc_title, file, page, text, bm25(pages, 0, 0, 4.0, 0, 0, 1.0) AS s, rowid "
                f"FROM pages WHERE pages MATCH ? AND book IN ({qm}) ORDER BY s LIMIT ?",
                [terms, *books, n * 4]).fetchall()
        except sqlite3.Error:
            return []
        finally:
            con.close()
        out = []
        for book, btitle, dtitle, f, page, text, s, rowid in rows:
            out.append(Passage(book=book, book_title=btitle, title=dtitle, text=text,
                               url=f"{KIWIX_URL}/content/{urllib.parse.quote(f)}", section=f"p.{page}", score=-s,
                               meta={"kind": "pdf", "page": page, "rowid": rowid, "file": f}))
        return out

    def neighbor(self, p: Passage) -> str:
        """Text of the chunk right after `p` in the same PDF (a heading is often split from its body)."""
        rid = p.meta.get("rowid")
        if rid is None or not self.exists():
            return ""
        con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT file, text FROM pages WHERE rowid = ?", (rid + 1,)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            con.close()
        return row[1] if row and row[0] == p.meta.get("file") else ""

    # -- build
    def build(self, catalog: dict, kiwix: Kiwix, log=print, chunk: int = 900) -> tuple[int, int]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".building")
        if tmp.exists():
            tmp.unlink()
        con = sqlite3.connect(tmp)
        con.execute("CREATE VIRTUAL TABLE pages USING fts5(book UNINDEXED, book_title UNINDEXED, doc_title, "
                    "file UNINDEXED, page UNINDEXED, text, tokenize='porter unicode61')")
        con.execute("CREATE TABLE docs(book, doc_title, file, description, author, pages INTEGER, chars INTEGER)")
        ndocs = nchunks = 0
        for b in catalog["books"]:
            if b.get("search") != "pdf-fts":
                continue
            content = b["content"]
            try:
                js = kiwix._get(f"/content/{content}/database.js")
            except Exception as exc:
                log(f"  {b['name']}: no database.js ({exc})")
                continue
            for m in re.finditer(r"\{'_id':.*?\}(?=,\s*\n|\s*\n?\])", js, re.S):
                rec = m.group(0)
                ti = _field(rec, "ti")
                dsc = _field(rec, "dsc")
                aut = _field(rec, "aut")
                fps = re.findall(r"'([^']+\.pdf)'", rec.split("'fp'", 1)[-1], re.I)
                for fp in fps:
                    rel = f"{content}/files/{fp}"
                    try:
                        data = kiwix._get_bytes("/content/" + urllib.parse.quote(rel), timeout=120)
                    except Exception as exc:
                        log(f"  skip {fp}: {exc}")
                        continue
                    pages = _pdf_pages(data)
                    chars = 0
                    for pno, ptxt in enumerate(pages, 1):
                        ptxt = re.sub(r"[ \t]+", " ", ptxt)
                        ptxt = re.sub(r"\n\s*\n+", "\n\n", ptxt).strip()
                        if len(ptxt) < 40:
                            continue
                        for sec, chunk_txt in split_passages(ptxt, size=chunk):
                            con.execute("INSERT INTO pages VALUES (?,?,?,?,?,?)",
                                        (b["name"], b["title"], ti or fp, rel, pno, chunk_txt))
                            nchunks += 1
                            chars += len(chunk_txt)
                    if chars == 0:  # scanned PDF with no text layer: keep its title findable
                        con.execute("INSERT INTO pages VALUES (?,?,?,?,?,?)",
                                    (b["name"], b["title"], ti or fp, rel, 0,
                                     f"{ti or fp}. {dsc} (Scanned PDF without searchable text; open it in Kiwix.)"))
                    con.execute("INSERT INTO docs VALUES (?,?,?,?,?,?,?)",
                                (b["name"], ti or fp, rel, dsc, aut, len(pages), chars))
                    ndocs += 1
                    log(f"  {b['name']}: {ti or fp} ({len(pages)} pages, {chars} chars)")
            con.commit()
        con.execute("INSERT INTO pages(pages) VALUES('optimize')")
        con.commit()
        con.close()
        os.replace(tmp, self.path)
        return ndocs, nchunks


def _field(rec: str, key: str) -> str:
    m = re.search(r"'%s':\s*'((?:[^'\\]|\\.)*)'" % key, rec) or re.search(r"'%s':\s*\"((?:[^\"\\]|\\.)*)\"" % key, rec)
    return html.unescape(m.group(1)).strip() if m else ""


def _pdf_pages(data: bytes) -> list[str]:
    cache = Path.home() / ".cache" / "offline-ask"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cache, suffix=".pdf", delete=True) as tf:
        tf.write(data)
        tf.flush()
        try:
            p = subprocess.run(["pdftotext", "-enc", "UTF-8", tf.name, "-"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return []
    return (p.stdout or b"").decode("utf-8", "replace").split("\f")


# ------------------------------------------------------------------ the retriever
class Retriever:
    def __init__(self, catalog: dict | None = None, kiwix: Kiwix | None = None, pdf_index: PdfIndex | None = None):
        self.catalog = catalog if catalog is not None else load_catalog()
        self.kiwix = kiwix or Kiwix(self.catalog.get("kiwix_url", KIWIX_URL))
        pdfp = self.catalog.get("pdf_index") or str(LIBRARY / "index" / "zim-pdf-fts.sqlite")
        self.pdf = pdf_index or PdfIndex(os.path.expanduser(pdfp))
        self.books = {b["name"]: b for b in self.catalog.get("books", [])}
        self.trace: list[str] = []

    def _log(self, s: str):
        self.trace.append(s)

    def word_weights(self, kws: list[str], plan: list[tuple[str, float]]) -> dict[str, float]:
        """Rarer words matter more: document frequency from the first routed full-text book."""
        if len(kws) < 2:
            return {k: 1.0 for k in kws}
        ft = [b for b, _ in plan if (self.books.get(b) or {}).get("search") == "kiwix-fulltext"]
        ft = [b for b in ft if b != "wikipedia_en_all"][:1]  # counting on the 119 GB Wikipedia is ~1 s/word
        if not ft:
            return {k: 1.0 for k in kws}
        meta = self.books[ft[0]]
        n_docs = max(1000, int(meta.get("articles") or 100000))
        out = {}
        for k in kws[:6]:
            try:
                df = self.kiwix.count(meta["content"], k)
            except Exception:
                df = n_docs // 100
            out[k] = max(0.3, min(3.0, math.log((n_docs + 1) / (df + 1)) / 3.0))
        return out

    def candidates(self, question: str, plan: list[tuple[str, float]], kws: list[str], deadline: float,
                   idf: dict | None = None) -> list[dict]:
        qst = [stem(k) for k in kws]
        idf = idf if idf is not None else self.word_weights(kws, plan)
        wts = {stem(k): idf.get(k, 1.0) * (0.3 if k in GENERIC else 1.0) for k in kws}
        wsum = sum(wts.values()) or 1.0
        phrase = " ".join(kws)
        specific = sorted([k for k in kws if k not in GENERIC], key=lambda k: -idf.get(k, 1.0)) or list(kws)
        self._log(f"word weights {[(k, round(idf.get(k, 1.0), 2)) for k in kws]}")
        cands: dict[str, dict] = {}
        fallback = set(self.catalog.get("fallback", []))
        routed = any(b not in fallback for b, _ in plan)
        # "how do I ..." questions want the topic books' procedures, not an encyclopedia article
        procedural = bool(re.match(r"\s*(how (do|can|to|should)|how\b|find|fix|replace|install|remove|set ?up|"
                                   r"configure|build|tie|stop|treat|check)\b", question, re.I))

        def add(book, hit, base, how, alias_of=None):
            link = hit["link"]
            if JUNK_LINK.search(link) or JUNK_TITLE.match(hit["title"] or ""):
                return
            tst = set(stems(hit["title"]))
            if alias_of:  # title found through an expansion like SWR -> Standing wave ratio
                tst |= {stem(alias_of)}
                tst -= set(stems(self.catalog.get("aliases", {}).get(alias_of, "")))
            cover = sum(w for q, w in wts.items() if q in tst) / wsum
            extra = len([t for t in tst if t not in wts]) / max(1, len(tst))  # title words not asked about
            cover *= (1.0 - 0.4 * extra)
            exact = 1.0 if " ".join(stems(hit["title"])) == " ".join(qst) else 0.0
            disamb = 0.5 if "disambiguation" in hit["title"].lower() else 1.0
            if routed and book in fallback:
                core = {q: w for q, w in wts.items() if w >= 0.5} or wts
                core_cover = sum(w for q, w in core.items() if q in tst) / (sum(core.values()) or 1.0)
                if core_cover < 0.99 or procedural:
                    return  # topic books cover this; only take Wikipedia's article when its title is the topic
            s = (base + 1.2 * cover + 1.0 * exact) * disamb
            c = cands.get(link)
            if c is None or s > c["score"]:
                cands[link] = {"book": book, "title": hit["title"], "link": link, "score": s, "how": how}
            else:
                c["score"] += 0.25 * s  # found twice: boost

        for book, w in plan:
            if time.time() > deadline:
                self._log(f"time budget hit before {book}")
                break
            meta = self.books.get(book) or {}
            if meta.get("search") not in ("kiwix-fulltext",):
                continue
            if routed and book in fallback and cands:
                if procedural:
                    # add() rejects all fallback hits on procedural queries when routed; skip 2s Xapian scan
                    continue
                if len(cands) >= 2:
                    # add() only accepts exact-title fallback hits when routed; suggest() checks titles in ~10ms
                    content = meta["content"]
                    for term in [phrase] + ([specific[0]] if len(kws) > 1 and specific and specific[0] != phrase else []):
                        try:
                            for r, h in enumerate(self.kiwix.suggest(content, term, n=3)):
                                add(book, h, w * 0.9 * (1.0 / (1 + 0.5 * r)), "title")
                        except Exception:
                            pass
                    continue
            content = meta["content"]
            t0 = time.time()
            try:
                hits = self.kiwix.fulltext(content, phrase, n=6) if phrase else []
                if len(hits) < 2 and len(kws) > 2:  # AND semantics missed: retry with the 3 longest words
                    hits += self.kiwix.fulltext(content, " ".join(specific[:3]), n=5)
            except Exception as exc:
                self._log(f"{book}: search failed {exc}")
                hits = []
            for r, h in enumerate(hits):
                add(book, h, w * (1.0 / (1 + 0.35 * r)), "fulltext")
            # title suggestions: an exact article on the topic is usually the best source
            sugg_terms = [phrase] + ([specific[0]] if len(kws) > 1 and specific and specific[0] != phrase else [])
            aliases = self.catalog.get("aliases", {})
            alias_terms = [(aliases[k], k) for k in kws if k in aliases][:2]
            for term, alias_of in [(t, None) for t in sugg_terms[:2]] + alias_terms:
                try:
                    for r, h in enumerate(self.kiwix.suggest(content, term, n=3)):
                        add(book, h, w * 0.9 * (1.0 / (1 + 0.5 * r)), "title", alias_of=alias_of)
                except Exception:
                    pass
            self._log(f"{book}: {len(hits)} full-text hits in {time.time() - t0:.2f}s")
        return sorted(cands.values(), key=lambda c: -c["score"])

    def retrieve(self, question: str, budget_chars: int = 2600, max_pages: int = 3, max_per_source: int = 2,
                 passage_chars: int = 650,
                 time_budget: float = 12.0, books: list[str] | None = None) -> tuple[list[Passage], dict]:
        t0 = time.time()
        deadline = t0 + time_budget
        self.trace = []
        kws = keywords(question)
        qst = [stem(k) for k in kws]
        if books:
            plan = [(b, 1.0 - 0.1 * i) for i, b in enumerate(books) if b in self.books]
            cats = ["(forced)"]
        else:
            cats, plan = route(question, self.catalog)
        self._log(f"keywords={kws} categories={cats} plan={[(b, round(w, 2)) for b, w in plan]}")
        info = {"keywords": kws, "categories": cats, "plan": plan, "kiwix": "up"}
        weight = dict(plan)
        kiwix_up = self.kiwix.up()
        idf = self.word_weights(kws, plan) if kiwix_up else {}
        sidf = {stem(k): v * (0.3 if k in GENERIC else 1.0) for k, v in idf.items()} or \
            {stem(k): (0.3 if k in GENERIC else 1.0) for k in kws}

        pool: list[Passage] = []
        # 1) PDF books (local FTS)
        pdf_books = [b for b, _ in plan if (self.books.get(b) or {}).get("search") == "pdf-fts"]
        if pdf_books:
            for p in self.pdf.search(question, pdf_books, n=6):
                tst = set(stems(p.title))
                tcover = sum(v for k, v in sidf.items() if k in tst) / (sum(sidf.values()) or 1.0)
                p.score = (lexical_score(qst, p.text + " " + p.title, sidf) + 2.0 * tcover) * weight.get(p.book, 0.5)
                pool.append(p)
            self._log(f"pdf-fts {pdf_books}: {len(pool)} passages")

        # 2) Kiwix full-text books
        if any((self.books.get(b) or {}).get("search") == "kiwix-fulltext" for b, _ in plan):
            if not kiwix_up:
                info["kiwix"] = "down"
                self._log("kiwix-serve is not reachable")
            else:
                cands = self.candidates(question, plan, kws, deadline, idf)
                fetched = 0
                per_book: dict[str, int] = {}
                page_sigs = set()
                for c in cands:
                    if fetched >= max_pages or time.time() > deadline:
                        break
                    if per_book.get(c["book"], 0) >= 2:
                        continue
                    try:
                        text = self.kiwix.page_text(c["link"])
                    except Exception as exc:
                        self._log(f"fetch failed {c['link']}: {exc}")
                        continue
                    if re.search(r"\b(may refer to|may also refer to|can refer to)\b", text[:600], re.I):
                        self._log(f"skip disambiguation page {c['title']}")
                        continue
                    psig = re.sub(r"\W+", "", text.lower())[:300]
                    if psig in page_sigs:  # a redirect to an article we already have
                        continue
                    page_sigs.add(psig)
                    fetched += 1
                    per_book[c["book"]] = per_book.get(c["book"], 0) + 1
                    meta = self.books[c["book"]]
                    parts = split_passages(text, size=700)
                    for i, (sec, ptxt) in enumerate(parts[:200]):
                        lead = 0.6 if i == 0 else (0.25 if i < 3 else 0.0)  # article lead = definition
                        s = (lexical_score(qst, ptxt + " " + sec, sidf) + lead) * (0.6 + 0.4 * min(c["score"], 3.0) / 3.0)
                        pool.append(Passage(book=c["book"], book_title=meta["title"], title=c["title"],
                                            text=ptxt, section=sec, url=self.kiwix.base + c["link"], score=s,
                                            meta={"kind": "zim", "page_score": round(c["score"], 2), "idx": i}))
                    self._log(f"fetched {meta['title']} — {c['title']} (score {c['score']:.2f}, {len(parts)} passages)")

        # 3) select within the budget, at most N passages per article, best first
        pool.sort(key=lambda p: -p.score)
        chosen, used, per_src, seen = [], 0, {}, set()
        # make sure the top-routed searchable book is represented (e.g. WikiMed for medical)
        if plan:
            lead_books = [b for b, _ in plan if (self.books.get(b) or {}).get("search") == "kiwix-fulltext"][:1]
            firsts = [p for p in pool if p.book in lead_books and p.score > 0.3]
            if firsts and all(p.book not in lead_books for p in pool[:3]):
                best = firsts[0]
                pool.remove(best)
                pool.insert(2, best)
        for p in pool:
            if p.score <= 0.05:
                break
            sig = re.sub(r"\W+", "", p.text.lower())[:160]
            if sig in seen:  # the same PDF is shipped in two zimgit books
                continue
            seen.add(sig)
            key = (p.book, p.title)
            if per_src.get(key, 0) >= max_per_source:
                continue
            if p.meta.get("kind") == "pdf" and len(p.text) < 450:
                nxt = self.pdf.neighbor(p)
                if nxt:
                    p.text = p.text + " " + nxt
            txt = best_window(p.text, qst, max_chars=passage_chars, idf=sidf)
            if used + len(txt) > budget_chars:
                if used > budget_chars * 0.6:
                    break
                continue
            p.text = txt
            chosen.append(p)
            used += len(txt)
            per_src[key] = per_src.get(key, 0) + 1
        if used < budget_chars * 0.6:  # few distinct sources: allow more passages from the best ones
            for p in pool:
                if p in chosen or p.score <= 0.3:
                    continue
                p.text = best_window(p.text, qst, max_chars=passage_chars, idf=sidf)
                if len(p.text) + used > budget_chars:
                    continue
                sig = re.sub(r"\W+", "", p.text.lower())[:160]
                if any(re.sub(r"\W+", "", c.text.lower())[:160] == sig for c in chosen):
                    continue
                if per_src.get((p.book, p.title), 0) >= max_per_source + 2:
                    continue
                chosen.append(p)
                used += len(p.text)
                per_src[(p.book, p.title)] = per_src.get((p.book, p.title), 0) + 1
        info["elapsed"] = round(time.time() - t0, 2)
        info["chars"] = used
        info["trace"] = list(self.trace)
        return chosen, info


def format_sources(passages: list[Passage], start: int = 1) -> str:
    blocks = []
    for i, p in enumerate(passages, start):
        blocks.append(f"[{i}] {p.source}\n{p.text}")
    return "\n\n".join(blocks)
