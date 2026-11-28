import json
import os

import pytest

from ironclad_voice.stt import SpeechToTextUnavailable, WhisperSTT, clean_transcript, parse_whisper_json


def make_runner(results, calls):
    """results: list of (language, text) returned on successive whisper runs."""
    def run(cmd, **kw):
        calls.append(cmd)
        lang, text = results[len(calls) - 1]
        base = cmd[cmd.index("-of") + 1]
        with open(base + ".json", "w") as f:
            json.dump({"result": {"language": lang}, "transcription": [{"text": " " + text}]}, f)
        class P:
            returncode = 0
            stderr = b""
        return P()
    return run


def setup_bin(cfg, model="ggml-base.bin"):
    b = cfg["whisper_bin"]
    open(b, "w").write("#!/bin/sh\n")
    os.chmod(b, 0o755)
    open(os.path.join(os.path.dirname(b), model), "wb").write(b"x")


def test_transcribe_spanish(cfg):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_runner([("es", "¿Dónde le duele?")], calls))
    assert stt.model().endswith("ggml-base.bin")  # small missing -> base fallback
    assert stt.transcribe("x.wav") == ("¿Dónde le duele?", "es")
    assert calls[0][calls[0].index("-l") + 1] == "auto"


def test_prefers_small(cfg):
    setup_bin(cfg, "ggml-small.bin")
    setup_bin(cfg, "ggml-base.bin")
    assert WhisperSTT(cfg).model().endswith("ggml-small.bin")


def test_third_language_rerun_forced(cfg):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_runner([("pt", "onde doi"), ("es", "dónde duele")], calls))
    text, lang = stt.transcribe("x.wav")
    assert (text, lang) == ("dónde duele", "es")
    assert calls[1][calls[1].index("-l") + 1] == "es"


def test_unavailable(cfg):
    with pytest.raises(SpeechToTextUnavailable):
        WhisperSTT(cfg).transcribe("x.wav")
    assert not WhisperSTT(cfg).available()


def test_parse_and_clean():
    assert parse_whisper_json({"result": {"language": "en"}, "transcription": [{"text": " hi"}, {"text": " there"}]}) == ("hi there", "en")
    assert clean_transcript(" [BLANK_AUDIO] ") == ""
    assert clean_transcript("Find big files.") == "Find big files"


# ---------------------------------------------------------------- conversation turns
from ironclad_voice.stt import detected_lang_p, known_word_hit, pick_language, token_score  # noqa: E402
from conftest import write_wav  # noqa: E402


def make_full_runner(results, calls):
    """results: list of (language, [(token, p), ...], lang_p or None) per successive run."""
    def run(cmd, **kw):
        calls.append(cmd)
        lang, toks, lang_p = results[len(calls) - 1]
        base = cmd[cmd.index("-of") + 1]
        text = "".join(t for t, _ in toks)
        with open(base + ".json", "w") as f:
            json.dump({"result": {"language": lang}, "transcription": [
                {"text": text, "tokens": [{"text": "[_BEG_]", "p": 0.99}] +
                 [{"text": t, "p": p} for t, p in toks]}]}, f)

        class P:
            returncode = 0
            stderr = (f"whisper_full_with_state: auto-detected language: {lang} (p = {lang_p})\n"
                      if lang_p is not None else "").encode()
        return P()
    return run


def test_token_score_and_lang_p():
    data = {"transcription": [{"tokens": [{"text": "[_BEG_]", "p": 0.9}, {"text": " Hi", "p": 0.8},
                                          {"text": ".", "p": 0.1}, {"text": " there", "p": 0.6}]}]}
    assert token_score(data) == 0.7
    assert token_score({"transcription": [{"text": "x"}]}) is None
    assert detected_lang_p("... auto-detected language: es (p = 0.939296)\n") == 0.939296
    assert detected_lang_p("") is None


def test_known_words_ignore_accents():
    assert known_word_hit("Sí.", "es") and known_word_hit("Okay!", "en")
    assert not known_word_hit("Siva", "es") and not known_word_hit("Seave", "en")


def test_pick_language_rules():
    en = {"lang": "en", "text": "Seave", "score": 0.20}
    es = {"lang": "es", "text": "Sí", "score": 0.18}
    assert pick_language([en, es]) == (es, "words")
    en2 = {"lang": "en", "text": "Seave", "score": 0.20}
    es2 = {"lang": "es", "text": "Siva", "score": 0.15}
    assert pick_language([en2, es2]) == (en2, "confidence")
    es3 = {"lang": "es", "text": "Pare", "score": 0.6}
    assert pick_language([en2, es3]) == (es3, "confidence")
    assert pick_language([en2, {"lang": "es", "text": "", "score": 0.9}]) == (en2, "only-text")


def test_turn_long_confident_clip_is_one_pass(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("es", [(" La bomba pierde aceite", 0.9)], 0.97)], calls))
    wav = write_wav(tmp_path / "a.wav", 2.5)
    text, lang, info = stt.transcribe_turn(wav, prev_lang="en")
    assert (text, lang) == ("La bomba pierde aceite", "es") and info["passes"] == 1
    assert "-ojf" in calls[0] and "-np" not in calls[0]


def test_turn_short_si_heard_as_english_is_fixed(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("en", [(" Seave", 0.2)], 0.66),
                                                ("es", [(" Sí", 0.3)], None)], calls))
    wav = write_wav(tmp_path / "s.wav", 0.5)
    text, lang, info = stt.transcribe_turn(wav, prev_lang="en")
    assert (text, lang) == ("Sí", "es") and info["how"] == "words" and info["passes"] == 2
    assert calls[1][calls[1].index("-l") + 1] == "es"


