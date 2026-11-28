from ironclad_voice.chat import ChatLog, turn_segments


def test_english_turn_left_spanish_turn_right():
    en = turn_segments({"heard": "Where does it hurt", "lang": "en", "translation": "¿Dónde duele?"})
    assert en[0] == ("EN → ES   Where does it hurt\n", "heard_en")
    assert en[1] == ("¿Dónde duele?\n", "tr_en")
    es = turn_segments({"heard": "Me duele aquí", "lang": "es", "translation": "It hurts here"})
    assert es[0][1] == "heard_es" and es[1] == ("It hurts here\n", "tr_es")


def test_uncertain_turn_marked():
    segs = turn_segments({"heard": "Mecesito ayuda", "lang": "es", "translation": "The Commission...",
                          "uncertain": True})
    assert segs[1] == ("? The Commission...\n", "unc_es")
    assert "repeat" in segs[2][0] and "repetir" in segs[2][0]


def test_log_newest_last_and_capped():
    log = ChatLog(max_turns=3)
    log.add_divider("Conversation started", now=0)
    for i in range(4):
        log.add_turn({"heard": f"h{i}", "lang": "en", "translation": f"t{i}"})
    txt = log.text()
    assert "Conversation started" not in txt and "h0" not in txt
    assert txt.index("t1") < txt.index("t2") < txt.index("t3")
    log.clear()
    assert log.text() == ""
