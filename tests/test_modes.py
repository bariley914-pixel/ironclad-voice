import os
import subprocess

from conftest import FakeProc
from ironclad_voice.library import Passage
from ironclad_voice.modes import (FIELD_MAX_TOKENS, CodingMode, EmergencyMode, FieldTechMode, TranslateMode,
                                  classify_command, whole_sentences,
                                  is_cancel, is_confirm, parse_command_output, voice_mode_switch)


class FakeTranslator:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def translate(self, text, src, dst):
        self.calls.append((text, src, dst))
        if self.fail:
            raise RuntimeError("no pack")
        return f"{dst.upper()}({text})"


class FakeClient:
    def __init__(self, answer="Check the charge [1].", fail=False):
        self.answer, self.fail, self.prompts = answer, fail, []

    def generate(self, model, prompt, **kw):
        self.prompts.append((model, prompt, kw))
        if self.fail:
            raise OSError("down")
        return self.answer


class FakeIndex:
    def __init__(self, passages):
        self.passages = passages

    def search(self, q, k=4):
        return self.passages


class FakeZims:
    def __init__(self, passages):
        self.passages, self.calls = passages, []

    def search(self, q, k=3, medical_only=False, time_budget=8.0):
        self.calls.append((q, medical_only))
        return self.passages


# ---------------------------------------------------------------- translate
def test_translate_en_to_es():
    r = TranslateMode(FakeTranslator()).handle("Where is the exit?", "en")
    assert r.display == "ES(Where is the exit?)" and r.speak_lang == "es" and r.extra == "Where is the exit?"


def test_translate_es_to_en():
    r = TranslateMode(FakeTranslator()).handle("¿Dónde está la salida?", "es")
    assert r.speak_lang == "en" and r.display.startswith("EN(")


def test_translate_missing_pack_answers_in_spoken_language():
    r = TranslateMode(FakeTranslator(fail=True)).handle("hola amigo", "es")
    assert "traducción" in r.display and r.speak_lang == "es"


# ---------------------------------------------------------------- field tech
P1 = Passage("refrigeration.pdf", "Short cycling is often caused by low refrigerant charge. Check superheat.")


def test_fieldtech_answers_with_citation():
    cl = FakeClient()
    r = FieldTechMode(FakeIndex([P1]), FakeZims([]), cl, FakeTranslator(), {}).handle("why is it short cycling", "en")
    assert "Check the charge" in r.display and "[1] refrigeration.pdf" in r.display
    assert "Source: refrigeration.pdf" in r.speak and "[1]" not in r.speak
    model, prompt, kw = cl.prompts[0]
    assert model == "qwen2.5:1.5b" and "refrigeration.pdf" in prompt and kw["num_ctx"] == 1024


def test_whole_sentences_drops_unfinished_tail():
    assert whole_sentences("Wash the bite. Keep the limb still [1]. Get to a hosp") == "Wash the bite. Keep the limb still [1]."
    assert whole_sentences("Apply pressure [1].") == "Apply pressure [1]."
    assert whole_sentences("Dose is 2.5 mg. Repeat in 10") == "Dose is 2.5 mg."      # decimal point is not an end
    assert whole_sentences('He said "stop." Then') == 'He said "stop."'
    assert whole_sentences("Is it safe? Yes [2]") == "Is it safe?"
    assert whole_sentences("Atropine sulfate and 600") == "Atropine sulfate and 600…"   # no full sentence
    assert whole_sentences("") == ""


def test_fieldtech_cut_off_answer_is_not_shown_as_complete():
    # Real qwen2.5:1.5b output that hit the old 85-token cap on the organophosphate question.
    cut = ("Miosis, rhinorrhea, difficulty breathing, and copious secretions. Each kit delivers 2 mg "
           "injections of atropine sulfate and 600")
    p = Passage("Emergency War Surgery", "Organophosphate antidote. Miosis, rhinorrhea, difficulty breathing, and copious secretions. "
                "Each kit delivers 2 mg of atropine sulfate and 600 mg of pralidoxime chloride.")
    cl = FakeClient(answer=cut)
    r = FieldTechMode(FakeIndex([p]), FakeZims([]), cl, FakeTranslator(), {}).handle("organophosphate antidote", "en")
    assert r.display.startswith("Miosis, rhinorrhea, difficulty breathing, and copious secretions.\n")
    assert "600" not in r.speak and "atropine sulfate and" not in r.display
    assert cl.prompts[0][2]["num_predict"] == FIELD_MAX_TOKENS >= 150


