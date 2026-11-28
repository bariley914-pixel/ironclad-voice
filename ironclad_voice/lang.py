"""Language helpers: keep everything to English ('en') or Spanish ('es')."""
import re
import unicodedata

ES_WORDS = set("""el la los las un una de del que y en es está estoy por para con no se me le lo
mi su sus como dónde donde qué cuál cuando cuándo por qué porque muy pero ayuda ayúdame duele herido
hospital necesito tengo puede usted ella él nosotros hay modo emergencia busca buscar cómo
gracias señor señora sí agua fuego sangre""".split())
EN_WORDS = set("""the a an of and in is are was to for with not my your how where what which when why
because very but help hurt need have can you he she we there mode emergency find search please
thanks yes water fire blood it this that do does i""".split())
ROMANCE_NEAR_ES = {"pt", "gl", "ca", "it", "fr", "ro", "la", "oc"}


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def norm(s):
    """Lowercase, no accents, no punctuation, single spaces."""
    s = strip_accents((s or "").lower())
    s = re.sub(r"[^a-z0-9ñ ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def guess_lang(text):
    t = (text or "").lower()
    if not t.strip():
        return "en"
    score = 0
    if re.search(r"[ñ¿¡áéíóú]", t):
        score += 2
    words = re.findall(r"[a-záéíóúñü]+", t)
    score += sum(1 for w in words if w in ES_WORDS)
    score -= sum(1 for w in words if w in EN_WORDS)
    return "es" if score > 0 else "en"


def normalize_lang(code, text=""):
    code = (code or "").lower().split("-")[0]
    if code in ("en", "es"):
        return code
    if code in ROMANCE_NEAR_ES:
        return "es"
    return guess_lang(text)


def other(lang):
    return "en" if lang == "es" else "es"


def split_sentences(text):
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?...])\s+(?=[¿¡\"'(\[A-ZÁÉÍÓÚÑ0-9])", text)
    return [p.strip() for p in parts if p.strip()]


# User-facing messages, always answered in the language spoken.
MSG = {
    "listening": {"en": "Listening...", "es": "Escuchando..."},
    "repeat": {"en": "Please repeat.", "es": "Repita, por favor."},
    "uncertain": {"en": "Unsure translation - asked to repeat.", "es": "Traducción dudosa - se pidió repetir."},
    "thinking": {"en": "Working...", "es": "Procesando..."},
    "searching": {"en": "Searching the books...", "es": "Buscando en los libros..."},
    "answering": {"en": "Writing the answer...", "es": "Redactando la respuesta..."},
    "no_speech": {"en": "I didn't catch that. Try again.", "es": "No le entendí. Intente de nuevo."},
    "no_stt": {"en": "Speech recognition is not installed yet.", "es": "El reconocimiento de voz no está instalado."},
    "not_found": {"en": "I couldn't find that in the offline library.", "es": "No encontré eso en la biblioteca sin conexión."},
    "llm_down": {"en": "The local AI isn't answering, so here is the best passage.", "es": "La IA local no responde, así que esta es la mejor sección."},
    "cmd_ready": {"en": "Command ready. Say run it or press Enter. Escape cancels.", "es": "Comando listo. Diga ejecútalo o presione Enter. Escape cancela."},
    "cmd_needs_key": {"en": "This command is risky. Press Enter on the keyboard to run it.", "es": "Este comando es riesgoso. Presione Enter en el teclado para ejecutarlo."},
    "cmd_blocked": {"en": "I won't run that from here.", "es": "No voy a ejecutar eso desde aquí."},
    "cmd_none": {"en": "I couldn't build a command for that.", "es": "No pude crear un comando para eso."},
    "cmd_done": {"en": "Done.", "es": "Listo."},
    "cmd_failed": {"en": "The command failed.", "es": "El comando falló."},
    "nothing_pending": {"en": "There is no command waiting.", "es": "No hay ningún comando pendiente."},
    "cancelled": {"en": "Cancelled.", "es": "Cancelado."},
    "mode": {"en": "Mode: {}", "es": "Modo: {}"},
    "call_911": {"en": "If this is serious, call 911 now.", "es": "Si es grave, llame al 911 ahora."},
    "no_translate": {"en": "Translation packs are not installed yet.", "es": "Los paquetes de traducción no están instalados."},
    "source": {"en": "Source: {}", "es": "Fuente: {}"},
    "not_stated": {"en": "The sources do not state this, so I will not guess. See the sources below.",
                   "es": "Las fuentes no lo dicen, así que no voy a adivinar. Vea las fuentes abajo."},
    "type_hint": {"en": "Type a question, or press Ctrl+T to type. Enter sends.",
                  "es": "Escriba una pregunta, o presione Ctrl+T para escribir. Enter envía."},
    "input_trimmed": {"en": "Long input: only the first {} characters were used.",
                     "es": "Texto largo: solo se usaron los primeros {} caracteres."},
}

MODE_NAMES = {
    "translate": {"en": "Translate", "es": "Traductor"},
    "fieldtech": {"en": "Field Tech", "es": "Técnico de campo"},
    "coding": {"en": "Coding", "es": "Código"},
    "maps": {"en": "Maps", "es": "Mapas"},
    "emergency": {"en": "EMERGENCY", "es": "EMERGENCIA"},
}


def msg(key, lang, *args):
    s = MSG[key].get(lang) or MSG[key]["en"]
    return s.format(*args) if args else s
