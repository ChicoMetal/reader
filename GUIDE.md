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

## 3. Atajos de Hammerspoon (`extra/init.lua`)
- `Ctrl + Alt + S`: Lectura estándar rápida (detección automática de idioma y normalización por regex).
- `Ctrl + Alt + L`: **Lectura avanzada con LLM (Qwen3.5)**. Ideal para código, comandos (`git add`, `docker`, `npm`), acrónimos en inglés (`AWS`, `JSON`, `API`, `SQL`, `CI/CD`) y términos técnicos.
- `Ctrl + Alt + E`: Forzar lectura en inglés.
- `Ctrl + Alt + D`: Forzar lectura en español.
- `Ctrl + Alt + P`: Pausar / reanudar lectura.
- `Ctrl + Alt + Shift + S`: Detener lectura.
- `Ctrl + Alt + Up / Down / 0`: Ajustar velocidad (más rápido / más lento / 1.0x).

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