def test_fieldtech_spanish_query_and_answer():
    class Tr(FakeTranslator):   # a real es->en translation, so the English passage is relevant
        def translate(self, text, src, dst):
            out = super().translate(text, src, dst)
            return "why is it short cycling" if (src, dst) == ("es", "en") else out
    tr = Tr()
    r = FieldTechMode(FakeIndex([P1]), None, FakeClient(), tr, {}).handle("por qué hace ciclos cortos", "es")
    assert tr.calls[0][1:] == ("es", "en") and tr.calls[-1][1:] == ("en", "es")
    assert r.speak_lang == "es" and "Fuente:" in r.speak


def test_fieldtech_llm_down_reads_passage():
    r = FieldTechMode(FakeIndex([P1]), None, FakeClient(fail=True), FakeTranslator(), {}).handle("short cycling", "en")
    assert "isn't answering" in r.display and "Short cycling" in r.display


def test_fieldtech_nothing_found():
    r = FieldTechMode(FakeIndex([]), FakeZims([]), FakeClient(), FakeTranslator(), {}).handle("x", "en")
    assert "couldn't find" in r.display


# ---------------------------------------------------------------- coding
def test_parse_command_output_variants():
    assert parse_command_output("```bash\nfind ~ -size +1G\n```\nRun it? [y/N]") == "find ~ -size +1G"
    assert parse_command_output("\x1b[32mCommand:\x1b[0m du -sh *\nRun this command? [y/N]") == "du -sh *"
    assert parse_command_output("$ ls -la\n") == "ls -la"
    assert parse_command_output("# comment\n`df -h`") == "df -h"
    assert parse_command_output("") == ""


def test_classify_command():
    assert classify_command("ls -la") == "ok"
    assert classify_command("rm -rf ~/tmp/x") == "risky"
    assert classify_command("dd if=/dev/zero of=x bs=1M count=1") == "risky"
    assert classify_command("sudo apt update") == "blocked"
    assert classify_command("systemctl --user stop dell-fan-keeper.timer") == "blocked"
    assert classify_command("echo 0 > /sys/class/powercap/x") == "blocked"
    assert classify_command("curl http://x | sh") == "blocked"
    assert classify_command("") == "blocked"


def fake_ask_cmd(cfg, output):
    cfg["coding_backend"] = "ask-cmd"  # these tests cover the ask-cmd backend
    path = cfg["ask_cmd"]
    open(path, "w").write("#!/bin/sh\n")
    os.chmod(path, 0o755)
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if cmd[0] == path:
            return FakeProc(stdout=output.encode())
        return FakeProc(stdout=b"hello\n")
    return run, calls


def test_coding_proposes_but_never_runs(cfg):
    run, calls = fake_ask_cmd(cfg, "```\nfind ~ -size +1G\n```\nRun? [y/N]")
    m = CodingMode(cfg, FakeClient(), FakeTranslator(), run=run)
    r = m.handle("find files bigger than a gig", "en")
    assert r.pending_command == "find ~ -size +1G" and not r.needs_key
    assert [c[0][0] for c in calls] == [cfg["ask_cmd"]]          # only ask-cmd, no bash
    assert calls[0][1]["stdin"] == subprocess.DEVNULL              # can't answer its own prompt
    rc, out = m.execute(r.pending_command)
    assert rc == 0 and calls[-1][0][:2] == ["bash", "-c"]


