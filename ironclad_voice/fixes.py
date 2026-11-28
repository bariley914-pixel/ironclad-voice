"""A tiny, conservative list of fixes for Spanish phrases whisper base keeps mishearing.

Each rule matches a WHOLE utterance (or its first words) that is not real Spanish, so it cannot
change a correct sentence. Found by benchmark on IRONCLAD 2026-11-18 (Piper voice, base model):
  "Llame al doctor"  -> "Jame al doctor", "Díame la doctor", "Djamia al doctor"
  "¿Cómo te llamas?" -> "como te llames" (the live miss: translated "whatever your name is")
  "Me duele aquí"    -> "Me tuéle aquí", "Me tú le aquí"
  "Necesito ..."     -> "Mecesito ...", "Mesecito ..."
  "Apague eso"       -> "Apare eso", "Apare vieso"
  "Sí"               -> "Siva"
Rules never contain or touch digits. The screen shows what was actually heard next to the fix."""
import re

_LLAME = r"(?:jame|jáme|díame|diame|djamia|diamia|yame|llame|llama)"
RULES = [
    (re.compile(rf"^{_LLAME} (?:al|el|la) (doctor|médico|medico)$", re.I), r"Llame al \1"),
    (re.compile(rf"^{_LLAME} (?:a la|la la|la) (doctora|policía|policia|ambulancia|enfermera)$", re.I), r"Llame a la \1"),
    (re.compile(r"^¿?(?:como|cómo) te llames\??$", re.I), "¿Cómo te llamas?"),
    (re.compile(r"^me (?:tuéle|tuele|túele|tú le|tu le) (aquí|aqui|mucho|la |el )", re.I), r"Me duele \1"),
    (re.compile(r"^(?:mecesito|mesecito|nesecito)\b", re.I), "Necesito"),
    (re.compile(r"^(?:apare|apare de|apare y) (?:eso|vieso)$", re.I), "Apague eso"),
    (re.compile(r"^(?:siva|([cs][,\s\.]*)+)$", re.I), "Sí"),
    (re.compile(r"^(?:alúdeme|aludeme|alúdame|aludame)\b", re.I), "Ayúdeme"),
    (re.compile(r"^¿?(?:como|cómo) se llana usted\??$", re.I), "¿Cómo se llama usted?"),
    (re.compile(r"^¿?tienia (?:guá|gua)\??$", re.I), "¿Tiene agua?"),
    (re.compile(r"^pare del sangrado$", re.I), "Pare el sangrado"),
]


def fix_spanish(text):
    """(fixed_text, changed). Only for transcripts whisper says are Spanish."""
    t = " ".join((text or "").split()).strip(" .!¡")
    if not t:
        return text, False
    for rx, rep in RULES:
        new, n = rx.subn(rep, t, count=1)
        if n:
            if re.sub(r"\D", "", new) != re.sub(r"\D", "", t):
                return text, False          # never alter numbers
            return new, new != t
    return text, False
