# youtube-bot — Piloto Automático de YouTube Shorts (Azure + Google Flow)

Repositorio con los **dos pipelines automatizados** que producen, narran, renderizan en vertical (1080×1920) y programan YouTube Shorts en **3 canales** (`@CosmoBite60`, `@MythosBite` y `@CryptoBite60`):

1. **Bot de Azure (Stock e Imágenes + IA de Guion):** corre todos los días en Azure Container Apps Job (`autopilot_daily.py` + `viral_intel/` + `auto_director_pro.py`), elige temas virales, redacta el diálogo y búsquedas visuales con Azure OpenAI (`gpt-5.4-mini`) y arma el video con imágenes/clips stock en cascada + Edge TTS + FFmpeg.
2. **Bot de Google Flow con Playwright + IA (`flow_daily_factory.py` + `flow_hook_bot.py`):** automatiza Google Flow (Veo 3.1 Lite) mediante `gflow-cli` y Playwright sobre sesión local de Chrome para generar escenas iniciales animadas con IA (`cinematic`, `stickman_viral`, `fruit_viral`, `pixar_viral`), ensamblar Shorts completos o sincronizar hooks hacia Azure Blob (`sync-azure`).

![Arquitectura del ciclo diario de youtube-bot](docs/architecture.png)

---

## Diagrama del ciclo

```mermaid
flowchart LR
    CRON["Azure Container Apps Job<br/>09:00 UTC-3 (12:00 UTC)"] --> ORCH["autopilot_daily.py<br/>Orquestador + Reconciliación"]

    subgraph S1["1. Radar de Nicho ($0 IA)"]
        ORCH --> RADAR["viral_intel/radar.py<br/>yt-dlp sobre 23 competidores<br/>Outliers >= 2.5x"]
    end

    subgraph S2["2. Desmontaje e Ideación"]
        RADAR --> EXT["viral_intel/extractor.py<br/>Subtítulos VTT / audio"]
        EXT --> ANA["viral_intel/analyzer.py<br/>Desmontaje Top 3 + hook-formulas"]
        ANA --> IDEA["viral_intel/ideator.py<br/>6 ideas deduplicadas -> Blob"]
    end

    subgraph S3["3. Guion y Storyboard"]
        IDEA --> RENDER["autopilot/render.py<br/>isolated_engine"]
        RENDER --> LLM{"Proveedor LLM"}
        LLM -- "ACTIVO HOY<br/>(120 req/día UTC)" --> AZURE["AzureRouter<br/>Azure OpenAI gpt-5.4-mini"]
        LLM -. "Respaldo si falta Azure<br/>(40 req/día UTC)" .-> OR["FreeRouter<br/>OpenRouter :free"]
        AZURE --> SB["auto_director_pro.py<br/>Hook + 4 frases + 6 queries"]
        OR -.-> SB
    end

    subgraph S4["4. Producción Multimedia"]
        SB --> TTS["Microsoft Edge TTS<br/>Voz neuronal + WordBoundary .ass"]
        SB --> MEDIA["Cascada Visual (6 niveles)<br/>1. Pexels (Playwright)<br/>2. Coverr / NASA<br/>3. Pixabay Video & Foto<br/>4. Wikimedia Art<br/>5-6. Query simple / Local"]
        TTS --> FFMPEG["FFmpeg 1080x1920 @ 30fps<br/>6 escenas + Ken Burns + .ass<br/>+ outro_subscribe_4s.mp4"]
        MEDIA --> FFMPEG
    end

    subgraph S5["5. Publicación y Control"]
        FFMPEG --> BLOB["Azure Blob Storage privado<br/>pending/<job_id>.mp4 + state.json"]
        BLOB --> YT["autopilot/youtube.py<br/>YouTube Data API v3 (OAuth)<br/>09·11·13·15·17·20 hs UTC-3"]
        YT --> TG["Reporte diario Telegram<br/>Alerta si cola <= 42 videos"]
    end
```

---

## ¿Qué API de IA se usa hoy?

| Proveedor | Estado actual | Dónde actúa | Límite de seguridad |
| :--- | :--- | :--- | :--- |
| **Azure OpenAI (`gpt-5.4-mini`)** | **ACTIVO** (por defecto cuando `AZURE_OPENAI_ENDPOINT` y `AZURE_OPENAI_API_KEY` están definidos) | `viral_intel` (desmontaje + ideas) y `AzureRouter` en `autopilot/render.py` (guiones y búsquedas visuales) | 120 solicitudes / día UTC (`AZURE_OPENAI_DAILY_LIMIT`) |
| **OpenRouter (`:free`)** | **RESPALDO** (fallback automático si faltan credenciales de Azure, o en ejecución manual directa de `auto_director_pro.py`) | `FreeRouter` (`baidu/ernie-5.5-flash-preview:free`, `openrouter/free`) | 40 solicitudes / día UTC |