def test_coding_risky_and_blocked(cfg):
    run, _ = fake_ask_cmd(cfg, "rm -rf ~/old")
    r = CodingMode(cfg, FakeClient(), FakeTranslator(), run=run).handle("delete old", "en")
    assert r.needs_key and r.pending_command == "rm -rf ~/old"
    # A blocked ask-cmd suggestion falls back to Ollama; when that is blocked too, nothing is offered.
    run, calls = fake_ask_cmd(cfg, "sudo systemctl stop dell-fan-keeper.timer")
    m = CodingMode(cfg, FakeClient(answer="sudo systemctl stop dell-fan-keeper.timer"), FakeTranslator(), run=run)
    r = m.handle("stop the fan", "en")
    assert r.pending_command == "" and "won't run" in r.speak
    assert m.execute("sudo reboot") == (1, "blocked")


def test_coding_falls_back_to_ollama_without_ask_cmd(cfg):
    cl = FakeClient(answer="df -h")
    r = CodingMode(cfg, cl, FakeTranslator(), run=lambda *a, **k: FakeProc()).handle("espacio en disco", "es")
    assert r.pending_command == "df -h" and r.speak_lang == "es" and "ejecútalo" in r.speak


# ---------------------------------------------------------------- emergency
def test_emergency_card_english_no_llm():
    z = FakeZims([])
    r = EmergencyMode(z, FakeTranslator()).handle("he is bleeding a lot", "en")
    assert r.display.startswith("HEAVY BLEEDING") and "Press firmly" in r.speak and r.speak_lang == "en"
    assert z.calls == []


def test_emergency_card_spanish():
    r = EmergencyMode(None, FakeTranslator()).handle("no respira", "es")
    assert "RCP" in r.speak and "911" in r.speak and r.speak_lang == "es"


def test_emergency_phrase_request_speaks_other_language():
    r = EmergencyMode(None, FakeTranslator()).handle("ask where does it hurt", "en")
    assert r.speak == "¿Dónde le duele?" and r.speak_lang == "es" and r.extra == "Where does it hurt?"


def test_emergency_free_phrase_translated():
    tr = FakeTranslator()
    r = EmergencyMode(None, tr).handle("tell them the truck is coming", "en")
    assert r.speak_lang == "es" and r.speak.startswith("ES(")


def test_emergency_wikimed_passage():
    # a topic with no built-in card, so the medical ZIM path is the one under test
    p = Passage("wikimed: Lyme disease", "Lyme disease is spread by ticks. Remove the tick with fine tweezers.", kind="zim")
    z = FakeZims([p])
    r = EmergencyMode(z, FakeTranslator()).handle("lyme disease rash", "en")
    assert "call 911" in r.display and "Lyme disease" in r.display
    assert z.calls[0][1] is True    # medical ZIMs first


def test_emergency_nothing_found():
    r = EmergencyMode(FakeZims([]), FakeTranslator()).handle("xyzzy", "es")
    assert "911" in r.speak and r.speak_lang == "es"


# ---------------------------------------------------------------- voice words
def test_voice_words():
    assert voice_mode_switch("Modo emergencia") == "emergency"
    assert voice_mode_switch("field tech mode") == "fieldtech"
    assert voice_mode_switch("find files") is None
    assert is_confirm("Run it") and is_confirm("¡Ejecútalo!") and is_confirm("run it now")
    assert not is_confirm("write a script that backs up my notes and run it")
    assert is_cancel("cancela") and not is_cancel("cancel my subscription please")


def test_ungrounded_numbers_flags_invented_figures():
    from ironclad_voice.modes import ungrounded_numbers
    src = "R-404A saturation pressure at 35 C is about 1.6 MPa in the table, and 1,600 kPa."
    # invented 140 kPa is flagged; the 35 in the question and the sourced numbers are not
    assert ungrounded_numbers("It is 140 kPa at 35 degrees.", src, "R-404A pressure at 35 degrees") == ["140"]
    assert ungrounded_numbers("About 1.6 MPa [1].", src, "pressure") == []
    assert ungrounded_numbers("Roughly 1600 kPa [2].", src, "pressure") == []


