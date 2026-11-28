import hashlib
import os
import time

from ironclad_voice.library import (LibraryIndex, Passage, ZimLibrary, best_excerpt, chunk_text,
                                    cosine, strip_html)


class FakeEmbed:
    """Bag-of-words hashed vectors: similar words -> similar vectors. Deterministic."""
    def __init__(self):
        self.calls = 0

    def embed(self, model, texts, keep_alive="5m"):
        self.calls += 1
        out = []
        for t in texts:
            v = [0.0] * 64
            for w in t.lower().split():
                w = w.strip(".,:;!?")
                if w in ("search_document", "search_query"):
                    continue
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
            out.append(v)
        return out


def test_chunk_and_html():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 50 for i in range(10))
    chunks = chunk_text(text, size=400, overlap=50)
    assert len(chunks) > 3 and all(len(c) <= 460 for c in chunks)
    assert strip_html("<p>Hi&amp;bye</p><script>x()</script>") == "Hi&bye"
    assert cosine([1, 0], [1, 0]) == 1.0 and cosine([0, 0], [1, 1]) == 0.0


def test_best_excerpt_prefers_matching_sentences():
    t = "The sky is blue. R-404A pressure at 35F is about 75 psig. Dogs bark."
    assert "404A" in best_excerpt(t, "R-404A pressure", max_chars=60)


def make_lib(cfg):
    lib = cfg["library_dir"]
    open(os.path.join(lib, "refrigeration.txt"), "w").write(
        "Compressor short cycling is often caused by a low refrigerant charge or a bad pressure switch.\n\n"
        "Check the superheat and the low pressure cutout setting before replacing parts.")
    os.makedirs(os.path.join(lib, "conveyors"))
    open(os.path.join(lib, "conveyors", "vfd.html"), "w").write(
        "<html><body><h1>VFD faults</h1><p>Fault OC1 means overcurrent during acceleration. "
        "Increase the accel time or check the motor for a jam.</p></body></html>")
    open(os.path.join(lib, "photo.jpg"), "wb").write(b"\xff\xd8")  # ignored
    return lib


def test_build_and_search_hybrid(cfg):
    make_lib(cfg)
    fe = FakeEmbed()
    idx = LibraryIndex(cfg, client=fe)
    files, chunks = idx.build(progress=lambda m: None)
    assert files == 2 and chunks >= 2
    res = idx.search("VFD overcurrent fault OC1")
    assert res and res[0].source == "vfd.html" and "OC1" in res[0].text
    res = idx.search("compressor short cycling")
    assert res[0].source == "refrigeration.txt"


def test_incremental_and_delete(cfg):
    lib = make_lib(cfg)
    idx = LibraryIndex(cfg, client=None)       # keyword-only (Ollama down)
    idx.build(progress=lambda m: None)
    assert idx.build(progress=lambda m: None) == (0, 0)   # nothing changed
    os.unlink(os.path.join(lib, "refrigeration.txt"))
    idx.build(progress=lambda m: None)
    assert idx.search("compressor") == []
    assert idx.search("overcurrent")[0].source == "vfd.html"


def test_embedding_failure_falls_back(cfg):
    make_lib(cfg)

    class Broken:
        def embed(self, *a, **k):
            raise OSError("ollama down")
    idx = LibraryIndex(cfg, client=Broken())
    msgs = []
    idx.build(progress=msgs.append)
    assert any("keyword search still works" in m for m in msgs)
    assert idx.search("superheat")[0].source == "refrigeration.txt"


def test_search_without_index(cfg):
    assert LibraryIndex(cfg).search("anything") == []


class FakeItem:
    def __init__(self, html):
        self.content = memoryview(html.encode())


class FakeEntry:
    def __init__(self, title, html):
        self.title, self._html = title, html

    def get_item(self):
        return FakeItem(self._html)


class FakeArchive:
    def __init__(self, pages):
        self.pages = pages

    def get_entry_by_path(self, p):
        return FakeEntry(p, self.pages[p])


def test_zim_search_and_medical_filter(cfg):
    lib = cfg["library_dir"]
    for n in ["wikipedia_en_all_maxi_2026-01.zim", "wikimed_en_all_2026-01.zim", "ifixit_en_all.zim"]:
        open(os.path.join(lib, n), "wb").write(b"")
    pages = {"Bleeding": "<p>Apply direct pressure to stop bleeding.</p>"}
    zl = ZimLibrary(cfg, opener=lambda p: FakeArchive(pages), search_fn=lambda arc, q, k: ["Bleeding"])
    assert [z.name for z in zl.zim_files(medical_only=True)] == ["wikimed_en_all_2026-01.zim"]
    res = zl.search("bleeding", k=2, medical_only=True)
    assert len(res) == 1 and res[0].source == "wikimed: Bleeding" and "direct pressure" in res[0].text
    assert len(zl.search("bleeding", k=5)) == 3


def test_broken_zim_is_skipped(cfg):
    open(os.path.join(cfg["library_dir"], "bad.zim"), "wb").write(b"")

    def boom(p):
        raise RuntimeError("corrupt")
    assert ZimLibrary(cfg, opener=boom).search("x") == []


def test_libzim_paths_and_keyword_fallback(monkeypatch):
    """Fake libzim 4.x API: get_results() returning objects with .path, AND-semantics search."""
    import sys
    import types
    from ironclad_voice.library import libzim_paths

    docs = {"Snakebite": "snake bite venom hospital", "Sunburn": "sun skin burn"}

    class R:
        def __init__(self, p):
            self.path = p

    class Search:
        def __init__(self, q):
            self.q = q.split()

        def get_results(self, start, n):
            return [R(p) for p, t in docs.items() if all(w in t.split() for w in self.q)][start:n]

    class Query:
        def set_query(self, q):
            self.q = q
            return self

    class Searcher:
        def __init__(self, arc):
            pass

        def search(self, q):
            return Search(q.q)

    mod = types.ModuleType("libzim.search")
    mod.Query, mod.Searcher = Query, Searcher
    monkeypatch.setitem(sys.modules, "libzim", types.ModuleType("libzim"))
    monkeypatch.setitem(sys.modules, "libzim.search", mod)
    arc = types.SimpleNamespace(has_fulltext_index=True)
    assert libzim_paths(arc, "snake venom", 3) == ["Snakebite"]          # all words match
    assert libzim_paths(arc, "snake bite treatment", 3) == ["Snakebite"]  # AND misses -> per-word retry
    assert libzim_paths(types.SimpleNamespace(), "x", 3) == []