> `autopilot/render.py` usa `isolated_engine` para interceptar las llamadas del motor `auto_director_pro.py` y redirigirlas a **`AzureRouter`** sin modificar el código original del motor manual.

---

## Cómo funciona paso a paso

1. **Reconciliación y priorización (`autopilot_daily.py`, `autopilot/youtube.py`, `autopilot/policy.py`)**
   - Toma un *lease* exclusivo de 60s en Azure Blob Storage (`state.json`) para evitar ejecuciones simultáneas.
   - Escanea la lista de subidas de los 3 canales en YouTube (incluidos privados y programados), reconcilia cualquier subida previa incierta buscando la marca `[autopilot:<job_id>]` y ordena los canales priorizando el que tiene la cola más corta.
2. **Radar de competidores (`viral_intel/radar.py`)**
   - Escanea 23 canales de referencia en los 3 nichos (`viral_intel/niches/*/sources.json`) usando `yt-dlp` sin gastar créditos de IA.
   - Calcula la mediana de vistas de cada creador y detecta *outliers* con rendimiento `>= 2.5x`, filtrando videos ya vistos (`seen_master.json` y `seen.json` en Blob).
3. **Desmontaje viral e ideación (`viral_intel/extractor.py`, `analyzer.py`, `ideator.py`, `autopilot/viral.py`)**
   - Extrae subtítulos VTT (y opcionalmente audio/frames) de los top 3 *outliers*.
   - **Azure OpenAI** desmonta su hook, estructura y ritmo apoyándose en `hook-formulas-1.0.0/SKILL.md`, y genera 6 ideas originales deduplicadas contra YouTube y los catálogos previos (`ideas_queue.json`).
4. **Guion, búsqueda de medios y render (`autopilot/render.py`, `auto_director_pro.py`)**
   - Genera en una sola llamada JSON: tema, título, hook (6–8 palabras), cuerpo (4 frases, 135–145 palabras totales), cierre sin CTA de suscripción y **6 búsquedas visuales**.
   - Narra con **Microsoft Edge TTS** obteniendo tiempos por palabra (`WordBoundary`) para quemar subtítulos `.ass` sincronizados.
   - Descarga los 6 clips/imágenes mediante una **cascada de resiliencia de 6 niveles**:
     1. **Pexels** 4K/1080p vía Playwright headless (sin API key).
     2. **Coverr API** y **NASA Image API** (solo `@CosmoBite60`).
     3. **Pixabay API** (videos y fotos).
     4. **Wikimedia Commons** (arte histórico para `@MythosBite`).
     5. Reintento con query simplificada (primera palabra).
     6. Fondos locales de respaldo.
   - Ensambla el Short en **FFmpeg** (1080×1920, 30 fps, efecto Ken Burns en fotos, gradiente oscuro, subtítulos `.ass` y `outro_subscribe_4s.mp4`).
5. **Subida, programación y limpieza (`autopilot/youtube.py`, `autopilot/state.py`)**
   - Respalda el MP4 en Blob (`pending/<job_id>.mp4`) antes de subir.
   - Sube a YouTube en privado con `publishAt` al final de la cola en los horarios `09:00, 11:00, 13:00, 15:00, 17:00 y 20:00 UTC-3` (hasta **6 por canal / 18 por día**), sin mover videos ya programados.
   - Espera confirmación de procesamiento (hasta 55s), limpia el archivo temporal y envía un parte opcional por Telegram alertando si algún canal queda con `<= 42` videos programados (7 días de reserva).

---

## Canales configurados

| Canal | Handle | Nicho | Voz Edge TTS | Fuentes visuales principales |
| :--- | :--- | :--- | :--- | :--- |
| `cosmobite` | `@CosmoBite60` | Espacio, astronomía y astrofísica | `en-US-BrianMultilingualNeural` | Pexels, NASA API, Pixabay, Coverr |
| `mythosbite` | `@MythosBite` | Mitología mundial, dioses y folclore | `en-US-EmmaMultilingualNeural` | Pexels, Wikimedia Art, Pixabay, Coverr |
| `cryptobite` | `@CryptoBite60` | Criptomonedas, Bitcoin y psicología financiera | `en-US-AndrewMultilingualNeural` | Pexels, Coverr, Pixabay |

---

## Estructura del repositorio