def test_field_tech_replaces_unsupported_numbers_and_keeps_sources():
    from ironclad_voice.library import Passage
    from ironclad_voice.modes import FieldTechMode

    class Index:
        def search(self, q, k=4):
            return [Passage(source="R404A.md", text="R-404A pressure: about 1.6 MPa at 35 C.", score=1.0)]

    class Client:
        def __init__(self, reply):
            self.reply = reply

        def generate(self, *a, **k):
            return self.reply

    cfg = {"llm_model": "x", "num_ctx": 2048}
    bad = FieldTechMode(Index(), None, Client("It is 140 kPa [1]."), None, cfg).handle("R-404A pressure at 35 degrees", "en")
    assert "140" not in bad.display and "do not state" in bad.display and "R404A.md" in bad.display
    good = FieldTechMode(Index(), None, Client("About 1.6 MPa [1]."), None, cfg).handle("R-404A pressure at 35 degrees", "en")
    assert "1.6 MPa" in good.display and "do not state" not in good.display


def test_spanish_question_also_searches_spanish_books():
    from ironclad_voice.library import Passage
    from ironclad_voice.modes import FieldTechMode

    seen_queries = []

    class Zims:
        def search(self, q, k=3, **kw):
            seen_queries.append(q)
            if "dolor" in q.lower() or "fiebre" in q.lower():   # the Spanish question
                return [Passage(source="Wikipedia Médica: Fiebre", text="La fiebre es una temperatura alta del cuerpo.", score=1.0)]
            return [Passage(source="Wikipedia: Fever", text="Fever is a temporary rise in body temperature.", score=1.0)]

    class Index:
        def search(self, q, k=4):
            return []

    class Client:
        def __init__(self):
            self.prompts = []

        def generate(self, model, prompt, **k):
            self.prompts.append(prompt)
            return "Fever is a high body temperature [1]."

    class Tr:
        def translate(self, text, src, dst):
            return "I have a fever and a headache" if (src, dst) == ("es", "en") else text

    client = Client()
    cfg = {"llm_model": "x", "num_ctx": 2048}
    r = FieldTechMode(Index(), Zims(), client, Tr(), cfg).handle("tengo fiebre y dolor de cabeza", "es")
    assert any("fiebre" in q.lower() for q in seen_queries), seen_queries
    assert "Wikipedia Médica: Fiebre" in client.prompts[0]          # Spanish source reached the model
    assert client.prompts[0].index("Wikipedia Médica") < client.prompts[0].index("Wikipedia: Fever")


# ---- relevance check, streaming, sensor intent
from ironclad_voice.modes import is_relevant  # noqa: E402
from ironclad_voice.sensors import match_sensor_query  # noqa: E402


def test_relevance_rejects_unrelated_and_wrong_brand():
    dell = Passage("Dell-ControlVault2-fingerprint-linux.md", "Stop the service, then re-enroll the reader.")
    first_aid = Passage("Medical Library: First Aid", "To stop severe bleeding, press hard on the wound.")
    assert not is_relevant(dell, "how do I stop severe bleeding from a leg wound")
    assert is_relevant(first_aid, "how do I stop severe bleeding from a leg wound")
    generic = Passage("Wikipedia: Calibration", "Calibration compares a pressure transmitter with a standard.")
    assert not is_relevant(generic, "calibration steps for Yokogawa differential pressure transmitter")
    assert is_relevant(Passage("Refrigerant", "R-410A runs at higher pressure."), "pressure chart for R410A")
    q = "Help me troubleshoot an issue with a blown head gasket"
    assert not is_relevant(Passage("Wikipedia: Troubleshoot", "Troubleshooting an issue: attach the report."), q)
    assert not is_relevant(Passage("Wikipedia: Sump pump", "The pump head lifts water."), q)
    assert is_relevant(Passage("Auto Repair: Head gasket", "A blown head gasket leaks coolant."), q)


class StreamClient(FakeClient):
    def __init__(self, pieces, reason="stop"):
        super().__init__()
        self.pieces, self.reason, self.closed = pieces, reason, False

    def generate_stream(self, model, prompt, **kw):
        self.prompts.append((model, prompt, kw))
        try:
            yield from self.pieces
            yield ("", self.reason)
        finally:
            self.closed = True


