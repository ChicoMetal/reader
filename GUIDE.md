# Guía del Lector TTS Local (Kokoro + Qwen LLM)

## 1. Instalación y Requisitos
- Crear y activar el entorno virtual e instalar dependencias:
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  pip install -r requirements.txt
  ```
- Dependencias de audio del sistema (si aplica):
  - macOS: habitualmente no requiere extras gracias a los wheels de `sounddevice`. Si compilas desde fuente: `brew install portaudio`.
  - Linux (Ubuntu/Debian): `sudo apt update && sudo apt install -y portaudio19-dev libasound2-plugins espeak-ng`
- Servidor Ollama ejecutándose con el modelo `qwen3.6:35b-a3b`:
  ```bash
  ollama serve
  ollama run qwen3.6:35b-a3b
  ```
  *(Verifica con `python llm_clean.py --check`)*

## 2. Iniciar el Servidor TTS
```bash
uvicorn server:app --host 127.0.0.1 --port 8765
```

## 2b. Configurar modelos (`models.json`)
Los modelos no están fijados en el código: se definen en `models.json` (junto a `server.py`).
- **`llm`**: `url` y `model` de Ollama (nombre exacto de `ollama list`). Las variables `LLM_MODEL` / `OLLAMA_MODEL` y `OLLAMA_URL` / `OLLAMA_HOST` siguen teniendo prioridad sobre el archivo.
- **`tts.languages`**: por idioma, el código de Kokoro (`kokoro_lang`), la voz por defecto (`voice`), el idioma del detector de `lingua` (`detector`) y el del segmentador de `pysbd` (`segmenter`).
- Para cambiar de voz o de modelo, edita el archivo y **reinicia el servidor**. Si el archivo falta o es inválido, el arranque falla con un mensaje claro.
- **Cambios por máquina (sin commit):** copia `models.local-example.json` a `models.local.json` (`cp models.local-example.json models.local.json`) y deja solo lo que cambia en esa máquina. Está en `.gitignore` y se mezcla encima del base, así que no hace falta repetir lo que ya está en `models.json`. Ejemplo:
  ```json
  { "llm": { "model": "qwen3.5:4b" },
    "tts": { "languages": { "es": { "voice": "em_alex" } } } }
  ```
  Orden de prioridad: variables de entorno > `models.local.json` > `models.json`.
- `READER_MODELS=/ruta/otro.json` usa otro archivo base; `READER_MODELS_LOCAL=/ruta/local.json` otro archivo local.
- Añadir un idioma aquí lo habilita en `reader.py`; para el servidor, `normalize.py` también necesita sus reglas (números, fechas, etc.) para ese idioma.

## 2c. Probar ElevenLabs (opcional, gasta créditos)
Kokoro sigue siendo el motor por defecto. ElevenLabs (modelo Flash v2.5) se activa solo cuando lo pides.
1. **Clave API**: `cp .env.example .env` y completa `ELEVENLABS_API_KEY=` (`.env` está en `.gitignore`; conviene `chmod 600 .env`). También sirve `export ELEVENLABS_API_KEY=...`, que tiene prioridad sobre `.env`.
2. **Voces** (una por idioma): `models.json` → `tts.elevenlabs.voices` (`es`: `Charly`, `en`: `Jacob - Soft Comfort`; los demás idiomas usan la de `es`). Si una voz tiene `voice_id` **y** `voice_name`, deben coincidir: antes de sintetizar se consulta (gratis) el nombre real del ID y, si no coincide, se aborta sin gastar créditos (en `.env`: `ELEVENLABS_VOICE_EN=<id>` + `ELEVENLABS_VOICE_EN_NAME=<nombre>`). También puedes fijarlas en `.env` (`ELEVENLABS_VOICE_ES=`, `ELEVENLABS_VOICE_EN=`, nombre o `voice_id`; `ELEVENLABS_MODEL_ID=` para el modelo), que tiene prioridad sobre `models.json`/`models.local.json`. Busca una voz en tu cuenta (gratis): `python elevenlabs_tts.py --voices Jacob`. Debe estar en *My Voices*; si no aparece, añádela en la web o pon su `voice_id` en `models.local.json`. En el plan gratuito algunas voces de la librería no se pueden usar por API (error 402).
3. **Prueba mínima** (≈10 caracteres): `python elevenlabs_tts.py --say "Hola mundo"` (en inglés: `--lang en --say "Hello"`).
4. **En el lector**: `Ctrl + Alt + X` lee la selección con ElevenLabs; el resto de atajos siguen con Kokoro, así puedes comparar el mismo texto. Para usarlo siempre: `{ "tts": { "provider": "elevenlabs" } }` en `models.local.json`.
5. **Control de gasto**: `max_chars` (600 por defecto) corta la lectura al llegar al tope; cada frase se guarda en `.cache/elevenlabs/`, así que repetir un texto no gasta créditos. El servidor imprime `[elevenlabs] N caracteres (sesión: M)`. Revisa tu consumo real en el panel de ElevenLabs.
- Nota: `pronunciacion.json` reescribe palabras para Kokoro (p. ej. «guit jab»); ElevenLabs suele pronunciarlas bien sin eso, así que la comparación favorece a Kokoro en ese punto.

## 3. Atajos de Hammerspoon (`extra/init.lua`)
- `Ctrl + Alt + S`: Lectura estándar rápida (detección automática de idioma y normalización por regex).
- `Ctrl + Alt + L`: **Lectura avanzada con LLM (Qwen3.5)**. Ideal para código, comandos (`git add`, `docker`, `npm`), acrónimos en inglés (`AWS`, `JSON`, `API`, `SQL`, `CI/CD`) y términos técnicos.
- `Ctrl + Alt + E`: Forzar lectura en inglés.
- `Ctrl + Alt + D`: Forzar lectura en español.
- `Ctrl + Alt + H`: **Activar/desactivar el formato HTML** (ver abajo). Muestra «Formato HTML: ACTIVADO/desactivado» y se recuerda entre reinicios (por defecto, desactivado).
- `Ctrl + Alt + P`: Pausar / reanudar lectura.
- `Ctrl + Alt + Shift + S`: Detener lectura.
- `Ctrl + Alt + Up / Down / 0`: Ajustar velocidad (más rápido / más lento / 1.0x).

### Formato HTML (estructura de la web)
Con el modo activado (`Ctrl + Alt + H`), el atajo de lectura copia la selección con Cmd+C y envía a `POST /read_html` el **HTML del portapapeles** (si lo hay; si no, el texto normal). El servidor lo convierte (`html_text.py`): `<h1>..<h6>` → título, `<ol>/<ul>` → lista, `<div>/<br>` → salto de línea, `<pre>` → bloque de código; omite script, style y elementos ocultos. Así títulos, números y párrafos conservan su pausa. Ventajas y límites:
- Solo se usa si el navegador pone HTML en el portapapeles (Chrome, Safari y la mayoría lo hacen); el portapapeles anterior se restaura **solo como texto plano**.
- Por seguridad se recortan HTML de más de 2 MB (Hammerspoon ni los envía si pasan de 1,5 MB).
- El registro del servidor muestra `[html]` (tamaño e inicio del HTML) y `[read]`/`[seg ]`; el HTML original queda en `.cache/last_read.html`.
- Tras editar `extra/init.lua`: `cp extra/init.lua ~/.hammerspoon/init.lua` y recarga Hammerspoon.

## 4. Uso por Terminal / CLI

### Probar limpieza con LLM:
```bash
python llm_clean.py "Para subir los cambios a AWS ejecuta git add . y luego git commit"
```

### Probar en streaming (oración por oración):
```bash
python llm_clean.py --stream "Texto largo con términos técnicos..."
```

### Leer texto directamente por terminal usando el LLM:
```bash
python reader.py --llm "Revisa la API en AWS con kubectl"
```