def test_turn_low_confidence_long_clip_rechecked(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("es", [(" Pade", 0.3), (" esa", 0.4)], 0.15),
                                                ("en", [(" Pay", 0.2), (" bes", 0.3)], None)], calls))
    wav = write_wav(tmp_path / "p.wav", 1.5)
    text, lang, info = stt.transcribe_turn(wav, prev_lang="en")
    assert lang == "es" and info["passes"] == 2 and info["how"] == "confidence"


def test_turn_unsure_clip_with_own_language_words_is_not_rechecked(cfg, tmp_path):
    """'Pade eso' is unsure (p 0.15) but its words are Spanish and no English ones: no second pass."""
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("es", [(" Pade", 0.3), (" eso", 0.4)], 0.15)], calls))
    text, lang, info = stt.transcribe_turn(write_wav(tmp_path / "p.wav", 1.5), prev_lang="en")
    assert (text, lang) == ("Pade eso", "es") and info["passes"] == 1 and len(calls) == 1


def test_settled_by_words_rules():
    from ironclad_voice.stt import settled_by_words, word_hits
    assert word_hits("Me duele aquí") == (2, 0)           # duele, aqui (me is not in the list)
    assert word_hits("Turn it off") == (0, 1)
    assert settled_by_words("Me duele aquí", "es")          # Spanish words only
    assert settled_by_words("Sí", "es")
    assert settled_by_words("Turn it off", "en")            # English words only
    assert not settled_by_words("Seave", "en")              # no known word: check the other language
    assert not settled_by_words("Yes que bueno", "en")      # both languages' words: check
    assert not settled_by_words("Yes que bueno", "es")
    assert not settled_by_words("", "es")


def test_turn_empty_text_no_second_pass(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("en", [(" [BLANK_AUDIO]", 0.5)], 0.5),
                                                ("en", [(" [BLANK_AUDIO]", 0.5)], None)], calls))
    text, lang, info = stt.transcribe_turn(write_wav(tmp_path / "b.wav", 0.5))
    assert text == "" and len(calls) == 2      # one forced retry, then no check of the other language


def test_plain_transcribe_still_uses_np(cfg):
    setup_bin(cfg)
    calls = []
    WhisperSTT(cfg, run=make_runner([("en", "hi")], calls)).transcribe("x.wav")
    assert "-np" in calls[0] and "-oj" in calls[0]


def test_turn_short_but_confident_english_not_flipped_by_turn_taking(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("en", [(" Turn", 0.5), (" it", 0.6), (" off", 0.5)], 0.9),
                                                ("es", [(" Turnit", 0.5), (" off", 0.5)], None)], calls))
    text, lang, info = stt.transcribe_turn(write_wav(tmp_path / "t.wav", 0.7), prev_lang="en")
    # "it" is English and nothing is Spanish: the second look is skipped, so turn-taking cannot flip it
    assert lang == "en" and info["passes"] == 1 and info["how"] == "auto"


def test_turn_short_and_very_sure_is_one_pass(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("en", [(" Stop", 0.9)], 0.99)], calls))
    assert stt.transcribe_turn(write_wav(tmp_path / "t.wav", 0.6), prev_lang="en")[1] == "en"
    assert len(calls) == 1


def test_turn_empty_but_unsure_retries_forced_then_checks_other(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("es", [], 0.13),
                                                ("es", [(" Jame", 0.5), (" doctor", 0.6)], None),
                                                ("en", [(" Jameal", 0.2), (" doctor", 0.4)], None)], calls))
    text, lang, info = stt.transcribe_turn(write_wav(tmp_path / "d.wav", 1.5), prev_lang="en")
    assert (text, lang) == ("Jame doctor", "es") and info["passes"] == 3 and info["how"] == "confidence"


def test_turn_empty_and_sure_is_noise_one_pass(cfg, tmp_path):
    setup_bin(cfg)
    calls = []
    stt = WhisperSTT(cfg, run=make_full_runner([("en", [], 0.9)], calls))
    assert stt.transcribe_turn(write_wav(tmp_path / "n.wav", 1.5))[0] == "" and len(calls) == 1


def test_pick_language_on_real_noisy_candidates():
    """Forced English / forced Spanish transcripts of the benchmark clips with background noise."""
    def c(en_text, en_s, es_text, es_s):
        return [{"lang": "en", "text": en_text, "score": en_s}, {"lang": "es", "text": es_text, "score": es_s}]
    cases = [  # (candidates, previous speaker, expected language)
        (c("pare del sangrado", 0.563, "pare el sangrado", 0.579), "es", "es"),
        (c("Padde y eso.", 0.343, "Pade eso.", 0.423), "es", "es"),
        (c("Hi", 0.873, "¡Hi!", 0.704), "es", "en"),
        (c("Tenga cuidado", 0.45, "Tenga cuidado.", 0.724), "es", "es"),
        (c("Jameal doctor", 0.325, "Jame al doctor", 0.575), "es", "es"),
        (c("Tell me if you feel pain in the chest or you need air.", 0.547,
           "Dígame si siente dolor en el pecho o le falta al aire.", 0.886), "es", "es"),
        (c("This is the road.", 0.24, "Está en roto.", 0.556), "en", "es"),
        (c("Turn it off.", 0.894, "Turn it off.", 0.854), "en", "en"),
        (c("Top the bleeding.", 0.821, "Top the bleeding", 0.621), "en", "en"),
        (c("Is it broken?", 0.913, "¿Es esto?", 0.166), "en", "en"),
        (c("need a wrench", 0.783, '"Nita wrench"', 0.492), "en", "en"),
    ]
    for cands, prev, want in cases:
        assert pick_language(cands, prev)[0]["lang"] == want, cands
