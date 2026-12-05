# server.py: daemon TTS local (Kokoro) con normalización de texto
#
#   uvicorn server:app --host 127.0.0.1 --port 8765
#
# Requiere en la misma carpeta: reader.py (get_engine, SR), normalize.py y
# pronunciacion.json.
import os
import queue
import threading
import traceback
from dataclasses import asdict

import numpy as np
import sounddevice as sd
from fastapi import FastAPI, Request

from elevenlabs_tts import ElevenLabs, ElevenLabsError
from html_text import html_to_text
from model_config import load_models
from normalize import prepare, prepare_iter
from reader import SR, get_engine

PROVIDER = load_models()["tts"].get("provider", "kokoro")   # 'kokoro' | 'elevenlabs'

# Log del texto que llega y de cómo queda tras la limpieza (READER_LOG_TEXT=0 lo desactiva).
LOG_TEXT = os.getenv("READER_LOG_TEXT", "1") != "0"
LAST_READ = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "last_read.txt")


def log_input(text: str, **info) -> None:
    """Muestra el texto EXACTO recibido (repr: \\n, \\r, \\xa0 visibles) y lo guarda para reproducirlo."""
    if not LOG_TEXT:
        return
    lines = text.split("\n")
    print(f"\n[read] {len(text)} caracteres, {len(lines)} líneas | "
          f"\\n={text.count(chr(10))} \\r={text.count(chr(13))} nbsp={text.count(chr(160))} | "
          + " ".join(f"{k}={v}" for k, v in info.items()))
    for i, ln in enumerate(lines[:40], 1):
        print(f"[read] {i:>2}: {ln[:160]!r}{' …' if len(ln) > 160 else ''}")
    if len(lines) > 40:
        print(f"[read] … {len(lines) - 40} líneas más")
    os.makedirs(os.path.dirname(LAST_READ), exist_ok=True)
    with open(LAST_READ, "w", encoding="utf-8", newline="") as f:     # newline="": conserva \r tal cual
        f.write(text)
    print(f"[read] texto guardado en {LAST_READ}  (reproducir: python normalize.py --lang auto < .cache/last_read.txt)")
_eleven = None


def get_eleven() -> ElevenLabs:
    """Cliente ElevenLabs perezoso: Kokoro no necesita clave ni red."""
    global _eleven
    if _eleven is None:
        _eleven = ElevenLabs()
    return _eleven

try:
    from llm_clean import prepare_iter_llm, clean_text, is_available as is_llm_available
    HAS_LLM = True
except ImportError:
    HAS_LLM = False


class Player:
    def __init__(self):
        self.gen = 0                              # "generación": invalida lecturas anteriores
        self.speed = 1.0                          # velocidad global (se cambia con /speed)
        self.q = queue.Queue(maxsize=3)           # prefetch de 3 segmentos
        self.playing = threading.Event()
        self.playing.set()
        self.stream = sd.OutputStream(samplerate=SR, channels=1, dtype="float32")
        self.stream.start()
        threading.Thread(target=self._consume, daemon=True).start()

    def speak(self, text, lang, voice, speed, use_llm: bool = False, provider: str | None = None):
        self.stop()
        gen = self.gen
        threading.Thread(target=self._produce, args=(gen, text, lang, voice, speed, use_llm, provider),
                         daemon=True).start()

    def stop(self):
        self.gen += 1
        self.playing.set()
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def toggle(self):
        self.playing.clear() if self.playing.is_set() else self.playing.set()

    def _put(self, gen, audio):
        while gen == self.gen:
            try:
                self.q.put((gen, audio), timeout=0.1)
                return True
            except queue.Full:
                pass
        return False

    def _produce(self, gen, text, lang, voice, speed, use_llm: bool = False, provider: str | None = None):
        use_eleven = (provider or PROVIDER) == "elevenlabs"
        spent = 0                                  # caracteres facturados en esta lectura
        try:
            # Si use_llm está activo y disponible, usamos prepare_iter_llm (con streaming y fallback)
            segments = (
                prepare_iter_llm(text, lang)
                if (use_llm and HAS_LLM)
                else prepare_iter(text, lang)
            )
            for seg in segments:
                if gen != self.gen:
                    return
                if LOG_TEXT:
                    print(f"[seg ] [{seg.lang}] pausa={seg.pause} vel={seg.speed} {seg.text[:120]!r}")
                base = speed if speed is not None else self.speed
                if use_eleven:
                    el = get_eleven()
                    audio, billed = el.synth(seg.text, speed=base * seg.speed, budget=el.max_chars - spent, lang=seg.lang)
                    spent += billed
                    parts = [audio]
                else:
                    pipe, _, default_voice = get_engine(seg.lang)
                    v = voice if (voice and lang != "auto") else default_voice
                    sp = round(min(2.0, max(0.5, base * seg.speed)), 2)
                    parts = [np.asarray(a).astype(np.float32)
                             for _, _, a in pipe(seg.text, voice=v, speed=sp)]
                if not parts:
                    continue
                gap = np.zeros(int(SR * seg.pause), dtype=np.float32)
                if not self._put(gen, np.concatenate(parts + [gap])):
                    return
        except ElevenLabsError as e:
            print(f"[elevenlabs] {e}")
        except Exception:
            traceback.print_exc()

    def _consume(self):
        block = SR // 10                          # bloques de 100 ms: pausa/stop responden rápido
        while True:
            gen, audio = self.q.get()
            for i in range(0, len(audio), block):
                if gen != self.gen:
                    break
                self.playing.wait()
                self.stream.write(audio[i:i + block].reshape(-1, 1))


