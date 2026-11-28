from ironclad_voice.lang import guess_lang, msg, norm, normalize_lang, other, split_sentences


def test_guess_lang():
    assert guess_lang("¿Dónde le duele?") == "es"
    assert guess_lang("me duele el pecho") == "es"
    assert guess_lang("where does it hurt") == "en"
    assert guess_lang("") == "en"


def test_normalize_lang():
    assert normalize_lang("en") == "en"
    assert normalize_lang("es") == "es"
    assert normalize_lang("pt", "obrigado") == "es"      # romance -> Spanish
    assert normalize_lang("de", "where is the pump") == "en"
    assert normalize_lang("", "necesito ayuda por favor") == "es"


def test_other_and_norm():
    assert other("en") == "es" and other("es") == "en"
    assert norm("¿Ejecútalo, por favor!") == "ejecutalo por favor"


def test_split_sentences():
    assert split_sentences("Hola. ¿Dónde está? Bien!") == ["Hola.", "¿Dónde está?", "Bien!"]
    assert split_sentences("") == []


def test_msg_in_both_languages():
    assert msg("cancelled", "es") == "Cancelado."
    assert msg("mode", "en", "Coding") == "Mode: Coding"
