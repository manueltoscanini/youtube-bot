# `viral_intel` — Radar y desmontaje viral por nicho para `youtube-bot`

Módulo liviano (Python estándar + `ffmpeg` + `yt-dlp` + OpenRouter o Azure OpenAI) organizado en **3 carpetas independientes por nicho**, cada una con sus propios competidores, historial de videos ya vistos (`seen.json`), radar, desmontajes e ideas.

## Estructura por nicho

```text
viral_intel/niches/
├── cosmobite/     # sources.json, seen.json, radar.json, analyses/, ideas/
├── mythosbite/    # sources.json, seen.json, radar.json, analyses/, ideas/
└── cryptobite/    # sources.json, seen.json, radar.json, analyses/, ideas/
```

## Flujo diario recomendado (lote de 3 virales -> 6 ideas)

```powershell
# Escanear competidores del nicho (gratis, sin gastar IA)
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel radar --channel cosmobite

# Lote diario completo: radar -> desmonta top 3 virales nuevos -> saca 6 ideas frescas
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel pipeline --channel cosmobite --top 3 --ideas 6

# Desmontar un Reel / Short / TikTok puntual
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel analyze "https://www.youtube.com/shorts/..." --channel cosmobite

# Con visión de frames (modelo multimodal en OpenRouter o Azure OpenAI)
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel analyze "https://www.instagram.com/p/..." --channel cosmobite --vision --audio --model google/gemini-2.5-flash

# Generar ideas desde desmontajes guardados y renderizar la #1 en local (sin subir)
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel ideate viral_intel/niches/cosmobite/analyses/<archivo>.json --channel cosmobite --count 6 --render
```

## Variables en `.env`

- **OpenRouter (por defecto):** `OPENROUTER_API_KEY` (opcional: `VIRAL_INTEL_MODELS`)
- **Azure OpenAI / Azure AI Foundry (recomendado con Azure for Students):**
  - `AZURE_OPENAI_ENDPOINT=https://<tu-recurso>.openai.azure.com`
  - `AZURE_OPENAI_API_KEY=...`
  - `AZURE_OPENAI_DEPLOYMENT=gpt-4o-mini`
- **Transcripción extra opcional (Reels/TikTok sin subtítulos):** `GROQ_API_KEY` o `OPENAI_API_KEY`
