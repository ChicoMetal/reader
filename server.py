# server.py
import re, threading, queue
import numpy as np, sounddevice as sd
from fastapi import FastAPI, Request
from reader import get_engine, pause_for, SR, detect

class Player:
    def __init__(self):
        self.gen = 0                              # "generación": invalida lecturas anteriores
        self.q = queue.Queue(maxsize=3)           # prefetch de 3 oraciones
        self.playing = threading.Event(); self.playing.set()
        self.stream = sd.OutputStream(samplerate=SR, channels=1, dtype='float32')
        self.stream.start()
        self.speed = 1.0
        threading.Thread(target=self._consume, daemon=True).start()

    def speak(self, text, lang, voice, speed):
        self.stop()
        gen = self.gen
        threading.Thread(target=self._produce, args=(gen, text, lang, voice, speed),
                         daemon=True).start()

    def stop(self):
        self.gen += 1
        self.playing.set()
        while True:
            try: self.q.get_nowait()
            except queue.Empty: break

    def toggle(self):
        self.playing.clear() if self.playing.is_set() else self.playing.set()

    def _put(self, gen, audio):
        while gen == self.gen:
            try:
                self.q.put((gen, audio), timeout=0.1); return True
            except queue.Full:
                pass
        return False

    def _produce(self, gen, text, lang, voice, speed):
        paragraphs = [p for p in re.split(r'\n\s*\n', text) if p.strip()]
        cur = None if lang == 'auto' else lang
        for p in paragraphs:
            if lang == 'auto' and (cur is None or len(p.split()) >= 20):
                cur = detect(p, default=cur or 'es')
            pipe, seg, default_voice = get_engine(cur)
            v = voice if (voice and lang != 'auto') else default_voice
            sentences = seg.segment(p)
            for i, s in enumerate(sentences):
                sp = speed if speed is not None else self.speed
                if gen != self.gen: return
                parts = [np.asarray(a).astype(np.float32)
                         for _, _, a in pipe(s, voice=v, speed=sp)]
                if not parts: continue
                gap = np.zeros(int(SR * pause_for(s, i == len(sentences) - 1)), dtype=np.float32)
                if not self._put(gen, np.concatenate(parts + [gap])): return

    def _consume(self):
        block = SR // 10                          # bloques de 100 ms: pausa/stop responden rápido
        while True:
            gen, audio = self.q.get()
            for i in range(0, len(audio), block):
                if gen != self.gen: break
                self.playing.wait()
                self.stream.write(audio[i:i + block].reshape(-1, 1))

app = FastAPI()
player = Player()
get_engine('es')                                  # precarga el modelo al arrancar

@app.post("/read")
async def read(request: Request, lang: str = "auto", voice: str | None = None, speed: float | None = None):
    text = (await request.body()).decode("utf-8", "ignore").strip()
    if text:
        player.speak(text, lang, voice, speed)
    return {"chars": len(text)}

@app.post("/stop")
def stop():
    player.stop(); return {"ok": True}

@app.post("/toggle")
def toggle():
    player.toggle(); return {"ok": True}

@app.post("/speed")
def set_speed(delta: float | None = None, value: float | None = None):
    if value is not None:
        player.speed = value
    elif delta is not None:
        player.speed += delta
    player.speed = round(min(2.0, max(0.5, player.speed)), 2)
    return {"speed": player.speed}