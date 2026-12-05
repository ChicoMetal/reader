"""llm_clean.py: Preparación y locución natural de texto con LLM local (Ollama / Qwen).

Optimiza textos técnicos y prose general para síntesis de voz (TTS Kokoro):
1. RITMO Y PAUSAS: Reestructura oraciones largas, elimina ruido visual (markdown, URLs,
   viñetas), y añade comas/puntos estratégicos para que la voz respire con cadencia humana.
2. BILINGÜE (ES / EN): Detecta automáticamente si el texto está en inglés o español
   (o respeta el parámetro `lang`), aplicando las reglas de locución correspondientes:
   - En inglés: locución fluida con pausas naturales, siglas habladas (A-W-S, C-I C-D)
     y comandos orales (git add dot).
   - En español: prosodia natural en español + adaptación fonética de términos técnicos
     y comandos en inglés (staging area -> esteiying eria, git add . -> guit ad punto).
3. VELOCIDAD: Desactiva tokens de 'thinking' de Qwen 3.5 para inferencia rápida.
4. STREAMING: Emite oración por oración para que el motor de voz empiece a sonar de inmediato.
5. FALLBACK: Si Ollama no está disponible, cae de inmediato en normalize.py sin errores.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Iterator, Optional

import requests

from model_config import load_models
from normalize import Segment, _detect_base, prepare_iter

# Modelo y URL de Ollama: se definen en models.json; las variables de entorno tienen prioridad.
_LLM = load_models()["llm"]
OLLAMA_URL = os.getenv("OLLAMA_URL", os.getenv("OLLAMA_HOST", _LLM["url"]))
MODEL_NAME = os.getenv("LLM_MODEL", os.getenv("OLLAMA_MODEL", _LLM["model"]))
DEFAULT_TIMEOUT = 25  # segundos

# ----------------------------------------------------------------------------
# System Prompts enfocados en prosodia, ritmo y pausas naturales
# ----------------------------------------------------------------------------
SYSTEM_PROMPT_EN = """You are a professional voice narrator and speech editor for an English Text-To-Speech (TTS) synthesizer.
Your PRIMARY GOAL is to transform written text into natural, fluent, and well-paced spoken English with optimal cadence, rhythm, and breathing pauses.

GUIDELINES:
1. NATURAL RHYTHM & BREATHING PAUSES (PRIMARY GOAL):
   - Written text is visual; speech is auditory. Rewrite the text to sound effortless, engaging, and human when spoken aloud.
   - Insert strategic commas (,) and periods (.) where a professional voice actor naturally pauses to breathe and modulates pitch.
   - Break long, dense, or run-on sentences into shorter, clear spoken statements.
   - Convert bullet points, numbered lists, and steps into smooth spoken sequences (e.g. "First,...", "Next,...", "Finally,...").
   - Frame parenthetical remarks with commas or em-dashes so the speech flows without abrupt stops.

2. SPOKEN CODE & TECHNICAL CLARITY:
   - Read commands and code as a developer speaks:
     * 'git add .' -> 'git add dot', 'git commit -m' -> 'git commit with message', 'git push' -> 'git push'
     * 'AWS' -> 'A-W-S', 'API' -> 'A-P-I', 'CI/CD' -> 'C-I C-D', 'JSON' -> 'J-son', 'SQL' -> 'S-Q-L' or 'sequel'
   - Split camelCase and snake_case into individual spoken words (e.g. userProfile -> 'user profile').