```text
.
├── autopilot_daily.py              # Orquestador diario Azure (plan, import-local, check, reconcile, run)
├── auto_director_pro.py            # Motor de guion, Edge TTS, cascada visual (stock/imágenes) y FFmpeg
├── flow_daily_factory.py           # Fábrica diaria local con Google Flow (Playwright + Veo 3.1 Lite)
├── flow_hook_bot.py                # Cliente Flow/Playwright (hooks IA 5-8s, estilos virales y sync-azure)
├── upload_today_flow_shorts.py     # Subida programada idempotente de lotes diarios generados con Flow
├── generar_lote_15_flow.py         # Generador por lotes (5 días × 3 canales = 15 Shorts en Flow)
├── run_flow_*_scheduled.ps1        # Tareas programadas de Windows para Flow (diario, cada 3 días y sync)
├── auth_channel.py                 # Autorización OAuth local por canal de YouTube
├── autopilot/                      # Política de horarios, routers LLM, Blob/Local state, puente viral y YouTube API
├── viral_intel/                    # Radar de competidores, extractor yt-dlp, desmontaje e ideador
│   └── niches/*/sources.json       # Listas de canales competidores por nicho
├── hook-formulas-1.0.0/            # Reglas y fórmulas de hooks para los primeros 3 segundos
├── channels/*/branding/            # Outros de suscripción (4s) por canal
├── azure/                          # Bicep (live.bicep / live.bicepparam), bootstrap.py, prepare_context.py y docs
├── docs/architecture.png           # Diagrama visual del ciclo completo
├── .env.example                    # Plantilla de variables de entorno (sin secretos)
└── test_*.py                       # Suite de pruebas unitarias (Azure + Flow)
```

---

## Bot 2: Google Flow con Playwright + IA (`flow_daily_factory.py` / `flow_hook_bot.py`)

Usa un entorno dedicado `.venv-flow` con `playwright` y `gflow-cli` sobre tu sesión autenticada de Chrome para generar clips con IA en **Google Flow (Veo 3.1 Lite)** e integrarlos con `auto_director_pro.py` y `viral_intel`:

- **Fábrica diaria local (`flow_daily_factory.py`):** genera 1 Short diario por canal con Escena 1 de 5–8s creada con IA (`--hook-style cinematic | stickman_viral | fruit_viral | pixar_viral`) y el resto de escenas con el motor de `auto_director_pro.py`, guardando manifiestos idempotentes en `lotes_flow/` (ignorados en Git) para subir programado en horarios independientes de Azure (`18:30`, `19:00`, `19:30 UTC-3`).
- **Sincronización con Azure (`flow_hook_bot.py sync-azure`):** genera hooks visuales con IA para las próximas ideas de `viral_intel` y los sube a Azure Blob Storage (`flow_hooks/<canal>/...`) para que el job diario de Azure los consuma automáticamente cuando están disponibles.
- **Subida de lotes (`upload_today_flow_shorts.py` y `flow_daily_factory.py upload-month`):** programa en privado con `publishAt` respetando los turnos libres de cada canal sin duplicar videos.

```powershell
# Iniciar sesión en Google Flow con Chrome (Playwright)
python flow_hook_bot.py login --browser chrome

# Producir los 3 Shorts de hoy con escena inicial IA en Google Flow
python flow_daily_factory.py run-today --channel all --model veo-lite --scene1-duration 5.0 --hook-style cinematic --max-credits 20

# Sincronizar 1 hook IA por canal hacia el Blob del bot de Azure
python flow_hook_bot.py sync-azure --channel all --per-channel 1 --model veo-lite --scene1-duration 7.0

# Revisar estado o subir Shorts generados (modo simulación primero)
python flow_daily_factory.py status
python upload_today_flow_shorts.py --dry-run
```

---

## Uso rápido

```powershell
# 1. Copiar plantilla de variables y completar claves reales (nunca subir .env)
Copy-Item .env.example .env

# 2. Ver plan sin contactar APIs
python autopilot_daily.py plan

# 3. Verificar acceso a los 3 canales (solo lectura)
.\.venv-autopilot\Scripts\python.exe autopilot_daily.py check

# 4. Escanear competidores y desmontar top 3 virales de un nicho
.\.venv-autopilot\Scripts\python.exe -X utf8 -m viral_intel pipeline --channel cosmobite --top 3 --ideas 6

# 5. Ejecutar pruebas unitarias
.\.venv-autopilot\Scripts\python.exe -X utf8 -m unittest test_azure_bootstrap test_autopilot test_autopilot_queue test_auto_director_captions test_auto_director_outro test_viral_intel test_crypto10_trial test_flow_hooks_azure -q
```

Para detalles de despliegue y operación en la nube (Azure Container Apps Job + Blob Storage + Managed Identity), ver [azure/README.md](azure/README.md).
