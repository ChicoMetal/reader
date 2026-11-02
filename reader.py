# reader.py
import queue, threading, re, subprocess
import numpy as np, sounddevice as sd, pysbd
from kokoro import KPipeline
from lingua import Language, LanguageDetectorBuilder

LANGS = {
    # clave: (lang_code de Kokoro, idioma de pysbd, voz por defecto)
    'es': ('e', 'es', 'ef_dora'),
    'en': ('a', 'en', 'af_heart'),
    'fr': ('f', 'fr', 'ff_siwis'),
    'it': ('i', 'it', 'if_sara'),
    'pt': ('p', 'en', 'pf_dora'),   # pysbd no tiene pt; 'en' sirve como aproximación
}

_pipes, _segs = {}, {}
_detector = LanguageDetectorBuilder.from_languages(
    Language.SPANISH, Language.ENGLISH, Language.FRENCH,
    Language.ITALIAN, Language.PORTUGUESE
).build()
_ISO = {
    Language.SPANISH: 'es', Language.ENGLISH: 'en', Language.FRENCH: 'fr',
    Language.ITALIAN: 'it', Language.PORTUGUESE: 'pt',
}

SR = 24000
pipe = KPipeline(lang_code='e')          # 'e' = español
seg = pysbd.Segmenter(language='es', clean=False)

audio_q: queue.Queue = queue.Queue(maxsize=3)   # prefetch de 3 oraciones
stop_flag = threading.Event()

def get_engine(lang: str):
    kcode, scode, voice = LANGS[lang]
    if lang not in _pipes:
        _pipes[lang] = KPipeline(lang_code=kcode)
        _segs[lang] = pysbd.Segmenter(language=scode, clean=False)
    return _pipes[lang], _segs[lang], voice

def detect(text: str, default: str = 'es') -> str:
    lang = _detector.detect_language_of(text)
    return _ISO.get(lang, default)

def pause_for(sentence: str, end_of_paragraph: bool) -> float:
    if end_of_paragraph: return 0.7
    if sentence.rstrip().endswith(('?', '!')): return 0.4
    return 0.3

def producer(text: str, lang='es', voice=None, speed=1.0):
    pipe, seg, default_voice = get_engine(lang)
    voice = voice or default_voice
    paragraphs = [p for p in re.split(r'\n\s*\n', text) if p.strip()]
    for p in paragraphs:
        sentences = seg.segment(p)
        for i, s in enumerate(sentences):
            if stop_flag.is_set(): return
            chunks = [a for _, _, a in pipe(s, voice=voice, speed=speed)]
            if not chunks: continue
            audio = np.concatenate([np.asarray(c) for c in chunks])
            gap = pause_for(s, i == len(sentences) - 1)
            silence = np.zeros(int(SR * gap), dtype=np.float32)
            audio_q.put(np.concatenate([audio, silence]))
    audio_q.put(None)

def consumer():
    with sd.OutputStream(samplerate=SR, channels=1, dtype='float32') as out:
        while not stop_flag.is_set():
            chunk = audio_q.get()
            if chunk is None: break
            out.write(chunk.reshape(-1, 1))

def read(text: str, lang='es', voice=None, speed=1.0):
    stop_flag.clear()
    threading.Thread(target=producer, args=(text, lang, voice, speed), daemon=True).start()
    consumer()

def selected_text() -> str:
    # Simula Cmd+C y lee el portapapeles
    subprocess.run(['osascript', '-e',
        'tell application "System Events" to keystroke "c" using command down'])
    return subprocess.run(['pbpaste'], capture_output=True, text=True).stdout

if __name__ == '__main__':
    import sys, time, argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('text', nargs='*')
    ap.add_argument('--lang', default='es', choices=LANGS.keys())
    ap.add_argument('--voice')
    ap.add_argument('--speed', type=float, default=1.0)
    ap.add_argument('--selection', action='store_true')
    ap.add_argument('--llm', action='store_true', help='Usar LLM local para adaptar términos técnicos y comandos')
    a = ap.parse_args()

    if a.selection:
        time.sleep(3); text = selected_text()
    elif a.text:
        text = ' '.join(a.text)
    else:
        text = sys.stdin.read()

    if a.llm:
        from llm_clean import clean_text
        text = clean_text(text, a.lang)

    read(text, a.lang, a.voice, a.speed)