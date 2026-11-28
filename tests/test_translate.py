import json

from ironclad_voice.translate import ArgosTranslator, find_packs


def make_pack(root, name, src, dst):
    d = root / name
    (d / "model").mkdir(parents=True)
    (d / "metadata.json").write_text(json.dumps({"from_code": src, "to_code": dst}))
    return d


def test_find_packs(cfg, tmp_path):
    root = tmp_path / "argos"
    make_pack(root, "en_es", "en", "es")
    make_pack(root, "translate-es_en-1_9", "es", "en")
    (root / "junk").mkdir()
    packs = find_packs([str(root)])
    assert set(packs) == {("en", "es"), ("es", "en")}


def test_translate_splits_sentences(cfg, tmp_path):
    make_pack(tmp_path / "argos", "en_es", "en", "es")
    seen = []

    def factory(pack_dir, src, dst):
        def run(sents):
            seen.append(sents)
            return [f"<{s}>" for s in sents]
        return run

    t = ArgosTranslator(cfg, backend_factory=factory)
    assert t.available("en", "es") and not t.available("es", "en")
    assert t.translate("Hello. How are you?", "en", "es") == "<Hello.> <How are you?>"
    assert seen == [["Hello.", "How are you?"]]
    assert t.translate("same", "en", "en") == "same"


def test_missing_pack_raises(cfg):
    import pytest
    from ironclad_voice.translate import TranslatorUnavailable
    with pytest.raises(TranslatorUnavailable):
        ArgosTranslator(cfg).translate("hola", "es", "en")


from ironclad_voice.translate import check_translation  # noqa: E402

BOGUS = ("The Commission's proposal for a Council Regulation (EC) No 1015 / 2006 on the common "
         "organization of the market in products and products of the Union.")


def test_sanity_flags_invented_long_output():
    assert check_translation("Mecesito ayuda", BOGUS) == (False, "too long")


def test_sanity_flags_loops_and_empty():
    assert check_translation("mainstream", "mainstre mainstre mainstre")[0] is False
    assert check_translation("Open the valve now please", "the valve the valve the valve")[0] is False
    assert check_translation("hola", "") == (False, "empty")


def test_sanity_passes_normal_translations():
    for src, out in [("Necesito ayuda", "I need help."),
                     ("¿Dónde está el hospital más cercano? Mi amigo se cortó la mano.",
                      "Where is the nearest hospital? My friend cut his hand."),
                     ("Stop the bleeding", "Detenga el sangrado"),
                     ("Sí", "Yes."),
                     ("Ok", "Está bien, de acuerdo, muy bien.")]:
        assert check_translation(src, out) == (True, ""), (src, out)
