"""The four modes. Each handler takes (text, lang) and returns a Response.
Handlers never execute shell commands; Coding only proposes one."""
import os
import re
import subprocess
from dataclasses import dataclass, field

from .config import expand
from .lang import MODE_NAMES, msg, norm, other
from .library import best_excerpt, terms
from .phrases import GENERAL_CARD, is_phrase_request, match_card, match_phrase
from .translate import check_translation


@dataclass
class Response:
    display: str            # big text on screen
    speak: str = ""         # what Piper says
    speak_lang: str = "en"
    sources: list = field(default_factory=list)
    pending_command: str = ""   # Coding: proposed command, waits for confirmation
    needs_key: bool = False     # risky command: Enter key only, voice confirm refused
    extra: str = ""          # secondary text (e.g. original sentence)
    uncertain: bool = False  # Translate: the translation looked made up; the speaker was asked to repeat


MAX_INPUT_CHARS = 1000   # longer typed or spoken text is cut before any mode sees it


def _tr(translator, text, src, dst):
    """Translate if possible; on any failure return the original text."""
    if src == dst or translator is None:
        return text
    try:
        return translator.translate(text, src, dst)
    except Exception:
        return text


# ------------------------------------------------------------------ Translate
class TranslateMode:
    name = "translate"

    def __init__(self, translator):
        self.translator = translator

    def handle(self, text, lang):
        dst = other(lang)
        try:
            out = self.translator.translate(text, lang, dst)
        except Exception as exc:
            # Say why, so the fix is obvious (missing ctranslate2, no pack on disk, etc.)
            m = msg("no_translate", lang) + f" ({str(exc)[:120] or type(exc).__name__})"
            return Response(display=m, speak=msg("no_translate", lang), speak_lang=lang)
        ok, _why = check_translation(text, out)
        if not ok:
            # Don't read out a made-up sentence; ask the speaker (in their language) to say it again.
            return Response(display="? " + out, speak=msg("repeat", lang), speak_lang=lang,
                            extra=text + "  — " + msg("uncertain", lang), uncertain=True)
        return Response(display=out, speak=out, speak_lang=dst, extra=text)


# ------------------------------------------------------------------ Field Tech
SYSTEM_FIELD = ("You are a field technician's offline assistant. Answer ONLY from the numbered sources. "
                "Be practical and brief: at most 3 short sentences, plain words, no markdown. "
                "Cite sources like [1]. If the sources do not state the answer, say in one sentence that "
                "they do not, and do not guess. Never give a number, setting, or fault meaning that is not "
                "written in the sources. Q&A sources describe someone else's case: give the general causes and "
                "checks they mention, not their make, model or story.")


# Room for 3 full sentences plus citations. Typical answers use 20-45 tokens; the cap only stops a
# runaway answer. A cap that is too tight cuts answers mid-sentence (e.g. a dose without its units).
FIELD_MAX_TOKENS = 150

# End of a sentence: . ! or ? (not a decimal point), optional closing quote/bracket and citations like [1].
_SENT_END = re.compile(r"[.!?][\"')\]]*(?:\s*\[\d+\])*(?=\s|$)")


def whole_sentences(text):
    """Drop a trailing unfinished sentence, so a cut-off answer never reads or speaks as if it were complete.
    With no finished sentence at all, keep the text and mark it as cut with an ellipsis."""
    text = (text or "").strip()
    ends = list(_SENT_END.finditer(text))
    if not text or (ends and ends[-1].end() == len(text)):
        return text
    if not ends:
        return text.rstrip(",;:- ") + "…"
    return text[:ends[-1].end()].strip()


_NUM = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text):
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text or "")   # 1,600 -> 1600
    return set(_NUM.findall(t))


def ungrounded_numbers(answer, sources_text, question=""):
    """Numbers the answer states that appear in neither the sources nor the question.
    A number the model cannot point to is treated as a guess (e.g. an invented pressure)."""
    answer = re.sub(r"\[\d+\]", "", answer or "")   # citation markers are not claims
    return sorted(_numbers(answer) - _numbers(sources_text) - _numbers(question))