app = FastAPI()
player = Player()

# Precarga: modelo de voz y normalizador (lingua carga sus modelos al importar)
get_engine("es")
prepare("Hola, esto es una prueba de calentamiento.")


@app.post("/read")
async def read(request: Request, lang: str = "auto", voice: str | None = None,
               speed: float | None = None, llm: bool = False, provider: str | None = None):
    raw = (await request.body()).decode("utf-8", "ignore")
    text = raw.strip()
    if text:
        log_input(raw, lang=lang, llm=llm, provider=provider or PROVIDER)
        player.speak(text, lang, voice, speed, use_llm=llm, provider=provider)
    return {"chars": len(text), "llm": llm, "provider": provider or PROVIDER}


MAX_HTML = 2_000_000                           # caracteres; más se recorta (el parser tolera HTML cortado)
LAST_HTML = os.path.join(os.path.dirname(LAST_READ), "last_read.html")


@app.post("/read_html")
async def read_html(request: Request, lang: str = "auto", voice: str | None = None,
                    speed: float | None = None, llm: bool = False, provider: str | None = None):
    """Como /read, pero el cuerpo es el HTML del portapapeles: se convierte conservando la estructura."""
    html = (await request.body()).decode("utf-8", "ignore")[:MAX_HTML]
    text = html_to_text(html)
    if LOG_TEXT:
        os.makedirs(os.path.dirname(LAST_HTML), exist_ok=True)
        with open(LAST_HTML, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"\n[html] {len(html)} caracteres de HTML -> {len(text)} de texto "
              f"(HTML guardado en {LAST_HTML})")
        print(f"[html] inicio: {html[:300]!r}")
    if text:
        log_input(text, lang=lang, llm=llm, provider=provider or PROVIDER, fuente="html")
        player.speak(text, lang, voice, speed, use_llm=llm, provider=provider)
    return {"chars": len(text), "html_chars": len(html), "llm": llm, "provider": provider or PROVIDER}


@app.post("/read_llm")
async def read_llm(request: Request, lang: str = "auto", voice: str | None = None,
                   speed: float | None = None):
    raw = (await request.body()).decode("utf-8", "ignore")
    text = raw.strip()
    if text:
        log_input(raw, lang=lang, llm=True, provider=PROVIDER)
        player.speak(text, lang, voice, speed, use_llm=True)
    return {"chars": len(text), "llm": True}


@app.post("/llm_clean")
async def llm_clean_preview(request: Request, lang: str = "auto"):
    """Devuelve el texto reescrito por el LLM sin reproducir audio."""
    text = (await request.body()).decode("utf-8", "ignore").strip()
    if not HAS_LLM:
        return {"error": "Módulo llm_clean no disponible"}
    return {"original": text, "cleaned": clean_text(text, lang)}


@app.get("/llm_status")
def llm_status():
    """Comprueba si el servidor local de LLM está disponible."""
    available = is_llm_available() if HAS_LLM else False
    return {"available": available}


@app.post("/stop")
def stop():
    player.stop()
    return {"ok": True}


@app.post("/toggle")
def toggle():
    player.toggle()
    return {"ok": True}


@app.post("/speed")
def set_speed(delta: float | None = None, value: float | None = None):
    if value is not None:
        player.speed = value
    elif delta is not None:
        player.speed += delta
    player.speed = round(min(2.0, max(0.5, player.speed)), 2)
    return {"speed": player.speed}


@app.post("/normalize")
async def normalize_preview(request: Request, lang: str = "auto"):
    """Muestra cómo se segmentaría y normalizaría un texto, sin reproducir audio."""
    text = (await request.body()).decode("utf-8", "ignore")
    return [asdict(s) for s in prepare(text, lang)]