"""elevenlabs_tts.py: backend opcional de TTS con la API REST de ElevenLabs (sin SDK).

Pensado para el plan gratuito: caché en disco (repetir un texto no gasta créditos),
tope de caracteres por lectura (`max_chars`) y contador de caracteres facturados.
La clave va en la variable de entorno ELEVENLABS_API_KEY o en `.env` (ignorado por git).

Prueba rápida (gasta pocos créditos):
    python elevenlabs_tts.py --voices            # lista voces de tu cuenta (gratis)
    python elevenlabs_tts.py --say "Hola mundo"  # sintetiza y reproduce
"""
from __future__ import annotations

import hashlib
import os
import re
import sys

import numpy as np
import requests

from model_config import ConfigError, load_models

API = "https://api.elevenlabs.io"
SR = 24000                      # coincide con reader.SR; se pide pcm_24000 (int16 mono)
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, ".cache", "elevenlabs")


def load_dotenv(path: str | None = None) -> None:
    """Carga KEY=VALOR de `.env` (ignorado por git) sin pisar variables ya definidas."""
    path = path or os.path.join(HERE, ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.removeprefix("export ").partition("=")
            key, value = key.strip(), value.strip().strip("\"'")
            if key and value and not os.environ.get(key):
                os.environ[key] = value


_ID_RE = re.compile(r"[A-Za-z0-9]{20}")        # forma de un voice_id de ElevenLabs


def _env_overrides(cfg: dict) -> dict:
    """Aplica .env / entorno sobre la config (prioridad máxima):
    ELEVENLABS_MODEL_ID, y ELEVENLABS_VOICE_<IDIOMA> (p. ej. _ES, _EN) con nombre o voice_id."""
    cfg = {**cfg, "voices": {k: dict(v) for k, v in cfg["voices"].items() if not k.startswith("_")}}
    if os.getenv("ELEVENLABS_MODEL_ID", "").strip():
        cfg["model_id"] = os.environ["ELEVENLABS_MODEL_ID"].strip()
    prefix = "ELEVENLABS_VOICE_"
    ids, names = {}, {}                 # ELEVENLABS_VOICE_EN (id o nombre), ELEVENLABS_VOICE_EN_NAME (nombre)
    for key, value in os.environ.items():
        value = value.strip()
        if key.startswith(prefix) and value:
            lang = key[len(prefix):].lower()
            (names.__setitem__(lang[:-5], value) if lang.endswith("_name") else ids.__setitem__(lang, value))
    for lang in [*ids, *(n for n in names if n not in ids)]:
        entry = ({"voice_id": ids[lang]} if _ID_RE.fullmatch(ids[lang]) else {"voice_name": ids[lang]}) \
            if lang in ids else dict(cfg["voices"].get(lang, {}))
        if lang in names:
            entry["voice_name"] = names[lang]
        cfg["voices"][lang] = entry
    return cfg


class ElevenLabsError(RuntimeError):
    """Fallo de configuración, de red o de la API de ElevenLabs."""


def _explain(r: requests.Response) -> str:
    try:
        detail = r.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("status")
    msg = f"HTTP {r.status_code}: {detail or r.text[:200]}"
    hints = {401: "clave inválida (revisa ELEVENLABS_API_KEY)",
             402: "esta voz/función requiere un plan de pago (las voces de la librería no siempre están en el plan gratuito)",
             404: "ese voice_id no existe o no está en tu cuenta (My Voices)",
             429: "límite de uso o de créditos alcanzado"}
    return f"{msg} -> {hints[r.status_code]}" if r.status_code in hints else msg


class ElevenLabs:
    def __init__(self, cfg: dict | None = None):
        cfg = cfg or (load_models()["tts"].get("elevenlabs"))
        if not cfg:
            raise ElevenLabsError("Falta 'tts.elevenlabs' en models.json")
        load_dotenv()
        self.key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        if not self.key:
            raise ElevenLabsError("Falta ELEVENLABS_API_KEY: ponla en .env (cp .env.example .env) o en el entorno")
        cfg = _env_overrides(cfg)
        self.model = cfg["model_id"]
        self.voices = cfg["voices"]             # idioma -> {voice_name | voice_id}
        self._ids: dict[str, str] = {}          # idioma -> voice_id ya resuelto
        self._verified: set[tuple[str, str]] = set()   # (voice_id, nombre) ya comprobados
        self.max_chars = int(cfg.get("max_chars", 600))
        self.use_cache = bool(cfg.get("cache", True))
        self.total_chars = 0        # caracteres facturados en esta sesión (sin contar aciertos de caché)

    def _headers(self) -> dict:
        return {"xi-api-key": self.key}

    def _get(self, path: str, **params) -> dict:
        try:
            r = requests.get(f"{API}{path}", headers=self._headers(), params=params, timeout=15)
        except requests.RequestException as e:
            raise ElevenLabsError(f"sin conexión con ElevenLabs: {e.__class__.__name__}") from None
        if r.status_code != 200:
            raise ElevenLabsError(_explain(r))
        return r.json()

    def list_voices(self, search: str = "") -> list[dict]:
        """Voces de tu cuenta (no consume créditos)."""
        params = {"page_size": 50}
        if search:
            params["search"] = search
        return self._get("/v2/voices", **params).get("voices", [])

    def _verify(self, vid: str, expected: str, lang: str) -> None:
        """Comprueba (llamada gratuita, sin créditos) que `vid` sea realmente la voz `expected`."""
        if (vid, expected.lower()) in self._verified:
            return
        actual = self._get(f"/v1/voices/{vid}").get("name", "")
        if expected.strip().lower() not in actual.lower():
            raise ElevenLabsError(
                f"voz inconsistente [{lang}]: el voice_id {vid} es '{actual}', no '{expected}'. "
                "Corrige voice_id o voice_name (no se genera audio, no se gastan créditos)")
        self._verified.add((vid, expected.lower()))

    def voice_id(self, lang: str = "es") -> str:
        """Voz del idioma (si no hay una propia, usa la primera definida en 'voices')."""
        entry = self.voices.get(lang) or next(iter(self.voices.values()))
        key = entry.get("voice_id") or entry["voice_name"]
        if key in self._ids:
            return self._ids[key]
        if entry.get("voice_id"):
            if entry.get("voice_name"):             # id + nombre: ambos deben coincidir
                self._verify(entry["voice_id"], entry["voice_name"], lang)
            self._ids[key] = entry["voice_id"]
            return self._ids[key]

        name = entry["voice_name"].strip().lower()
        words = name.replace("-", " ").split()
        found = self.list_voices(entry["voice_name"]) or self.list_voices(words[0])
        hits = ([v for v in found if v["name"].lower().startswith(name)]
                or [v for v in found if name in v["name"].lower()]
                or [v for v in found if all(w in v["name"].lower() for w in words)])
        if not hits:
            seen = ", ".join(v["name"] for v in found[:5]) or "ninguna"
            raise ElevenLabsError(
                f"No hay una voz '{entry['voice_name']}' en tu cuenta (coincidencias: {seen}). "
                f"Añádela a 'My Voices' en la web o pon su 'voice_id' en models.local.json "
                f"(tts.elevenlabs.voices.{lang}.voice_id)")
        self._ids[key] = hits[0]["voice_id"]
        print(f"[elevenlabs] [{lang}] voz '{hits[0]['name']}' -> {self._ids[key]}", file=sys.stderr)
        return self._ids[key]

    def synth(self, text: str, speed: float = 1.0, budget: int | None = None,
              lang: str = "es") -> tuple[np.ndarray, int]:
        """Devuelve (audio float32 a 24 kHz, caracteres facturados). Caché => 0 facturados.

        `budget`: caracteres que aún se pueden gastar; si el texto no está en caché y
        no cabe, lanza ElevenLabsError sin llamar a la API."""
        speed = round(min(1.2, max(0.7, speed)), 2)         # rango admitido por ElevenLabs
        vid = self.voice_id(lang)
        digest = hashlib.sha256(f"{self.model}|{vid}|{speed}|{text}".encode()).hexdigest()
        path = os.path.join(CACHE_DIR, f"{digest}.pcm")

        if self.use_cache and os.path.exists(path):
            with open(path, "rb") as f:
                return _pcm_to_float(f.read()), 0

        if budget is not None and len(text) > budget:
            raise ElevenLabsError(f"límite max_chars alcanzado ({self.max_chars} por lectura); lectura detenida")

        body = {"text": text, "model_id": self.model}
        if speed != 1.0:
            body["voice_settings"] = {"speed": speed}
        try:
            r = requests.post(f"{API}/v1/text-to-speech/{vid}", headers=self._headers(),
                              params={"output_format": "pcm_24000"}, json=body, timeout=30)
        except requests.RequestException as e:
            raise ElevenLabsError(f"sin conexión con ElevenLabs: {e.__class__.__name__}") from None
        if r.status_code != 200:
            raise ElevenLabsError(_explain(r))

        if self.use_cache:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path, "wb") as f:
                f.write(r.content)
        self.total_chars += len(text)
        print(f"[elevenlabs] {len(text)} caracteres (sesión: {self.total_chars})", file=sys.stderr)
        return _pcm_to_float(r.content), len(text)


def _pcm_to_float(raw: bytes) -> np.ndarray:
    if len(raw) % 2:                                        # int16: descarta un byte suelto
        raw = raw[:-1]
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Prueba del backend ElevenLabs")
    ap.add_argument("--voices", nargs="?", const="", metavar="FILTRO", help="Lista voces de tu cuenta (gratis)")
    ap.add_argument("--lang", default="es", help="Idioma de la voz para --say (es, en...)")
    ap.add_argument("--say", metavar="TEXTO", help="Sintetiza y reproduce (gasta créditos si no está en caché)")
    args = ap.parse_args()
    try:
        el = ElevenLabs()
        if args.voices is not None:
            for v in el.list_voices(args.voices):
                print(f"{v['voice_id']}  {v['name']}  ({v.get('category', '?')})")
        if args.say:
            import sounddevice as sd
            audio, billed = el.synth(args.say, budget=el.max_chars, lang=args.lang)
            print(f"voz={el.voice_id(args.lang)} modelo={el.model} facturados={billed}")
            sd.play(audio, SR)
            sd.wait()
        if args.voices is None and not args.say:
            ap.print_help()
    except (ElevenLabsError, ConfigError) as e:
        sys.exit(f"[elevenlabs] {e}")
