"""Routed library search (kiwix.py) and its use by ZimLibrary."""
import json
import os
import sqlite3
import types

import pytest

from ironclad_voice import kiwix as kx
from ironclad_voice.library import ZimLibrary

CAT = {
    "routes": {
        "medical": {"books": ["wikimed", "fieldmed"], "boost": 1.2, "keywords": ["bleed*", "hypotherm*", "wound*"]},
        "linux": {"books": ["unix"], "keywords": ["linux", "files", "find"]},
    },
    "fallback": ["wikipedia"],
    "books": [
        {"name": "wikimed", "title": "WikiMed", "content": "wikimed_2026", "search": "kiwix-fulltext"},
        {"name": "fieldmed", "title": "Field Medicine", "content": "fieldmed_2024", "search": "pdf-fts"},
        {"name": "unix", "title": "Unix Q&A", "content": "unix_2026", "search": "kiwix-fulltext"},
        {"name": "wikipedia", "title": "Wikipedia", "content": "wikipedia_2026", "search": "kiwix-fulltext"},
        {"name": "game", "title": "Game wiki", "content": "survivors_2026", "search": "kiwix-fulltext",
         "exclude": True, "file": "/x/survivors_2026.zim"},
    ],
}


def test_route_medical_and_fallback():
    cats, plan = kx.route("How do I stop severe bleeding?", CAT)
    assert cats == ["medical"]
    assert [b for b, _ in plan] == ["wikimed", "fieldmed", "wikipedia"]
    cats, plan = kx.route("Who was Julius Caesar?", CAT)
    assert cats == [] and plan == [("wikipedia", 1.0)]
    assert "game" not in [b for b, _ in kx.route("game survivors", CAT)[1]]  # excluded books never routed


def test_keywords_and_stems():
    assert kx.keywords("How do I find files over 1GB?") == ["find", "files", "1gb"]
    assert kx.stem("purify") == kx.stem("purifying")[:len(kx.stem("purify"))] or kx.stem("purify") == "purif"


def test_html_to_text_drops_chrome_and_references():
    raw = ("<html><head><title>x</title></head><body><nav>menu</nav><p>Balun converts balanced "
           "to unbalanced.<sup class='reference'>[1]</sup></p><div class='comment'>nice post</div>"
           "<h2 id='Types'>Types</h2><p>Current balun.</p><h2 id='References'>References</h2><p>cite</p></body></html>")
    t = kx.html_to_text(raw)
    assert "Balun converts balanced to unbalanced." in t and "## Types" in t and "Current balun." in t
    assert "menu" not in t and "nice post" not in t and "cite" not in t and "[1]" not in t


def test_split_passages_keeps_sections():
    lead = "Hypothermia is a low body temperature. " * 5
    text = lead + "\n\n## Treatment\nWarm the person slowly. " + "More words here. " * 60
    parts = kx.split_passages(text, size=300)
    assert parts[0] == ("", lead.strip())
    assert all(sec == "Treatment" for sec, _ in parts[1:]) and all(len(p) <= 460 for _, p in parts)
    # short sections (iFixit steps) stay together with their headings
    steps = kx.split_passages("## Step 1\nPower off.\n\n## Step 2\nRemove 6 screws.\n\n## Step 3\nUnplug battery.", 300)
    assert steps == [("Step 1", "Power off. Step 2: Remove 6 screws. Step 3: Unplug battery.")]


def test_best_window_picks_matching_sentences():
    t = "Dogs bark. " * 30 + "Bleach kills germs in water. Boil water for one minute. " + "Cats meow. " * 30
    w = kx.best_window(t, [kx.stem("boil"), kx.stem("water")], max_chars=120)
    assert "Boil water" in w and len(w) < 140


def test_kiwix_refuses_non_loopback():
    with pytest.raises(ValueError):
        kx.Kiwix("http://192.168.1.5:8080")
    kx.Kiwix("http://127.0.0.1:8080")