# --- relevance check: a passage must be about the question before the model sees it
_GENERIC = {"from", "does", "why", "when", "which", "where", "there", "this", "that", "use", "used", "using",
            "way", "best", "should", "need", "get", "after", "before", "into", "your", "will", "be", "was",
            "steps", "step", "tell", "explain", "give", "show", "list", "some", "any", "have", "has", "if",
            "por", "que", "qué", "como", "cómo", "una", "uno", "los", "las", "del", "para", "con", "es", "el", "la",
            "tengo", "tiene", "hace", "hacer", "puedo", "debo", "cuando", "donde", "esta", "este", "estoy",
            "muy", "mucho", "algo", "de", "en", "se", "lo", "le", "mi", "su", "al", "no", "si",
            # request words: they say what kind of help is wanted, not what it is about
            "help", "troubleshoot", "troubleshooting", "issue", "issues", "problem", "problems", "please",
            "want", "know", "figure", "out", "work", "working", "fix", "repair", "diagnose", "check", "find",
            "ayuda", "ayudame", "ayúdame", "problema", "falla", "arreglar", "revisar"}


# Words that say what kind of help is wanted. They are removed from the search query, because the book
# search ranks them like topic words ("troubleshoot an issue" finds the Troubleshooting article).
# fix/repair/check/find stay: the book router uses them to prefer how-to books.
_REQUEST = {"help", "troubleshoot", "troubleshooting", "issue", "issues", "problem", "problems", "please",
            "want", "know", "figure", "diagnose", "ayuda", "ayudame", "ayúdame", "problema", "problemas"}


def search_query(question):
    """The question without request words; unchanged if nothing would be left."""
    kept = [w for w in (question or "").split() if w.lower().strip("¿?¡!.,;:") not in _REQUEST]
    return " ".join(kept) if kept else question


