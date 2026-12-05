"""normalize.py: pre-procesamiento de texto para TTS (es / en / fr / it / pt).

prepare(text, lang="auto") -> lista de Segment(text, lang, pause, speed)

Pasos:
  1. Limpieza global (markdown, emojis, citas [1], código, HTML, caracteres raros)
  2. Unidades: párrafos, títulos y viñetas (uniendo líneas cortadas de PDFs)
  3. Pre-pase por unidad: URLs, correos, abreviaturas
  4. Oraciones (pysbd) + idioma por oración (lingua, con herencia en frases cortas)
  5. Normalización por oración: fechas, horas, números, monedas, símbolos,
     diccionario de pronunciación, siglas, paréntesis, comillas, guiones
  6. Frases largas se parten, frases diminutas se unen
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Iterator

import ftfy
import pysbd
from lingua import Language, LanguageDetectorBuilder
from num2words import num2words

HERE = os.path.dirname(os.path.abspath(__file__))
DICT_PATH = os.path.join(HERE, "pronunciacion.json")
SESEO = True   # pronunciación latina: z y c(e/i) suenan como s

@dataclass
class Segment:
    text: str
    lang: str
    pause: float = 0.3   # silencio después del segmento (s)
    speed: float = 1.0   # multiplicador de velocidad


# ----------------------------------------------------------------------------
# Configuración por idioma
# ----------------------------------------------------------------------------
CFG = {
    "es": dict(num="es", thou=".", dec=",", decw="coma", pct="por ciento", and_="y",
               plus="más", eq="igual a", minus="menos", to="a", times="por",
               at="arroba", slash="barra", link="enlace", email="correo electrónico",
               code="código omitido", number="número", deg="grados",
               degc="grados centígrados", degf="grados Fahrenheit", dot="punto",
               cur={"$": "pesos", "€": "euros", "£": "libras"}),
    "en": dict(num="en", thou=",", dec=".", decw="point", pct="percent", and_="and",
               plus="plus", eq="equals", minus="minus", to="to", times="times",
               at="at", slash="slash", link="link", email="email address",
               code="code omitted", number="number", deg="degrees",
               degc="degrees Celsius", degf="degrees Fahrenheit", dot="dot",
               cur={"$": "dollars", "€": "euros", "£": "pounds"}),
    "fr": dict(num="fr", thou=".", dec=",", decw="virgule", pct="pour cent", and_="et",
               plus="plus", eq="égale", minus="moins", to="à", times="fois",
               at="arobase", slash="barre oblique", link="lien",
               email="adresse e-mail", code="code omis", number="numéro",
               deg="degrés", degc="degrés Celsius", degf="degrés Fahrenheit", dot="point",
               cur={"$": "dollars", "€": "euros", "£": "livres"}),
    "it": dict(num="it", thou=".", dec=",", decw="virgola", pct="per cento", and_="e",
               plus="più", eq="uguale a", minus="meno", to="a", times="per",
               at="chiocciola", slash="barra", link="link", email="indirizzo email",
               code="codice omesso", number="numero", deg="gradi",
               degc="gradi Celsius", degf="gradi Fahrenheit", dot="punto",
               cur={"$": "dollari", "€": "euro", "£": "sterline"}),
    "pt": dict(num="pt_BR", thou=".", dec=",", decw="vírgula", pct="por cento", and_="e",
               plus="mais", eq="igual a", minus="menos", to="a", times="vezes",
               at="arroba", slash="barra", link="link", email="endereço de email",
               code="código omitido", number="número", deg="graus",
               degc="graus Celsius", degf="graus Fahrenheit", dot="ponto",
               cur={"$": "dólares", "€": "euros", "£": "libras"}),
}

MONTHS = {
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre"],
    "it": ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
           "agosto", "settembre", "ottobre", "novembre", "dicembre"],
    "pt": ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
           "setembro", "outubro", "novembro", "dezembro"],
}
FIRST = {"es": "primero", "fr": "premier", "it": "primo", "pt": "primeiro"}
DATE_TPL = {"es": "{d} de {M} de {y}", "pt": "{d} de {M} de {y}",
            "fr": "{d} {M} {y}", "it": "{d} {M} {y}", "en": "{M} {d}, {y}"}
TIME_SEP = {"fr": "heures", "it": "e", "pt": "e"}

UNITS = {
    "es": {"km/h": "kilómetros por hora", "km": "kilómetros", "kg": "kilogramos",
           "cm": "centímetros", "mm": "milímetros", "mg": "miligramos",
           "GB": "gigabytes", "MB": "megabytes", "KB": "kilobytes", "TB": "terabytes",
           "GHz": "gigahercios", "MHz": "megahercios", "Hz": "hercios",
           "ms": "milisegundos"},
    "en": {"km/h": "kilometers per hour", "mph": "miles per hour", "km": "kilometers",
           "kg": "kilograms", "cm": "centimeters", "mm": "millimeters",
           "mg": "milligrams", "GB": "gigabytes", "MB": "megabytes",
           "KB": "kilobytes", "TB": "terabytes", "GHz": "gigahertz",
           "MHz": "megahertz", "Hz": "hertz", "ms": "milliseconds"},
}

# Abreviaturas: (patrón, reemplazo, puede_terminar_oración)
ABBR = {
    "es": [
        (r"\bDra\.", "doctora", False), (r"\bDr\.", "doctor", False),
        (r"\bSrta\.", "señorita", False), (r"\bSra\.", "señora", False),
        (r"\bSr\.", "señor", False), (r"\bUds\.", "ustedes", False),
        (r"\bUd\.", "usted", False), (r"\bIng\.", "ingeniero", False),
        (r"\bLic\.", "licenciado", False), (r"\bProf\.", "profesor", False),
        (r"\bAv\.", "avenida", False), (r"\bpágs\.", "páginas", False),
        (r"\bpág\.", "página", False), (r"\bnúm\.", "número", False),
        (r"\bfig\.", "figura", False), (r"\bvs\.", "versus", False),
        (r"\bEE\.\s?UU\.", "Estados Unidos", True), (r"\betc\.", "etcétera", True),
        (r"\bp\.\s?ej\.", "por ejemplo", False), (r"\bi\.\s?e\.", "es decir", False),
        (r"\baprox\.", "aproximadamente", True),
        (r"\b[aA]\.\s?[mM]\.", "de la mañana", True),
        (r"\b[pP]\.\s?[mM]\.", "de la tarde", True),
    ],
    "en": [
        (r"\bDr\.", "Doctor", False), (r"\bMrs\.", "Missus", False),
        (r"\bMr\.", "Mister", False), (r"\bMs\.", "Miss", False),
        (r"\bProf\.", "Professor", False), (r"\bvs\.", "versus", False),
        (r"\be\.g\.", "for example", False), (r"\bi\.e\.", "that is", False),
        (r"\bU\.S\.(?:A\.)?", "United States", False), (r"\betc\.", "et cetera", True),
        (r"\bapprox\.", "approximately", True),
        (r"\b[aA]\.[mM]\.", "A M", True), (r"\b[pP]\.[mM]\.", "P M", True),
    ],
    "fr": [
        (r"\bMme\.?", "madame", False), (r"\bMlle\.?", "mademoiselle", False),
        (r"\bM\.(?=\s+[A-ZÉ])", "monsieur", False), (r"\bDr\.?", "docteur", False),
        (r"\betc\.", "et cetera", True), (r"\bp\.\s?ex\.", "par exemple", False),
    ],
    "it": [
        (r"\bDott\.", "dottor", False), (r"\bSig\.", "signor", False),
        (r"\bProf\.", "professor", False), (r"\becc\.", "eccetera", True),
    ],
    "pt": [
        (r"\bDra\.", "doutora", False), (r"\bDr\.", "doutor", False),
        (r"\bSra\.", "senhora", False), (r"\bSr\.", "senhor", False),
        (r"\betc\.", "etcétera", True), (r"\bp\.\s?ex\.", "por exemplo", False),
    ],
}

LETTERS_ES = {
    "A": "a", "B": "be", "C": "ce", "D": "de", "E": "e", "F": "efe", "G": "ge",
    "H": "hache", "I": "i", "J": "jota", "K": "ka", "L": "ele", "M": "eme",
    "N": "ene", "O": "o", "P": "pe", "Q": "cu", "R": "erre", "S": "ese", "T": "te",
    "U": "u", "V": "uve", "W": "doble ve", "X": "equis", "Y": "ye", "Z": "zeta",
}
# Siglas que se leen como palabra, y palabras comunes en mayúsculas
KEEP = {"NASA", "ONU", "OTAN", "UNESCO", "FIFA", "UEFA", "OPEP", "COVID", "LASER",
        "RADAR", "ASCII", "UNICEF", "SIDA", "PYME", "ICETEX", "SENA", "DANE",
        "UNAM", "EAFIT", "DIAN"}
STOP = {"EL", "LA", "LOS", "LAS", "UN", "UNA", "Y", "O", "DE", "EN", "NO", "SI", "AL",
        "LO", "SE", "ME", "TE", "LE", "THE", "AND", "OR", "NOT", "YES", "IT", "IS", "IN",
        "ON", "AT", "OF", "TO", "AS", "BY", "OK", "LES", "DU", "UNE", "ET", "IL", "IO",
        "TU"}
ES_FUNCTION_WORDS = {"y", "o", "e", "u", "a", "de", "del", "al", "en", "con", "por",
                     "para", "que", "como", "pero", "hasta", "desde", "ni", "sin",
                     "sobre", "entre"}

# ----------------------------------------------------------------------------
# Detección de idioma y segmentación de oraciones
# ----------------------------------------------------------------------------
_LING = {Language.SPANISH: "es", Language.ENGLISH: "en", Language.FRENCH: "fr",
         Language.ITALIAN: "it", Language.PORTUGUESE: "pt"}
_DET = (LanguageDetectorBuilder.from_languages(*_LING)
        .with_preloaded_language_models().build())

_SEG_LANG = {"es": "es", "en": "en", "fr": "fr", "it": "it", "pt": "es"}  # pysbd no tiene pt
_segs: dict = {}

def _seseo(s: str) -> str:
    s = s.replace("z", "s").replace("Z", "S")
    s = re.sub(r"c(?=[eiéí])", "s", s)
    s = re.sub(r"C(?=[eiéí])", "S", s)
    return s

def _segmenter(lang: str):
    if lang not in _segs:
        _segs[lang] = pysbd.Segmenter(language=_SEG_LANG[lang], clean=False)
    return _segs[lang]


class _Ctx:
    def __init__(self, forced, base):
        self.forced = forced
        self.base = base
        self.prev = base


def _pick_lang(s: str, ctx: _Ctx, commit: bool = True) -> str:
    """Idioma de una oración; en frases cortas o dudosas hereda el anterior."""
    if ctx.forced:
        return ctx.forced
    n = len(re.findall(r"\w+", s))
    if n < 4:
        return ctx.prev
    cv = _DET.compute_language_confidence_values(s)
    if not cv:
        return ctx.prev
    need = 0.6 if n >= 8 else 0.8
    if cv[0].value < need:
        return ctx.prev
    lang = _LING[cv[0].language]
    if commit:
        ctx.prev = lang
    return lang


def _detect_base(text: str, default: str) -> str:
    sample = re.sub(r"\s+", " ", text[:2000])
    if len(sample.split()) < 4:
        return default
    cv = _DET.compute_language_confidence_values(sample)
    if cv and cv[0].value >= 0.5:
        return _LING[cv[0].language]
    return default


# ----------------------------------------------------------------------------
# Diccionario de pronunciación (recarga en caliente al cambiar el archivo)
# ----------------------------------------------------------------------------
_dict_cache = {"mtime": None, "data": {}}


def _load_dict() -> dict:
    try:
        mt = os.path.getmtime(DICT_PATH)
    except OSError:
        return {}
    if _dict_cache["mtime"] != mt:
        try:
            with open(DICT_PATH, encoding="utf-8") as f:
                _dict_cache["data"] = json.load(f)
        except Exception as e:  # JSON mal formado: conserva el anterior
            print(f"[normalize] pronunciacion.json inválido: {e}", file=sys.stderr)
        _dict_cache["mtime"] = mt
    return _dict_cache["data"]


def _apply_dict(s: str, lang: str) -> str:
    d = _load_dict()
    entries = {**d.get("*", {}), **d.get(lang, {})}
    for k in sorted(entries, key=len, reverse=True):
        s = re.sub(rf"(?<!\w){re.escape(k)}(?!\w)", lambda m, r=entries[k]: r, s,
                   flags=re.I)
    return s


def _spell_acronyms(s: str, lang: str) -> str:
    words = re.findall(r"[^\W\d_]+", s)
    up = [w for w in words if len(w) >= 2 and w.isupper()]
    if len(words) >= 3 and len(up) / len(words) >= 0.6:
        return s  # frase en MAYÚSCULAS: no deletrear cada palabra
    keep = KEEP | set(_load_dict().get("_keep", []))

    def rep(m):
        w = m.group(0)
        if w in keep or w in STOP or re.fullmatch(r"[IVX]+", w):
            return w
        if len(w) == 5 and sum(c in "AEIOU" for c in w) >= 2:
            return w    # palabra pronunciable en mayúsculas (FLOOR, LINUX): no se deletrea
        if lang == "es":
            return " ".join(LETTERS_ES[c] for c in w)
        return " ".join(w)

    return re.sub(r"(?<!\w)[A-Z]{2,5}(?!\w)", rep, s)


# ----------------------------------------------------------------------------
# Números
# ----------------------------------------------------------------------------
NUM = r"(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
NUMX = rf"(?<![\w.,])(?P<n>{NUM})(?!\d|[.,]\d)"


def _digits(s: str, cfg) -> str:
    return " ".join(num2words(int(c), lang=cfg["num"]) for c in s)


def _say_int(ip: str, cfg, lang: str, year_ok: bool = False) -> str:
    if (len(ip) > 1 and ip[0] == "0") or len(ip) > 9:
        return _digits(ip, cfg)
    n = int(ip)
    if lang == "en" and year_ok and len(ip) == 4 and 1950 <= n <= 2099:
        return num2words(n, lang="en", to="year")
    return num2words(n, lang=cfg["num"])


def _say_num(tok: str, lang: str) -> str:
    cfg = CFG[lang]
    t, d = cfg["thou"], cfg["dec"]
    frac = None
    plain = tok.isdigit()
    if re.fullmatch(rf"\d{{1,3}}(?:{re.escape(t)}\d{{3}})+(?:{re.escape(d)}\d+)?", tok):
        if d in tok:
            ip, frac = tok.rsplit(d, 1)
        else:
            ip = tok
        ip = ip.replace(t, "")
    else:
        mm = re.fullmatch(r"(\d+)(?:[.,](\d+))?", tok)
        if not mm:
            return tok
        ip, frac = mm.group(1), mm.group(2)
    words = _say_int(ip, cfg, lang, year_ok=plain)
    if frac is None:
        return words
    fw = (_digits(frac, cfg) if (frac[0] == "0" or len(frac) > 2)
          else num2words(int(frac), lang=cfg["num"]))
    return f"{words} {cfg['decw']} {fw}"


def _date_words(d: int, m: int, y: str, lang: str) -> str | None:
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return None
    cfg = CFG[lang]
    if lang == "en":
        dw = num2words(d, lang="en", to="ordinal")
    elif d == 1 and lang in FIRST:
        dw = FIRST[lang]
    else:
        dw = num2words(d, lang=cfg["num"])
    yw = _say_int(y, cfg, lang, year_ok=True)
    return DATE_TPL[lang].format(d=dw, M=MONTHS[lang][m - 1], y=yw)


def _norm_numbers(s: str, lang: str) -> str:
    cfg = CFG[lang]

    # Fechas dd/mm/aaaa (o mm/dd en inglés) y aaaa-mm-dd
    def dmy(m):
        a, b, y = int(m[1]), int(m[2]), m[3]
        d, mo = (b, a) if lang == "en" else (a, b)
        if lang == "en" and a > 12:
            d, mo = a, b
        if lang != "en" and b > 12 >= a:
            d, mo = b, a
        return _date_words(d, mo, y, lang) or m[0]

    s = re.sub(r"(?<![\d/.-])(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?![\d/-])", dmy, s)
    s = re.sub(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])",
               lambda m: _date_words(int(m[3]), int(m[2]), m[1], lang) or m[0], s)

    # Horas hh:mm
    def hhmm(m):
        h, mi = int(m[1]), int(m[2])
        if lang == "es":
            hw = "una" if h == 1 else num2words(h, lang="es")
            return f"{hw} en punto" if mi == 0 else f"{hw} y {num2words(mi, lang='es')}"
        if lang == "en":
            hw = num2words(h, lang="en")
            if mi == 0:
                return f"{hw} o'clock"
            return f"{hw} oh {num2words(mi, lang='en')}" if mi < 10 else \
                f"{hw} {num2words(mi, lang='en')}"
        hw = num2words(h, lang=cfg["num"])
        return hw if mi == 0 else f"{hw} {TIME_SEP[lang]} {num2words(mi, lang=cfg['num'])}"

    s = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", hhmm, s)

    # Versiones e IPs: 1.2.3 -> "1 punto 2 punto 3" (salvo 1.200.000 que es un número)
    def version(m):
        tok = m[1]
        if re.fullmatch(rf"\d{{1,3}}(?:{re.escape(cfg['thou'])}\d{{3}})+", tok):
            return m[0]
        return f" {cfg['dot']} ".join(_say_int(p, cfg, lang) for p in tok.split("."))

    s = re.sub(r"(?<![\w.])v?(\d+(?:\.\d+){2,})(?![\w.])", version, s)

    # Ordinales
    if lang == "es":
        def ordinal_es(m):
            w = num2words(int(m[1]), lang="es", to="ordinal")
            return w[:-1] + "a" if m[2] == "ª" and w.endswith("o") else w
        s = re.sub(r"(?<![\w.,])(\d+)\.?\s?([ºª])", ordinal_es, s)
    elif lang == "en":
        s = re.sub(r"(?<![\w.,])(\d+)(?:st|nd|rd|th)\b",
                   lambda m: num2words(int(m[1]), lang="en", to="ordinal"), s)

    # Grados
    def degrees(m):
        u = (m["u"] or "").upper()
        word = cfg["degc"] if u == "C" else cfg["degf"] if u == "F" else cfg["deg"]
        return f"{m['n']} {word}"

    s = re.sub(rf"(?<![\w.,])(?P<n>{NUM})\s?°\s?(?P<u>[CcFf])?(?![A-Za-z])", degrees, s)

    # Unidades
    if lang in UNITS:
        pat = "|".join(sorted(map(re.escape, UNITS[lang]), key=len, reverse=True))
        s = re.sub(rf"(?<![\w.,])(?P<n>{NUM})\s?(?P<u>{pat})\b",
                   lambda m: f"{m['n']} {UNITS[lang][m['u']]}", s)

    # Porcentajes y monedas
    s = re.sub(rf"(?<![\w.,])(?P<n>{NUM})\s?%",
               lambda m: f"{_say_num(m['n'], lang)} {cfg['pct']}", s)
    s = re.sub(rf"(?P<c>[$€£])\s?(?P<n>{NUM})(?!\d|[.,]\d)",
               lambda m: f"{_say_num(m['n'], lang)} {cfg['cur'][m['c']]}", s)
    s = re.sub(rf"(?<![\w.,])(?P<n>{NUM})\s?(?P<c>[$€£])",
               lambda m: f"{_say_num(m['n'], lang)} {cfg['cur'][m['c']]}", s)

    # Rangos y negativos
    s = re.sub(r"(?<![\d-])(\d{1,4})\s?[-–—]\s?(\d{1,4})(?![\d-])",
               rf"\1 {cfg['to']} \2", s)
    s = re.sub(r"(?<![\w.])[-−](?=\d)", cfg["minus"] + " ", s)

    # Números sueltos
    def plain(m):
        w = _say_num(m["n"], lang)
        if lang == "es" and w.endswith("uno"):
            nxt = re.match(r"\s+([^\W\d_]+)", m.string[m.end():])
            if nxt and nxt[1].lower() not in ES_FUNCTION_WORDS:
                w = w[:-3] + ("ún" if w.endswith("veintiuno") else "un")
        return w

    return re.sub(NUMX, plain, s)


# ----------------------------------------------------------------------------
# Normalización por oración
# ----------------------------------------------------------------------------
def _norm_sentence(s: str, lang: str) -> str:
    cfg = CFG[lang]
    s = _norm_numbers(s, lang)

    # Símbolos
    s = re.sub(r"\s*&\s*", f" {cfg['and_']} ", s)
    s = re.sub(r"@(?=\w)", f"{cfg['at']} ", s)
    s = re.sub(r"(?<=\s)\+(?=\s)", cfg["plus"], s)
    s = re.sub(r"(?<=\s)=(?=\s)", cfg["eq"], s)
    s = re.sub(r"[×✕]", f" {cfg['times']} ", s)
    s = re.sub(r"#(?=\d)", f"{cfg['number']} ", s)
    s = re.sub(r"#(?=\w)", "", s)
    s = re.sub(r"\s*(?:→|->|=>|⇒)\s*", ", ", s)
    s = re.sub(r"°", f" {cfg['deg']} ", s)
    s = re.sub(r"%", f" {cfg['pct']}", s)
    s = re.sub(r"\b(?:y/o|and/or)\b", {"es": "y o", "en": "and or"}.get(lang, "y o"), s)
    s = re.sub(r"(?<=\w)/(?=\w)", f" {cfg['slash']} ", s)
    s = re.sub(r"[|~^]", " ", s)
    s = s.replace("_", " ")

    s = _apply_dict(s, lang)
    s = _spell_acronyms(s, lang)
    if SESEO and lang == "es":
        s = _seseo(s)

    # Puntos suspensivos y guiones (pausas)
    s = re.sub(r"\.{3,}|…", ", ", s)
    s = re.sub(r"\s[—–-]\s|[—–]", ", ", s)

    # Paréntesis y corchetes -> inciso entre comas
    s = re.sub(r"\s*[(\[{]([^)\]}]*)[)\]}]", r", \1,", s)

    # Comillas
    s = re.sub(r"[“”«»„‟\"‘]", "", s)
    s = s.replace("’", "'")
    s = re.sub(r"(?<!\w)'|'(?!\w)", "", s)

    # Limpieza de puntuación
    s = re.sub(r"([¡¿])\1+", r"\1", s)
    s = re.sub(r"([!?])\1+", r"\1", s)
    s = re.sub(r"[!?]{2,}", lambda m: "?" if "?" in m[0] else "!", s)
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    s = re.sub(r",(\s*,)+", ",", s)
    s = re.sub(r",\s*([.;:!?])", r"\1", s)
    s = re.sub(r"^[,;:\s]+", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    if s and re.search(r"\w", s) and s[-1] not in ".!?…:;":
        s = s.rstrip(",") + "."
    return s


# ----------------------------------------------------------------------------
# Limpieza global y pre-pase por unidad
# ----------------------------------------------------------------------------
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
                    "\uFE0F\u20E3]")
_CODE = "⟦CODE⟧"


def _clean(t: str) -> str:
    t = ftfy.fix_text(t)
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"[\u00a0\u2007\u202f]", " ", t)
    t = re.sub(r"[\u200b\u200c\u200d\ufeff\u00ad\u2060]", "", t)
    t = re.sub(r"```.*?```", f"\n\n{_CODE}\n\n", t, flags=re.S)
    t = re.sub(r"`([^`\n]*)`", r"\1", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r'\[([^\]]+)\]\([^)\s]+(?:\s+"[^"]*")?\)', r"\1", t)
    t = re.sub(r"</?[A-Za-z][^>\n]*>", "", t)
    t = re.sub(r"\[\d+(?:\s*[,–-]\s*\d+)*\]", "", t)       # citas [1], [2-4]
    t = re.sub(r"[¹²³⁴⁵⁶⁷⁸⁹⁰]+", "", t)
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", t)
    t = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"\1", t)
    t = re.sub(r"~~(.+?)~~", r"\1", t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"[ \t]+", " ", t)
    return t


def _prepass(t: str, lang: str) -> str:
    cfg = CFG[lang]
    t = t.replace(_CODE, f"{cfg['code']}.")

    def url(m):
        u = m[0]
        trail = re.search(r"[.,;:!?)\]}]+$", u)
        return cfg["link"] + (trail[0] if trail else "")

    t = re.sub(r"(?:https?://|www\.)\S+", url, t)
    t = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", cfg["email"], t)
    for pat, rep, may_end in ABBR.get(lang, []):
        if may_end:
            t = re.sub(pat + r'(?=\s+[A-ZÁÉÍÓÚÑ¿¡"“«]|\s*$)', rep + ".", t)
        t = re.sub(pat, rep, t)
    return t


# ----------------------------------------------------------------------------
# Unidades (párrafos, títulos, viñetas)
# ----------------------------------------------------------------------------
BULLET = re.compile(r"^\s*(?:[-*•·▪‣●○–—]|\d{1,3}[.)]|[a-zA-Z][.)])\s+")
# Línea que es solo un número ("1", "2.", "(3)"): numeración de lista copiada de una web
MARKER = re.compile(r"^\(?(\d{1,3})[.)]?$")


def _heading_like(line: str) -> bool:
    w = line.split()
    return (0 < len(w) <= 8 and line[-1] not in '.!?,;:…)"”»' and _CODE not in line
            and not re.search(r"[.!?]\s+\S", line))


def _soft_wrap(cur: str, nxt: str) -> bool:
    """¿La línea `cur` continúa en `nxt` (texto cortado por ancho, típico de PDFs)?"""
    if cur[-1] in ",;":
        return True
    if cur[-1] in '.!?…:»”")':
        return False
    if nxt[:1].islower():
        return True   # la siguiente línea empieza en minúscula: es continuación
    return len(cur) >= 40


def _join(cur: str, nxt: str) -> str:
    if re.search(r"[^\W\d_]-$", cur) and nxt[:1].islower():
        return cur[:-1] + nxt   # palabra partida con guion al final de línea
    return cur + " " + nxt


# Lista pegada sin saltos de línea (copiar de una web con AX): "...noticed1Redemptions ... agree.2The gap"
_GLUED_NUM = re.compile(r"(?<=[a-z.!?\"”)])(\d{1,2})(?=[A-Z][a-z])")


def _restore_list_breaks(text: str) -> str:
    """Si el texto no tiene ningún salto de línea, reconstruye la numeración 1, 2, 3...
    pegada entre palabras. Conservador: solo números consecutivos desde 1, y el 1 debe
    ir tras un título corto (2-12 palabras, sin puntuación de frase)."""
    if "\n" in text:
        return text
    found, expected = [], 1
    for m in _GLUED_NUM.finditer(text):
        if int(m.group(1)) != expected:
            continue
        if expected == 1:
            head = text[:m.start()]
            if not 2 <= len(head.split()) <= 12 or re.search(r"[.!?:]\s", head):
                continue
        found.append(m)
        expected += 1
    # un único "1" solo se acepta tras un título de 3+ palabras (evita "iPhone1Pro")
    if not found or (len(found) == 1 and len(text[:found[0].start()].split()) < 3):
        return text
    out, last = [], 0
    for m in found:
        out.append(text[last:m.start()] + "\n" + m.group(1) + "\n")
        last = m.end()
    out.append(text[last:])
    return "".join(out)


def _block_lines(p: str) -> list[str]:
    lines = []
    for raw in p.split("\n"):
        ln = raw.strip()
        if not ln or re.fullmatch(r"[-*_=~|:\s]{3,}", ln):
            continue
        if ln.count("|") >= 2:
            ln = re.sub(r"\s*\|\s*", ", ", ln.strip("| ")).strip(", ")
        lines.append(ln)
    return lines


def _units(text: str) -> Iterator[tuple[str, str, bool]]:
    blocks = [ls for ls in map(_block_lines, re.split(r"\n\s*\n", text)) if ls]
    for bi, lines in enumerate(blocks):
        items: list[tuple[str, str]] = []
        cur = None

        def flush(cur=None):
            if cur:
                items.append(("heading" if _heading_like(cur) else "para", cur))

        for idx, ln in enumerate(lines):
            # Siguiente línea: la del mismo bloque o la primera del bloque siguiente
            # (el HTML separa con línea en blanco el número y su párrafo).
            nxt = (lines[idx + 1] if idx + 1 < len(lines)
                   else blocks[bi + 1][0] if bi + 1 < len(blocks) else None)
            # Número solo en su línea y seguido de texto (no de continuación en minúscula):
            # marcador de lista. Nunca se une a la línea anterior ni a la siguiente.
            m = MARKER.match(ln)
            if m and nxt is not None and not nxt[:1].islower():
                if cur and not items and cur[-1] not in ".!?…:;":
                    items.append(("heading", cur))      # título (aunque sea largo) antes de la lista
                else:
                    flush(cur)
                cur = None
                items.append(("marker", m.group(1)))
                continue
            m = re.match(r"#{1,6}\s+(.*)", ln)
            if m:
                flush(cur); cur = None
                items.append(("heading", m.group(1).strip()))
                continue
            m = BULLET.match(ln)
            if m:
                flush(cur); cur = None
                items.append(("bullet", ln[m.end():].strip()))
                continue
            ln = re.sub(r"^>+\s?", "", ln)
            if cur is None:
                cur = ln
            elif _soft_wrap(cur, ln):
                cur = _join(cur, ln)
            else:
                flush(cur); cur = ln
        flush(cur)
        for i, (k, t) in enumerate(items):
            if t.strip():
                yield k, t, i == len(items) - 1 or items[i + 1][0] == "marker"


# ----------------------------------------------------------------------------
# Segmentos
# ----------------------------------------------------------------------------
def _pause_for(text: str) -> float:
    last = text[-1:]
    return {"?": 0.4, "!": 0.4, ":": 0.35, ";": 0.25, ",": 0.2}.get(last, 0.3)


def _split_long(s: str, maxlen: int = 220) -> list[str]:
    out = []
    while len(s) > maxlen:
        window = s[:maxlen]
        idx = max(window.rfind("; "), window.rfind(": "), window.rfind(", "))
        if idx < 60:
            idx = window.rfind(" ")
            if idx < 60:
                break
            out.append(s[:idx].rstrip() + ",")
            s = s[idx + 1:]
        else:
            out.append(s[:idx + 1])
            s = s[idx + 2:]
    out.append(s)
    return out


def _merge_tiny(segs: list[Segment]) -> list[Segment]:
    out, i = [], 0
    while i < len(segs):
        s = segs[i]
        while len(s.text.split()) <= 2 and i + 1 < len(segs) and segs[i + 1].lang == s.lang:
            s = Segment(s.text + " " + segs[i + 1].text, s.lang)
            i += 1
        out.append(s)
        i += 1
    return out


def _unit_segments(kind: str, text: str, para_end: bool, ctx: _Ctx) -> list[Segment]:
    blang = _pick_lang(text, ctx, commit=False)
    t = _prepass(text, blang).strip()
    if not t:
        return []
    if kind == "heading":
        t = re.sub(r"[:,;]+$", "", t)
        if t[-1] not in ".!?":
            t += "."
    elif t[-1] not in ".!?…:;":
        t += "."

    segs: list[Segment] = []
    for s in _segmenter(blang).segment(t):
        s = s.strip()
        if not s:
            continue
        lang = _pick_lang(s, ctx)
        txt = _norm_sentence(s, lang)
        if not re.search(r"\w", txt):
            continue
        for piece in _split_long(txt):
            segs.append(Segment(piece, lang))

    segs = _merge_tiny(segs)
    for seg in segs:
        seg.pause = _pause_for(seg.text)
        if kind == "heading":
            seg.speed = 0.95
    if segs:
        segs[-1].pause = (0.9 if kind == "heading"
                          else 0.35 if kind == "marker"
                          else 0.7 if para_end
                          else 0.5)
    return segs


def prepare_iter(text: str, lang: str = "auto", default: str = "es") -> Iterator[Segment]:
    """Genera segmentos de forma perezosa: el primero sale sin procesar todo el texto."""
    forced = None if lang in (None, "", "auto") else lang
    if forced and forced not in CFG:
        forced = default
    text = _restore_list_breaks(_clean(text))
    ctx = _Ctx(forced, forced or _detect_base(text, default))
    for kind, t, para_end in _units(text):
        yield from _unit_segments(kind, t, para_end, ctx)


def prepare(text: str, lang: str = "auto", default: str = "es") -> list[Segment]:
    return list(prepare_iter(text, lang, default))


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Muestra cómo se segmenta y normaliza un texto")
    ap.add_argument("text", nargs="*")
    ap.add_argument("--lang", default="auto")
    a = ap.parse_args()
    src = " ".join(a.text) if a.text else sys.stdin.read()
    for sg in prepare(src, a.lang):
        print(f"[{sg.lang} pausa={sg.pause:.2f} vel={sg.speed:.2f}] {sg.text}")