def make_pdf_index(path):
    con = sqlite3.connect(path)
    con.execute("CREATE VIRTUAL TABLE pages USING fts5(book UNINDEXED, book_title UNINDEXED, doc_title, "
                "file UNINDEXED, page UNINDEXED, text, tokenize='porter unicode61')")
    con.execute("INSERT INTO pages VALUES ('fieldmed','Field Medicine','Where There Is No Doctor',"
                "'fieldmed_2024/files/a.pdf',129,'To stop severe bleeding press hard on the wound with a clean cloth.')")
    con.execute("INSERT INTO pages VALUES ('fieldmed','Field Medicine','Where There Is No Doctor',"
                "'fieldmed_2024/files/a.pdf',130,'Raise the injured leg above the heart.')")
    con.commit()
    con.close()


class FakeKiwix:
    base = "http://127.0.0.1:8080"
    pages = {"/content/wikimed_2026/Bleeding": "<p>Bleeding is blood escaping the circulatory system. "
                                               "Direct pressure stops most bleeding.</p>"}

    def up(self):
        return True

    def count(self, content, w):
        return 10

    def fulltext(self, content, pattern, n=6):
        return [{"title": "Bleeding", "link": "/content/wikimed_2026/Bleeding"}] if content == "wikimed_2026" else []

    def suggest(self, content, term, n=5):
        return []

    def page_text(self, link):
        return kx.html_to_text(self.pages[link])


def test_retriever_mixes_kiwix_and_pdf(tmp_path):
    make_pdf_index(tmp_path / "pdf.sqlite")
    r = kx.Retriever(CAT, kiwix=FakeKiwix(), pdf_index=kx.PdfIndex(tmp_path / "pdf.sqlite"))
    ps, info = r.retrieve("how do I stop severe bleeding")
    books = {p.book for p in ps}
    assert {"wikimed", "fieldmed"} <= books and info["categories"] == ["medical"]
    pdf = [p for p in ps if p.book == "fieldmed"][0]
    assert "press hard" in pdf.text and "Raise the injured leg" in pdf.text  # short chunk + its neighbor
    assert pdf.source.startswith("Field Medicine — Where There Is No Doctor")


def test_zimlibrary_uses_routed_retriever(cfg, tmp_path):
    make_pdf_index(tmp_path / "pdf.sqlite")
    r = kx.Retriever(CAT, kiwix=FakeKiwix(), pdf_index=kx.PdfIndex(tmp_path / "pdf.sqlite"))
    zl = ZimLibrary(cfg, retriever=r)
    res = zl.search("stop severe bleeding", k=2, medical_only=True, time_budget=4.0)
    assert res and res[0].kind == "zim" and res[0].meta["book"] in ("wikimed", "fieldmed")
    assert all(":" in p.source for p in res)


def test_zimlibrary_falls_back_without_catalog_and_skips_excluded(cfg):
    lib = cfg["library_dir"]
    for n in ["wikimed_en_all_2026-01.zim", "survivors_2026.zim"]:
        open(os.path.join(lib, n), "wb").write(b"")
    json.dump({"books": CAT["books"], "routes": CAT["routes"]}, open(os.path.join(lib, "catalog.json"), "w"))
    cfg = dict(cfg, catalog_path=os.path.join(lib, "catalog.json"), kiwix_url="http://127.0.0.1:9")
    zl = ZimLibrary(cfg, opener=lambda p: types.SimpleNamespace(), search_fn=lambda a, q, k: [])
    assert [z.name for z in zl.zim_files()] == ["wikimed_en_all_2026-01.zim"]  # game wiki excluded
    assert zl.retriever() is None          # kiwix-serve not reachable on :9 -> libzim fallback
    assert zl.search("bleeding") == []


def test_spanish_words_are_matched_without_accents():
    from ironclad_voice.kiwix import words, keywords
    assert words("¿Qué es la fiebre? Médico, niño, congelación") == ["que", "es", "la", "fiebre", "medico", "nino", "congelacion"]
    assert "medico" in keywords("necesito un médico")
