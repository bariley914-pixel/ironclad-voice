from ironclad_voice.phrases import FIRST_AID, PHRASES, is_phrase_request, match_card, match_phrase


def test_every_card_and_phrase_is_bilingual():
    for c in FIRST_AID:
        assert c["en"] and len(c["en"]) == len(c["es"]), c["id"]
        assert c["title"]["en"] and c["title"]["es"]
    for p in PHRASES:
        assert p["en"] and p["es"] and p["keys"]


def test_core_phrases_present():
    es = {p["es"] for p in PHRASES}
    assert "¿Está herido?" in es and "¿Dónde le duele?" in es


def test_card_matching_both_languages():
    cases = {
        "my buddy is bleeding bad from his arm": "bleeding",
        "está sangrando mucho": "bleeding",
        "he's not breathing": "cpr",
        "no respira": "cpr",
        "se está ahogando con comida": "choking",
        "ammonia leak in the engine room": "chemical",
        "fell off the ladder": "fracture",
        "se quemó la mano": "burn",
        "he is having a seizure": "seizure",
    }
    for text, cid in cases.items():
        assert match_card(text)["id"] == cid, text
    assert match_card("what time is it") is None


def test_phrase_requests():
    assert is_phrase_request("ask where does it hurt")
    assert is_phrase_request("pregúntele si es alérgico")
    assert not is_phrase_request("he is bleeding")
    assert match_phrase("ask where does it hurt")["id"] == "where"
    assert match_phrase("tell them help is on the way")["id"] == "coming"


def test_card_structure_and_review_marks():
    from ironclad_voice.phrases import GENERAL_CARD, REVIEWED_BY_CLINICIAN
    ids = [c["id"] for c in FIRST_AID]
    assert len(ids) == len(set(ids)), "duplicate card ids"
    for c in FIRST_AID:
        assert 3 <= len(c["en"]) <= 6, c["id"]
        assert all(step.strip() for step in c["en"] + c["es"]), c["id"]
        assert "wikipedia" not in " ".join(c["en"] + c["es"]).lower(), c["id"]
    # every reviewed mark must name a real card
    assert REVIEWED_BY_CLINICIAN <= set(ids)
    # the fallback card always tells the person to call 911, in both languages
    assert "911" in GENERAL_CARD["en"][0] and "911" in GENERAL_CARD["es"][0]


def test_new_cards_route_correctly():
    assert match_card("the baby is choking")["id"] == "infant"
    assert match_card("infant not breathing well")["id"] == "infant"
    assert match_card("my head hurts and I feel dizzy")["id"] == "head"
    assert match_card("se golpeó la cabeza")["id"] == "head"
    assert match_card("someone breathed chlorine gas")["id"] == "chemical"
    assert match_card("xq zz pplk") is None


def test_emergency_fallback_is_not_wikipedia(tmp_path):
    from ironclad_voice.modes import EmergencyMode

    class Zims:
        def search(self, *a, **k):   # an unrelated article: must not be quoted
            from ironclad_voice.library import Passage
            return [Passage(source="Wikipedia: XQ-11", text="XQ-11 is a made-up aircraft.", score=1.0)]

    r = EmergencyMode(Zims(), None).handle("xq zz pplk", "en")
    assert "911" in r.display and "XQ-11" not in r.display and "aircraft" not in r.display


def test_practical_cards_route_correctly():
    cases = {
        "carbon monoxide alarm went off, my kid has a headache": "co",
        "we ran the generator in the garage and feel sick": "co",
        "intoxicación por monóxido de carbono en casa": "co",
        "he swallowed pills, an overdose": "poison",
        "the child drank bleach": "poison",
        "bleach splashed in my eyes": "chemical",
        "rattlesnake bit my hand": "snake",
        "me mordió una serpiente": "snake",
        "vomiting and diarrhea all day": "dehydrate",
        "deshidratación por diarrea": "dehydrate",
        "vomiting after I hit my head": "head",
    }
    for text, cid in cases.items():
        got = match_card(text)
        assert got and got["id"] == cid, (text, got and got["id"])


def test_practical_cards_have_safe_steps():
    by_id = {c["id"]: c for c in FIRST_AID}
    assert "Poison Help" in by_id["poison"]["en"][0] and "1-800-222-1222" in by_id["poison"]["en"][0]
    assert any("Do not cut" in s for s in by_id["snake"]["en"])
    assert any("Never run a generator" in s for s in by_id["co"]["en"])
    assert any("325 mg" in s for s in by_id["heart"]["en"])
