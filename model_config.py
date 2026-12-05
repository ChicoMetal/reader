"""model_config.py: lee los modelos del lector (LLM y voces/idiomas de TTS).

Dos archivos JSON, el segundo opcional:
  models.json        valores por defecto, versionado en git
  models.local.json  cambios propios de esta máquina, ignorado por git; se mezcla
                     encima de models.json y solo necesita las claves que cambian

Rutas alternativas: READER_MODELS (base) y READER_MODELS_LOCAL (local).
"""
from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS_PATH = os.getenv("READER_MODELS", os.path.join(HERE, "models.json"))
LOCAL_NAME = "models.local.json"

_LANG_KEYS = ("kokoro_lang", "voice", "detector", "segmenter")


class ConfigError(RuntimeError):
    """models.json / models.local.json falta o es inválido."""


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} no es JSON válido: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: debe ser un objeto JSON {{...}}")
    return data


def _merge(base: dict, over: dict) -> None:
    """Mezcla `over` sobre `base` (objetos anidados se combinan; el resto se reemplaza)."""
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value


def _validate(cfg: dict, source: str) -> None:
    llm = cfg.get("llm")
    if not isinstance(llm, dict) or not all(isinstance(llm.get(k), str) and llm[k] for k in ("url", "model")):
        raise ConfigError(f"{source}: 'llm' debe tener 'url' y 'model' (texto no vacío)")

    tts = cfg.get("tts") or {}
    if tts.get("provider", "kokoro") not in ("kokoro", "elevenlabs"):
        raise ConfigError(f"{source}: 'tts.provider' debe ser 'kokoro' o 'elevenlabs'")
    el = tts.get("elevenlabs")
    if el is not None:
        voices = el.get("voices") if isinstance(el, dict) else None
        entries = {k: v for k, v in (voices or {}).items() if not k.startswith("_")}
        ok = (isinstance(el, dict) and isinstance(el.get("model_id"), str) and el["model_id"]
              and entries and all(isinstance(v, dict) and (v.get("voice_id") or v.get("voice_name"))
                                  for v in entries.values())
              and isinstance(el.get("max_chars", 600), int) and el.get("max_chars", 600) > 0)
        if not ok:
            raise ConfigError(f"{source}: 'tts.elevenlabs' necesita 'model_id', 'max_chars' > 0 y "
                              "'voices' con 'voice_id' o 'voice_name' por idioma")

    langs = tts.get("languages")
    if not isinstance(langs, dict) or not langs:
        raise ConfigError(f"{source}: 'tts.languages' debe definir al menos un idioma")
    for code, entry in langs.items():
        missing = [k for k in _LANG_KEYS if not (isinstance(entry, dict) and isinstance(entry.get(k), str) and entry[k])]
        if missing:
            raise ConfigError(f"{source}: idioma '{code}' sin {', '.join(missing)}")


def load_models(path: str | None = None) -> dict:
    path = path or MODELS_PATH
    if not os.path.exists(path):
        raise ConfigError(f"No existe {path}. Es la fuente de modelos del lector (ver GUIDE.md).")
    cfg = _read(path)
    source = path

    local = os.getenv("READER_MODELS_LOCAL") or os.path.join(os.path.dirname(path), LOCAL_NAME)
    if os.path.exists(local):
        _merge(cfg, _read(local))
        source = f"{path} + {local}"

    _validate(cfg, source)
    return cfg