def _names(question):
    """Brand and model names: capitalized words after the first, and letter+digit codes (R410A, MK3)."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]*", question or "")
    out = []
    for i, w in enumerate(words):
        if (i > 0 and w[0].isupper() and len(w) > 2) or (re.search(r"\d", w) and re.search(r"[A-Za-z]", w)):
            out.append(w.replace("-", "").lower())
    return list(dict.fromkeys(out))


def _content_words(question, names):
    return [w for w in terms(question) if w not in _GENERIC and w not in names and not w.isdigit()]


def _has_word(text, w):
    pat = r"\b" + re.escape(w[:5]) if len(w) >= 5 else r"\b" + re.escape(w) + r"(?:s|es)?\b"
    return re.search(pat, text) is not None


def is_relevant(passage, question):
    """True when the passage names at least half of the question's brands/models, contains at least half
    of its topic words (or a third, when one of them is the longest, most specific word). Stops answers built from unrelated
    text: a Dell doc for a bleeding question, a sump pump article for a head gasket question."""
    text = (passage.source + " " + passage.text).lower()
    flat = text.replace("-", "")
    names = _names(question)
    if names and sum(1 for n in names if n in flat) * 2 < len(names):
        return False
    words = _content_words(question, names)
    if words:
        hit = [w for w in words if _has_word(text, w)]
        if len(hit) * 3 < len(words):
            return False
        longest = max(len(w) for w in words)   # the most specific word, roughly: "gasket", not "head"
        if len(hit) * 2 < len(words) and not any(len(w) == longest for w in hit):
            return False   # a weak match must at least contain the most specific word
    return True


# Sentence boundary while text is still arriving: needs the next sentence to have started,
# so "2." + "5 mg" or "still." + " [1]" is never split early.
_STREAM_END = re.compile(r"[.!?][\"')\]]*(?:\s*\[\d+\])*(?=\s+[^\s\[])")


# Your own notes in ~/OfflineLibrary (docs/, manuals/) are about this laptop and its gear. Search them when the
# question mentions that gear or matches no library topic, so a car question never cites the Flipper guide.
# Same rule as offline-ask (LOCAL_TERMS there).
LOCAL_TERMS = re.compile(
    r"\b(ironclad|cyberdeck|7414|latitude|flipper|fan|fans|fingerprint|controlvault|sdr dashboard|cb dashboard|"
    r"matrix|offline-ask|ask-cmd|ollama|kiwix|my laptop|this laptop|sd card|dell)\b", re.I)


def _library_topics(question, zims):
    cat = getattr(zims, "catalog", None)
    if not cat:
        return []
    try:
        from .kiwix import route
        return route(question, cat)[0]
    except Exception:
        return []


class FieldTechMode:
    name = "fieldtech"
    streams = True   # handle() accepts events= for live status and sentence-by-sentence speech

    def __init__(self, index, zims, client, translator, cfg):
        self.index, self.zims, self.client, self.translator = index, zims, client, translator
        self.model = cfg.get("fieldtech_model", cfg.get("llm_model", "qwen2.5:1.5b"))
        self.num_ctx = int(cfg.get("num_ctx", 1024))

    def retrieve(self, query_en, k=3, original=None):
        """Local index first, then the ZIM books. For a question asked in another language, the
        original text is searched in the Spanish reference books; their passages come before the English ones."""
        passages = []
        asked = [query_en] + ([original] if original else [])   # relevance is judged on the full question
        query_en, original = search_query(query_en), (search_query(original) if original else original)
        own_notes = (LOCAL_TERMS.search(" ".join(asked)) is not None
                     or not _library_topics(query_en, self.zims))
        if self.index is not None and own_notes:
            try:
                passages += self.index.search(query_en, k=k)
            except Exception:
                pass
        zim_orig, zim_en = [], []
        if self.zims is not None:
            if original and original.strip() and original.strip().lower() != query_en.strip().lower():
                try:
                    cat = getattr(self.zims, "catalog", None) or {}
                    es_books = [b["name"] for b in cat.get("books", []) if "_es_" in b.get("name", "") and not b.get("exclude")]
                    if es_books:
                        zim_orig = self.zims.search(original, k=2, books=es_books) or []
                    else:
                        zim_orig = self.zims.search(original, k=2) or []
                except TypeError:
                    zim_orig = self.zims.search(original, k=2) or []
                except Exception:
                    zim_orig = []
            try:
                zim_en = self.zims.search(query_en, k=k) or []
            except Exception:
                zim_en = []
        seen, merged = set(), []
        for p in passages + zim_orig + zim_en:
            key = p.text[:200]
            if key not in seen:
                seen.add(key)
                merged.append(p)
        merged = [p for p in merged if any(is_relevant(p, a) for a in asked)]
        return merged[:k + 1]

    def handle(self, text, lang, events=None):
        """events, if given, is called as events("status", text) and events("part", display_so_far,
        spoken_sentence, lang) -> bool. With it, each finished sentence is shown and spoken while the
        model is still writing; returning False (cancelled) stops the answer."""
        say = events or (lambda *a: True)
        q = _tr(self.translator, text, lang, "en")
        say("status", msg("searching", lang))
        passages = self.retrieve(q, original=text if lang != "en" else None)
        if not passages:
            m = msg("not_found", lang)
            return Response(display=m, speak=m, speak_lang=lang)
        ctx, used, budget = [], [], 1350  # ~340 tokens: fits 2-3 distinct 650-char passages for fast CPU prefill
        seen_src, first_pass, rest = set(), [], []
        for p in passages:
            (first_pass if p.source not in seen_src else rest).append(p)
            seen_src.add(p.source)
        for p in first_pass + rest:
            ex = p.text.strip() if (p.kind == "zim" and len(p.text) <= 700) else best_excerpt(p.text, q, max_chars=600)
            if not ex or budget - len(ex) < 0:
                continue
            budget -= len(ex)
            used.append(p)
            ctx.append(f"[{len(used)}] {p.source}\n{ex}")
        if not used:
            used, ctx = passages[:1], [f"[1] {passages[0].source}\n{passages[0].text[:650]}"]
        prompt = "Sources:\n" + "\n\n".join(ctx) + f"\n\nQuestion: {q}\nAnswer:"
        src_text = " ".join(p.text for p in used)
        cites = "\n".join(f"[{i + 1}] {p.source}" for i, p in enumerate(used))
        src_line = msg("source", lang, used[0].source)
        say("status", msg("answering", lang))

        if events is not None and hasattr(self.client, "generate_stream"):
            shown, unsupported = self._stream(prompt, q, src_text, lang, cites, events)
            if shown:   # sentences were already shown and spoken; only the source line is left to say
                return Response(display=" ".join(shown) + "\n\n" + cites, speak=src_line, speak_lang=lang,
                                sources=[p.source for p in used])
            answer, fallback = ("", False) if unsupported else ("", True)
        else:
            answer, fallback = "", False
            try:
                answer = self.client.generate(self.model, prompt, system=SYSTEM_FIELD, num_ctx=self.num_ctx,
                                              num_predict=FIELD_MAX_TOKENS)
            except Exception:
                answer = ""
            fallback = not answer
            unsupported = False
        if fallback:
            answer = best_excerpt(used[0].text, q, max_chars=400)
        else:
            answer = whole_sentences(re.sub(r"[*#`]+", "", answer).strip())
            if unsupported or ungrounded_numbers(answer, src_text, q):
                # The model stated numbers the sources do not contain: do not show them as facts.
                answer = msg("not_stated", "en")
        spoken_answer = _tr(self.translator, answer, "en", lang)
        lead = (msg("llm_down", lang) + " ") if fallback else ""
        return Response(display=lead + spoken_answer + "\n\n" + cites,
                        speak=lead + re.sub(r"\s*\[\d+\]", "", spoken_answer) + " " + src_line,
                        speak_lang=lang, sources=[p.source for p in used])

    def _stream(self, prompt, q, src_text, lang, cites, events):
        """Show and speak each finished sentence as it arrives. Returns (shown sentences, unsupported):
        unsupported is True when the first sentence already stated a number the sources do not contain.
        A sentence with an unsupported number, or an unfinished one at the token cap, is never shown."""
        shown, buf, reason, unsupported = [], "", "stop", False

        def emit(sent):
            nonlocal unsupported
            sent = re.sub(r"[*#`]+", "", sent).strip()
            if not sent:
                return True
            if ungrounded_numbers(sent, src_text, q):
                unsupported = not shown
                return False
            out = _tr(self.translator, sent, "en", lang)
            shown.append(out)
            return events("part", " ".join(shown) + "\n\n" + cites, re.sub(r"\s*\[\d+\]", "", out).strip(), lang) is not False

        gen = None
        try:
            gen = self.client.generate_stream(self.model, prompt, system=SYSTEM_FIELD, num_ctx=self.num_ctx,
                                              num_predict=FIELD_MAX_TOKENS)
            for piece in gen:
                if isinstance(piece, tuple):
                    reason = piece[1]
                    break
                buf += piece
                m = _STREAM_END.search(buf)
                while m:
                    sent, buf = buf[:m.end()], buf[m.end():]
                    if not emit(sent):
                        return shown, unsupported
                    m = _STREAM_END.search(buf)
        except Exception:
            return shown, unsupported   # model died: keep what was already said, else caller falls back
        finally:
            if gen is not None:
                gen.close()
        tail = buf.strip()
        if tail and reason != "length":
            emit(tail)
        elif tail and not shown:
            emit(whole_sentences(tail))   # cap hit before the first full stop: show it marked as cut
        return shown, unsupported


# ------------------------------------------------------------------ Coding
PROTECTED = re.compile(r"dell-cool-profile|dell-fan|fan-keeper|fan-override|rapl|fancontrol|i8kmon|"
                       r"/sys/class/powercap|/proc/acpi/ibm/fan|dell-smm|i8k", re.I)
RISKY = re.compile(r"(^|[;&|]\s*|\s)(rm\s+-\w*[rf]|mkfs|dd\s|shred|wipefs|fdisk|parted|chmod\s+-R|chown\s+-R|"
                   r"kill(all)?\s|pkill|systemctl\s+(stop|disable|mask|restart)|shutdown|reboot|poweroff|"
                   r"mv\s+/|:\(\)\s*\{|>\s*/dev/sd|>\s*/etc/|crontab\s+-r|apt(-get)?\s+(remove|purge|autoremove))", re.I)
NETWORK = re.compile(r"\b(curl|wget|ssh|scp|rsync|nc|ncat|netcat|ftp|sftp|telnet|nmap|ping|git\s+(push|clone|pull|fetch))\b", re.I)


def classify_command(cmd):
    """'blocked' | 'risky' | 'ok'."""
    if not cmd.strip():
        return "blocked"
    if PROTECTED.search(cmd) or re.search(r"(^|[;&|]\s*)(sudo|su|doas)\b|\bsu\s+-|\bpkexec\b", cmd):
        return "blocked"    # fan/power services are off-limits; sudo needs a real terminal
    if NETWORK.search(cmd):
        return "blocked"    # the assistant never transmits
    if RISKY.search(cmd):
        return "risky"
    return "ok"


ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


UNPRIVILEGED_BINS = {
    "ss", "netstat", "lsof", "df", "du", "free", "ps", "ls", "find", "ip",
    "sensors", "journalctl", "lsblk", "uname", "uptime", "cat", "grep",
    "head", "tail", "wc", "stat", "id", "whoami", "hostname", "date",
    "dmesg", "lspci", "lsusb", "timedatectl", "findmnt", "who", "which",
    "awk", "sed", "sort", "uniq", "cut", "tr", "echo", "pwd", "tree", "file",
}


def _strip_unneeded_sudo(cmd):
    m = re.match(r"^sudo\s+(?:-[nS]\s+)*([a-zA-Z0-9_.-]+)(\s.*|$)", cmd)
    if m:
        prog = m.group(1)
        rest = m.group(2)
        if prog in UNPRIVILEGED_BINS:
            return (prog + rest).strip()
        if prog == "systemctl" and re.search(r"^\s*(status|is-active|is-enabled|cat|list-units|list-unit-files)\b", rest):
            return (prog + rest).strip()
    return cmd


def parse_command_output(out):
    """Pull the shell command out of ask-cmd / LLM output."""
    out = ANSI.sub("", out or "")
    m = re.search(r"```(?:bash|sh|shell|zsh)?\s*\n?(.*?)```", out, re.S)
    if m:
        lines = [l for l in m.group(1).strip().splitlines() if l.strip() and not l.strip().startswith("#")]
        return _strip_unneeded_sudo("\n".join(lines).strip())
    for line in out.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        if re.match(r"^(run|execute|ejecutar|proceed|confirm)\b.*\?|\[y/n\]|\(y/n\)", low) or low.endswith("[y/n]") or low.endswith("[y/n]:"):
            continue
        s = re.sub(r"^(command|cmd|suggested command|comando)\s*:\s*", "", s, flags=re.I)
        s = re.sub(r"^\$\s+", "", s).strip("`").strip()
        if s:
            return _strip_unneeded_sudo(s)
    return ""


SYSTEM_CODE = ("Convert the request into ONE bash command for Linux Mint. Output ONLY the command on one line, "
               "no explanation, no markdown. Never use sudo, su, doas, or pkexec; always use unprivileged commands "
               "(e.g. ss -tuln, df -h, free -h, ip -br addr, ps aux --sort=-%mem | head -n 6).")


FAST_RECIPES = [
    (re.compile(r"^\s*(list|show|view|display|check)\s+(all\s+)?(open|listening)\s+(network\s+)?ports\b", re.I), "ss -tuln"),
    (re.compile(r"^\s*(show|check|view|display)\s+(free\s+)?disk\s+(space|usage)(\s+in\s+human\s+readable\s+format)?\b", re.I), "df -h"),
    (re.compile(r"^\s*(show|view|display|check|top)\s+(5|five|10|ten)?\s*(top\s+)?memory\s+(consuming\s+)?processes\b", re.I), "ps aux --sort=-%mem | head -n 6"),
    (re.compile(r"^\s*(display|show|view|check|list)\s+(all\s+)?(active\s+)?(network\s+)?interfaces(\s+and\s+ip)?\b", re.I), "ip -br addr"),
    (re.compile(r"^\s*(show|check|view|display)\s+free\s+(memory|ram)(\s+in\s+human\s+readable\s+format)?\b", re.I), "free -h"),
    (re.compile(r"^\s*(show|check|view|display)\s+(system\s+)?uptime\b", re.I), "uptime -p"),
]


class CodingMode:
    name = "coding"

    def __init__(self, cfg, client, translator, run=subprocess.run):
        self.ask_cmd = expand(cfg.get("ask_cmd", "~/.local/bin/ask-cmd"))
        self.backend = cfg.get("coding_backend", "ollama")
        self.client, self.translator, self.run = client, translator, run
        self.model = cfg.get("llm_model", "qwen2.5:1.5b")
        self.num_ctx = int(cfg.get("num_ctx", 1024))
        self.timeout = int(cfg.get("command_timeout", 120))

    def propose(self, request_en):
        req = (request_en or "").strip()
        for rx, recipe in FAST_RECIPES:
            if rx.search(req):
                return recipe
        if self.backend == "ask-cmd" and os.access(self.ask_cmd, os.X_OK):
            try:
                p = self.run([self.ask_cmd, request_en], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180,
                             env=dict(os.environ, NO_COLOR="1", ASK_CMD_NO_RUN="1", TERM="dumb"))
                cmd = parse_command_output((p.stdout or b"").decode("utf-8", "replace"))
                if cmd and classify_command(cmd) != "blocked":
                    return cmd
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            if hasattr(self.client, "generate_stream"):
                pieces = []
                for p in self.client.generate_stream(self.model, request_en, system=SYSTEM_CODE,
                                                     num_ctx=self.num_ctx, num_predict=60):
                    if isinstance(p, tuple):
                        break
                    pieces.append(p)
                raw = "".join(pieces)
            else:
                raw = self.client.generate(self.model, request_en, system=SYSTEM_CODE,
                                           num_ctx=self.num_ctx, num_predict=60)
            return parse_command_output(raw)
        except Exception:
            return ""

    def handle(self, text, lang):
        req = _tr(self.translator, text, lang, "en")
        cmd = self.propose(req)
        if not cmd:
            m = msg("cmd_none", lang)
            return Response(display=m, speak=m, speak_lang=lang)
        kind = classify_command(cmd)
        if kind == "blocked":
            m = msg("cmd_blocked", lang)
            return Response(display=cmd + "\n\n" + m, speak=m, speak_lang=lang)
        m = msg("cmd_needs_key" if kind == "risky" else "cmd_ready", lang)
        return Response(display=cmd, speak=m, speak_lang=lang, pending_command=cmd,
                        needs_key=(kind == "risky"), extra=m)

    def execute(self, cmd):
        """Only ever called by the controller after an explicit confirmation."""
        if classify_command(cmd) == "blocked":
            return 1, "blocked"
        try:
            p = self.run(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=self.timeout, cwd=os.path.expanduser("~"))
            return p.returncode, (p.stdout or b"").decode("utf-8", "replace")[-4000:]
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        except OSError as exc:
            return 1, str(exc)


# ------------------------------------------------------------------ Emergency
class EmergencyMode:
    """No LLM: built-in cards first, then WikiMed passages read directly."""
    name = "emergency"

    def __init__(self, zims, translator):
        self.zims, self.translator = zims, translator

    def handle(self, text, lang):
        # 1) "ask where it hurts" / "pregúntele si es alérgico" -> say the set phrase in the OTHER language
        if is_phrase_request(text):
            ph = match_phrase(text)
            dst = other(lang)
            if ph:
                return Response(display=ph[dst], speak=ph[dst], speak_lang=dst, extra=ph[lang])
            body = re.sub(r"^\W*(ask( them| him| her)?|tell( them| him| her)?|say|preg[uú]ntele|d[ií]gale|diga)\b", "", text, flags=re.I).strip()
            out = _tr(self.translator, body or text, lang, dst)
            return Response(display=out, speak=out, speak_lang=dst, extra=text)
        # 2) built-in first-aid card
        card = match_card(text)
        if card:
            steps = card[lang]
            disp = card["title"][lang].upper() + "\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
            return Response(display=disp, speak=" ".join(steps), speak_lang=lang, sources=["built-in first aid"])
        # 3) WikiMed / medical ZIM passage, no LLM
        q = _tr(self.translator, text, lang, "en")
        passages = []
        if self.zims is not None:
            try:
                passages = self.zims.search(q, k=1, medical_only=True, time_budget=4.0) or \
                           self.zims.search(q, k=1, medical_only=False, time_budget=4.0)
            except Exception:
                passages = []
        if passages and _on_topic(passages[0], q):
            p = passages[0]
            ex = _tr(self.translator, best_excerpt(p.text, q, max_chars=350), "en", lang)
            src = msg("source", lang, p.source)
            return Response(display=msg("call_911", lang) + "\n\n" + ex + "\n\n" + src,
                            speak=msg("call_911", lang) + " " + ex, speak_lang=lang, sources=[p.source])
        # 4) nothing matched: general steps, never an unrelated article
        ph = match_phrase(text)
        if ph:  # a patient's words that match a phrase: show both languages
            return Response(display=f"{ph['en']}\n{ph['es']}", speak=ph[other(lang)], speak_lang=other(lang))
        steps = GENERAL_CARD[lang]
        disp = GENERAL_CARD["title"][lang].upper() + "\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
        return Response(display=disp, speak=" ".join(steps), speak_lang=lang, sources=["built-in first aid"])


def _on_topic(passage, query_en):
    """A medical passage is used only if it shares a real content word with the question.
    Stops unrelated articles (e.g. a random title that matches nothing) from being quoted."""
    words = set(re.findall(r"[a-z]{4,}", (query_en or "").lower()))
    hay = (passage.source + " " + passage.text).lower()
    return any(w in hay for w in words)


# ------------------------------------------------------------------ Maps
WHERE_AM_I_RE = re.compile(r"\b(where am i|where are we|my location|my position|current location|our location|"
                           r"donde estoy|donde estamos|mi ubicacion|ubicacion actual|mi posicion|donde nos encontramos)\b")


class MapsMode:
    """Offline US Lower 48 & Mexico gazetteer, coordinates, routes, map packs, and live GPS position."""
    name = "maps"

    def __init__(self, maps_db, zims=None, translator=None, gps_feed=None):
        self.maps_db = maps_db
        self.zims = zims
        self.translator = translator
        self._gps = gps_feed

    def gps(self):
        if self._gps is None:
            from . import gps as gpsmod
            self._gps = gpsmod.get_feed(getattr(self.maps_db, "cfg", None))
        return self._gps

    def handle(self, text, lang):
        if WHERE_AM_I_RE.search(norm(text)):
            disp, spk = self.maps_db.format_position(self.gps().latest(), lang=lang)
            return Response(display=disp, speak=spk, speak_lang=lang, sources=["IroncladGo GPS"])
        disp, spk = self.maps_db.format_response(text, lang=lang)
        return Response(display=disp, speak=spk, speak_lang=lang, sources=["OfflineLibrary/maps"])


# ------------------------------------------------------------------ voice commands
MODE_WORDS = {
    "translate": ["translate mode", "translator mode", "translation mode", "modo traductor", "modo traduccion", "modo traducir"],
    "fieldtech": ["field tech mode", "field mode", "tech mode", "technician mode", "modo tecnico", "modo campo"],
    "coding": ["coding mode", "code mode", "command mode", "modo codigo", "modo comando", "modo programacion"],
    "maps": ["maps mode", "map mode", "navigation mode", "modo mapa", "modo mapas", "modo navegacion"],
    "emergency": ["emergency mode", "modo emergencia", "modo de emergencia"],
}
CONFIRM_WORDS = ["run it", "run that", "execute it", "do it", "ejecutalo", "ejecuta", "correlo", "hazlo"]
CANCEL_WORDS = ["cancel", "never mind", "nevermind", "stop", "cancela", "cancelar", "olvidalo", "detente"]


def voice_mode_switch(text):
    t = norm(text)
    for mode, words in MODE_WORDS.items():
        if any(t == w or t.startswith(w) or t.endswith(w) for w in words):
            return mode
    return None


def is_confirm(text):
    t = norm(text)
    # Short utterances only ("run it", "run it now", "ejecútalo por favor") so a new request
    # that merely contains "run it" never fires the old command.
    return any(t == w or (t.startswith(w + " ") and len(t.split()) <= len(w.split()) + 2) for w in CONFIRM_WORDS)


def is_cancel(text):
    t = norm(text)
    return t in CANCEL_WORDS


def mode_label(mode, lang="en"):
    return MODE_NAMES[mode][lang]