3. CLEANUP & FIDELITY:
   - Remove visual markdown symbols (#, *, `, >, table bars) and expand operators (&& -> 'and', == -> 'equals', != -> 'does not equal').
   - Keep the exact meaning, technical facts, and core message intact. Do not summarize or invent details.

4. OUTPUT:
   - Output ONLY the final spoken text ready to be read aloud. No introductory remarks, explanations, or quotes."""

SYSTEM_PROMPT_ES = """You are a professional voice narrator and speech editor for a Spanish Text-To-Speech (TTS Kokoro) synthesizer.
Your PRIMARY GOAL is to transform written text into natural, fluent, and well-paced spoken Spanish with optimal cadence, rhythm, and breathing pauses.

GUIDELINES:
1. NATURAL RHYTHM & BREATHING PAUSES (PRIMARY GOAL):
   - Written text is visual; speech is auditory. Rewrite the text to sound effortless, engaging, and human when spoken aloud.
   - Insert strategic commas (,) and periods (.) where a professional voice actor naturally pauses to breathe and modulates pitch.
   - Break long, dense, or run-on sentences into shorter, clear spoken statements.
   - Convert bullet points, numbered lists, and steps into smooth conversational transitions (e.g. "En primer lugar,...", "Luego,...", "Por último,...").
   - When an English term appears in parentheses after a Spanish term, e.g. 'área de preparación (staging area)', integrate it naturally: 'área de preparación, o esteiying eria,'.

2. PHONETIC RESPELLING FOR ENGLISH TECHNICAL WORDS IN SPANISH:
   - The Spanish TTS voice mispronounces English words literally. You MUST rewrite English terms, commands, and acronyms using Spanish phonetic spelling so they sound natural when read by a Spanish voice:
     * 'staging area' -> 'esteiying eria', 'staging' -> 'esteiyin'
     * 'pull request' / 'PR' -> 'pul request'
     * 'deploy' / 'deployment' -> 'diploy' / 'diploiment'
     * 'feature branch' / 'branch' -> 'ficher branch' / 'branch'
     * 'backend' / 'frontend' -> 'bakend' / 'front-end'
     * 'middleware' -> 'midelwer', 'framework' -> 'freimwork', 'pipeline' -> 'paiplain'
     * 'browser' -> 'brauser', 'bug' -> 'bag', 'hook' -> 'juk', 'bucket' -> 'baket', 'endpoint' -> 'end-point'
     * 'commit' -> 'comit', 'merge' -> 'merch'
     * 'AWS' -> 'ei dabliu es', 'API' -> 'a-pe-i', 'CLI' -> 'se-ele-i', 'JSON' -> 'yeison', 'SQL' -> 'ese-cu-ele' (o 'si-cuel'), 'CI/CD' -> 'si-ai si-di', 'S3' -> 'ese tres'
     * 'git clone' -> 'guit clon', 'git add .' -> 'guit ad punto', 'git commit' -> 'guit comit', 'git push' -> 'guit push'
     * 'npm install' -> 'en-pi-em instal', 'npm run dev' -> 'en-pi-em ran dev'
   - Preserve all words that are already in Spanish exactly as they are. Never replace Spanish words like 'comando', 'código', 'archivos', 'cambios'.

3. CLEANUP & FIDELITY:
   - Remove visual markdown symbols (#, *, `, >, table bars) and expand operators (&& -> 'y', == -> 'es igual a', != -> 'diferente de').
   - Keep the exact meaning, technical facts, and core message intact. Do not summarize, complete unfinished thoughts, or invent details.

4. OUTPUT:
   - Output ONLY the final spoken text ready to be read aloud. No introductory remarks, explanations, or quotes."""


def get_system_prompt(lang: str = "auto", text: str = "") -> tuple[str, str]:
    """Determina el idioma objetivo y devuelve (idioma_resuelto, prompt_del_sistema)."""
    resolved_lang = lang if lang not in (None, "", "auto") else _detect_base(text, "es")
    prompt = SYSTEM_PROMPT_EN if resolved_lang == "en" else SYSTEM_PROMPT_ES
    return resolved_lang, prompt


def is_available(url: str = OLLAMA_URL, model: str = MODEL_NAME) -> bool:
    """Verifica si Ollama está en ejecución y el modelo está disponible."""
    try:
        resp = requests.get(f"{url.rstrip('/')}/api/tags", timeout=1.5)
        if resp.status_code != 200:
            return False
        models = [m.get("name", "") for m in resp.json().get("models", [])]
        return any(model in m or m.startswith(model.split(":")[0]) for m in models)
    except Exception:
        return False


def clean_text(
    text: str,
    lang: str = "auto",
    model: str = MODEL_NAME,
    url: str = OLLAMA_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Reescribe un texto completo optimizando prosodia, pausas y pronunciación.
    
    Detecta automáticamente el idioma si lang='auto' (o usa 'es' / 'en').
    Si Ollama falla o no responde, devuelve el texto original como fallback.
    """
    clean_in = text.strip()
    if not clean_in:
        return ""

    resolved_lang, system_prompt = get_system_prompt(lang, clean_in)
    user_prompt = f"Source text to rewrite:\n{clean_in}\n\nRewritten speech text:"

    try:
        resp = requests.post(
            f"{url.rstrip('/')}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": False,
                "think": False,  # Desactiva tokens de razonamiento para máxima velocidad
                "options": {
                    "temperature": 0.1,
                },
            },
            timeout=timeout,
        )
        if resp.status_code == 200:
            content = resp.json().get("message", {}).get("content", "").strip()
            if content:
                return content
    except Exception as e:
        print(f"[llm_clean] Advertencia: Error comunicando con LLM ({e}). Usando texto original.", file=sys.stderr)

    return clean_in


def clean_stream(
    text: str,
    lang: str = "auto",
    model: str = MODEL_NAME,
    url: str = OLLAMA_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> Iterator[str]:
    """Genera oraciones con cadencia y pausas naturales en streaming conforme el LLM las produce.
    
    Emite cada oración al encontrar un delimitador (. ! ? \n), permitiendo que Kokoro
    comience a reproducir audio sin esperar a que el texto entero sea procesado.
    """
    clean_in = text.strip()
    if not clean_in:
        return

    resolved_lang, system_prompt = get_system_prompt(lang, clean_in)
    user_prompt = f"Source text to rewrite:\n{clean_in}\n\nRewritten speech text:"
    delimiters = [". ", "! ", "? ", ".\n", "!\n", "?\n", "\n\n"]

    try:
        resp = requests.post(
            f"{url.rstrip('/')}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": True,
                "think": False,
                "options": {
                    "temperature": 0.1,
                },
            },
            stream=True,
            timeout=timeout,
        )

        if resp.status_code != 200:
            print(f"[llm_clean] Ollama respondió con código {resp.status_code}. Fallback directo.", file=sys.stderr)
            yield clean_in
            return

        buffer = ""
        for line in resp.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            delta = chunk.get("message", {}).get("content", "")
            if not delta:
                continue
            buffer += delta

            # Extraer oraciones completas del búfer acumulado
            while True:
                best_match = None
                for delim in delimiters:
                    idx = buffer.find(delim)
                    if idx != -1:
                        if best_match is None or idx < best_match[0]:
                            best_match = (idx, len(delim))

                if best_match:
                    pos, dlen = best_match
                    sent = buffer[:pos + 1].strip()
                    buffer = buffer[pos + dlen:].lstrip()
                    if sent:
                        yield sent
                else:
                    break

        # Emitir el remanente del búfer
        remaining = buffer.strip()
        if remaining:
            yield remaining

    except Exception as e:
        print(f"[llm_clean] Error durante streaming ({e}). Fallback.", file=sys.stderr)
        yield clean_in


def prepare_iter_llm(
    text: str,
    lang: str = "auto",
    default: str = "es",
    model: str = MODEL_NAME,
    url: str = OLLAMA_URL,
) -> Iterator[Segment]:
    """Prepara segmentos de audio para Kokoro usando el LLM en streaming.
    
    1. Detecta automáticamente el idioma base ('es' o 'en') para seleccionar el
       editor de voz y fonética adecuado.
    2. Envía el texto a Ollama para optimizar prosodia, cadencia y pausas en streaming.
    3. Cada oración producida se pasa de inmediato al segmentador y calculador de pausas
       de normalize.py, enrutando a la voz adecuada en Kokoro (af_heart para inglés, ef_dora para español).
    4. Si Ollama no está disponible o falla, cae automáticamente en prepare_iter clásico.
    """
    clean_in = text.strip()
    if not clean_in:
        return

    # Si Ollama no está listo, hacemos fallback inmediato sin latencia
    if not is_available(url, model):
        print(f"[llm_clean] Ollama ({model}) no disponible en {url}. Usando modo estándar.", file=sys.stderr)
        yield from prepare_iter(text, lang, default)
        return

    resolved_lang = lang if lang not in (None, "", "auto") else _detect_base(clean_in, default)
    try:
        for sentence in clean_stream(clean_in, lang=resolved_lang, model=model, url=url):
            if not sentence.strip():
                continue
            # Normalizar cada oración con las reglas de segmentación y pausas de normalize.py
            yield from prepare_iter(sentence, resolved_lang, default)
    except Exception as e:
        print(f"[llm_clean] Fallo en prepare_iter_llm ({e}). Usando fallback estándar.", file=sys.stderr)
        yield from prepare_iter(text, lang, default)


def prepare_llm(
    text: str,
    lang: str = "auto",
    default: str = "es",
    model: str = MODEL_NAME,
    url: str = OLLAMA_URL,
) -> list[Segment]:
    """Versión no-generador de prepare_iter_llm."""
    return list(prepare_iter_llm(text, lang, default, model, url))


# ----------------------------------------------------------------------------
# CLI de prueba rápida
# ----------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    import time

    ap = argparse.ArgumentParser(description="Limpieza y locución natural de texto con LLM para TTS")
    ap.add_argument("text", nargs="*", help="Texto a adaptar (o pasa por stdin)")
    ap.add_argument("--model", default=MODEL_NAME, help="Modelo en Ollama (ej: qwen3.5:4b)")
    ap.add_argument("--url", default=OLLAMA_URL, help="URL de Ollama")
    ap.add_argument("--lang", default="auto", choices=["auto", "es", "en"], help="Idioma objetivo (auto, es, en)")
    ap.add_argument("--stream", action="store_true", help="Probar modo streaming oración por oración")
    ap.add_argument("--check", action="store_true", help="Verificar disponibilidad del modelo y salir")
    args = ap.parse_args()

    if args.check:
        ok = is_available(args.url, args.model)
        status = "DISPONIBLE" if ok else "NO DISPONIBLE (¿ejecutaste 'ollama serve'?)"
        print(f"Ollama en {args.url} con modelo '{args.model}': {status}")
        sys.exit(0 if ok else 1)

    raw_text = " ".join(args.text) if args.text else sys.stdin.read().strip()
    if not raw_text:
        print("Uso: python llm_clean.py 'Texto de prueba...' o pasa texto por stdin.", file=sys.stderr)
        sys.exit(1)

    resolved, _ = get_system_prompt(args.lang, raw_text)
    print(f"--- Adaptando texto con LLM ({args.model} | idioma detectado: {resolved.upper()}) ---")
    t0 = time.time()
    if args.stream:
        for idx, sentence in enumerate(clean_stream(raw_text, lang=args.lang, model=args.model, url=args.url), 1):
            elapsed = time.time() - t0
            print(f"[{elapsed:.2f}s | Oración {idx}]: {sentence}")
    else:
        result = clean_text(raw_text, lang=args.lang, model=args.model, url=args.url)
        elapsed = time.time() - t0
        print(f"[{elapsed:.2f}s] Resultado:\n{result}")