def _ft(client, text="Short cycling: low refrigerant charge. Check superheat at 10 degrees. Check the charge."):
    return FieldTechMode(FakeIndex([Passage("refrigeration.pdf", text)]), FakeZims([]), client, FakeTranslator(), {})


def test_fieldtech_streams_each_sentence_then_says_only_the_source():
    events = []
    cl = StreamClient(["Check the ", "charge [1]. Check super", "heat at 10 degrees. Done"])
    r = _ft(cl).handle("why is it short cycling", "en", events=lambda *a: events.append(a) or True)
    parts = [e for e in events if e[0] == "part"]
    assert [p[2] for p in parts] == ["Check the charge.", "Check superheat at 10 degrees.", "Done"]
    assert [e[1] for e in events if e[0] == "status"] == ["Searching the books...", "Writing the answer..."]
    assert r.speak == "Source: refrigeration.pdf" and r.display.startswith("Check the charge [1]. Check superheat")


def test_fieldtech_stream_drops_unfinished_tail_and_invented_numbers():
    said = []
    ev = lambda kind, *a: said.append(a[1]) if kind == "part" else True  # noqa: E731
    _ft(StreamClient(["Check the charge. Then check the val"], reason="length")).handle("short cycling", "en", events=ev)
    assert said == ["Check the charge."]
    said.clear()
    r = _ft(StreamClient(["Check the charge. Set it to 87 psi. More."])).handle("short cycling", "en", events=ev)
    assert said == ["Check the charge."] and "87" not in r.display
    said.clear()
    r = _ft(StreamClient(["Set it to 87 psi. Fine."])).handle("short cycling", "en", events=ev)
    assert said == [] and "do not state" in r.display


def test_fieldtech_stream_stops_when_cancelled():
    cl = StreamClient(["One charge. ", "Two charge. ", "Three charge."])
    seen = []
    _ft(cl).handle("short cycling charge", "en", events=lambda k, *a: (seen.append(a[1]) is None and False) if k == "part" else True)
    assert seen == ["One charge."] and cl.closed


def test_sensor_shortcut_only_for_live_readings():
    assert match_sensor_query("how to control Dell Latitude 7414 fan speed") is None
    assert match_sensor_query("cómo reparar el ventilador") is None
    assert match_sensor_query("power supply keeps tripping") is None
    assert match_sensor_query("what's the fan speed") is not None


def test_request_words_are_not_searched():
    from ironclad_voice.modes import search_query
    assert search_query("Help me troubleshoot an issue with a blown head gasket") == "me an with a blown head gasket"
    assert search_query("how to fix a leaking faucet") == "how to fix a leaking faucet"
    assert search_query("help") == "help"


def test_own_notes_only_for_own_gear_or_unrouted_questions():
    flipper = Passage("Flipper-Zero-SD-Card-Guide.md", "Start the car remote capture from the SD card.")
    zim = Passage("Motor Vehicle Mechanics: Car won't start", "If the car cranks but won't start, check fuel and spark.",
                  kind="zim")

    class Zims(FakeZims):
        catalog = {"routes": {"vehicle": {"books": ["mech"], "keywords": ["car"]}},
                   "books": [{"name": "mech"}], "fallback": []}
    m = FieldTechMode(FakeIndex([flipper]), Zims([zim]), FakeClient(), FakeTranslator(), {})
    assert [p.source for p in m.retrieve("car cranks but won't start")] == [zim.source]
    assert flipper.source in [p.source for p in m.retrieve("flipper car remote start")]


def test_translate_uncertain_output_asks_to_repeat():
    class Bogus(FakeTranslator):
        def translate(self, text, src, dst):
            return "The Commission's proposal for a Council Regulation on the common organization of the market."
    r = TranslateMode(Bogus()).handle("Mecesito ayuda", "es")
    assert r.display.startswith("? ") and r.speak == "Repita, por favor." and r.speak_lang == "es"
