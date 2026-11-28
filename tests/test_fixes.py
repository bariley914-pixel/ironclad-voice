from ironclad_voice.chat import turn_segments
from ironclad_voice.fixes import fix_spanish


def test_known_mishearings_fixed():
    cases = {
        "como te llames": "¿Cómo te llamas?", "Cómo te llames?": "¿Cómo te llamas?",
        "Jame al doctor": "Llame al doctor", "Díame la doctor": "Llame al doctor",
        "Djamia al doctor.": "Llame al doctor", "Jame a la doctora": "Llame a la doctora",
        "jáme la la policía": "Llame a la policía",
        "Me tuéle aquí": "Me duele aquí", "Me tú le aquí": "Me duele aquí",
        "Mecesito ayuda": "Necesito ayuda", "Apare eso": "Apague eso", "Apare vieso": "Apague eso",
        "Siva": "Sí", "C, S, C, S, C, S": "Sí", "C": "Sí", "S": "Sí",
        "Alúdeme": "Ayúdeme", "aludeme por favor": "Ayúdeme por favor",
        "¿cómo se llana usted?": "¿Cómo se llama usted?", "Como se llana usted": "¿Cómo se llama usted?",
        "tienia guá": "¿Tiene agua?", "Tienia gua": "¿Tiene agua?",
        "pare del sangrado": "Pare el sangrado",
    }
    for heard, want in cases.items():
        assert fix_spanish(heard) == (want, True), heard


def test_real_spanish_left_alone():
    for t in ["Pare eso", "para eso", "Me duele la cabeza", "Necesito agua", "como te llamas",
              "Llame al doctor", "Sí señor", "Tienes agua", "comoquiera que te llames, ven",
              "Me tome aquí", "Apague eso", "Dele 5 mg de morfina", "Llame al 911", ""]:
        out, changed = fix_spanish(t)
        assert not changed and out == t, t


def test_numbers_never_change():
    assert fix_spanish("Mecesito 2 vendas") == ("Necesito 2 vendas", True)
    assert fix_spanish("Jame al doctor 3") == ("Jame al doctor 3", False)


def test_screen_shows_what_was_heard():
    segs = turn_segments({"heard": "Llame al doctor", "heard_raw": "Jame al doctor", "lang": "es",
                          "translation": "Call the doctor"})
    assert "Llame al doctor" in segs[0][0] and "Jame al doctor" in segs[0][0] and "corrected" in segs[0][0]
