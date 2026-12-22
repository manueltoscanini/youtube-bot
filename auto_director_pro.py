import os
import sys
import json
import html
import difflib
import re
import argparse
import subprocess
import urllib.request
import urllib.parse
import asyncio
import edge_tts

BASE_DIR = os.environ.get("YOUTUBE_BOT_HOME", os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.path.join(BASE_DIR, ".env")

def get_env(key, default=""):
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8-sig") as f:
            for line in f:
                if line.startswith(f"{key}="):
                    return line.strip().split("=", 1)[1].strip("\"'")
    return os.environ.get(key, default)

OPENROUTER_KEY = get_env("OPENROUTER_API_KEY", "")
COVERR_KEY = get_env("COVERR_API_KEY", "")
PIXABAY_KEY = get_env("PIXABAY_API_KEY", "")
PEXELS_KEY = get_env("PEXELS_API_KEY", "")

CHANNEL_CONFIG = {
    "mythosbite": {
        "handle": "@MythosBite",
        "card_bg": "0x0a0604@0.92",
        "card_border": "0xf59e0b@0.65",
        "title_color": "0xf59e0b",
        "footer_color": "0xfbbf24",
        "voice": "en-US-EmmaMultilingualNeural",
        "voice_rate": "-6%",
        "system_prompt": "You are a master cinematic director for viral YouTube Shorts about world mythology, ancient deities, folklore, and epic legends. NEVER mention modern technology, space physics, or finance.",
        "focus_description": "Focus on epic mythology, ancient deities, dark rituals, legendary monsters, and tragic curses.",
        "tag_default": "mythology",
        "queries_def": [
            "ancient ruins landscape drone",
            "mythological monster statue sculpture",
            "dark labyrinth mist fire torch",
            "ancient archaeological artifact museum",
            "hero warrior sword battle",
            "ancient temple sunset cinematic"
        ],
        "sources_def": ["pexels_video", "wikimedia_art", "pixabay_video", "coverr_video", "pixabay_photo", "pexels_video"]
    },
    "cosmobite": {
        "handle": "@CosmoBite60",
        "card_bg": "0x050814@0.92",
        "card_border": "0x00d2ff@0.55",
        "title_color": "0x00d2ff",
        "footer_color": "0x38bdf8",
        "voice": "en-US-BrianMultilingualNeural",
        "voice_rate": "+0%",
        "voice_pitch": "+0Hz",
        "system_prompt": "You are a master cinematic director for viral YouTube Shorts about deep space, astronomy, astrophysics, and cosmic mysteries. NEVER mention finance, crypto, or mythology.",
        "focus_description": "Focus on colossal scale, extreme physics, astronomical phenomena, sensory details, and deep space mysteries.",
        "tag_default": "space",
        "queries_def": [
            "deep space vista cosmic horizon",
            "celestial entity black hole giant star",
            "space nebula dark void event horizon",
            "NASA Hubble or James Webb telescope capture",
            "cosmic explosion supernova gravitational collision",
            "starry universe galaxy cluster"
        ],
        "sources_def": ["pexels_video", "nasa_photo", "pixabay_video", "coverr_video", "nasa_photo", "pexels_video"]
    },
    "cryptobite": {
        "handle": "@CryptoBite60",
        "card_bg": "0x06110b@0.92",
        "card_border": "0x10b981@0.55",
        "title_color": "0xedc96b",
        "footer_color": "0xa9ccdd",
        "voice": "en-US-AndrewMultilingualNeural",
        "voice_rate": "+0%",
        "system_prompt": "You are a master cinematic director for viral YouTube Shorts about cryptocurrency, Bitcoin, blockchain power, market psychology, and financial freedom. NEVER mention astronomy, stars, planets, or ancient mythology.",
        "focus_description": "Focus on market psychology, Bitcoin power, digital scarcity, financial dominance, market crashes, and revolutionary wealth.",
        "tag_default": "crypto",
        "queries_def": [
            "luxury bank vault gold bars wealth cash",
            "stock market trading chart screen red green candles",
            "bitcoin cryptocurrency physical coin golden glow",
            "wall street skyscrapers financial district city night",
            "digital network blockchain data nodes cyber futuristic",
            "luxury modern architecture mansion penthouse wealth"
        ],
        "sources_def": ["pexels_video", "coverr_video", "pixabay_video", "pexels_video", "coverr_video", "pixabay_video"]
    }
}

# ==========================================
# 1. GENERACIÓN DE GUION POR ESCENAS (6 BEATS)
# ==========================================
def remove_subscription_calls(text):
    promotional = r"\bsubscribe\b|\bfollow\s+(?:us\b|our\s+channel\b|@?(?:mythos|crypto|cosmo)\s*bite(?:\s*60)?\b)"
    return " ".join(
        sentence for sentence in re.split(r'(?<=[.!?])\s+', text.strip())
        if not re.search(promotional, sentence, flags=re.IGNORECASE)
    ).strip()


def generate_storyboard(channel, topic, next_id, target_duration=50):
    url = "https://openrouter.ai/api/v1/chat/completions"
    cfg = CHANNEL_CONFIG.get(channel, CHANNEL_CONFIG["cosmobite"])
    queries_def = cfg["queries_def"]
    sources_def = cfg["sources_def"]
    tag_default = cfg.get("tag_default", channel)
    auto_topic = topic is None
    subject = topic or "an original subject within this channel's niche"
    topic_task = ("Choose ONE specific, factual topic that does not repeat or rephrase any forbidden title. "
                  "For mythology choose a named legend and identify its cultural origin; present it as folklore. "
                  "For space distinguish established findings from hypotheses. For crypto choose timeless education, "
                  "without price predictions, investment recommendations or guaranteed profits.") if auto_topic else f"Use this topic: '{topic}'."

    prompt = f"""{cfg['system_prompt']}
{topic_task}

TASK:
Return the topic, hook, COMPLETE script and six matching visual searches TOGETHER in this one response.
Write a high-retention 50-second YouTube Short script about {subject} in English.
HOOK FORMULAS (adapted from the hook-formulas skill):
Choose ONE fitting pattern: direct question, factual contrast, dramatic story moment, transformation,
what-if, hidden mechanism, common mistake, stop-doing-this, short list, surprising statistic,
documented challenge or attributed expert insight. Vary the pattern rather than using the same opening.
Combine a concrete name or detail with curiosity or tension. Start immediately; no greeting or generic teaser.
The hook must be 6-8 words, aiming for the first 3 seconds. The body MUST deliver its specific promise.
Never invent statistics, quotes, credentials, personal experiences or secret conspiracies to make a hook stronger.
Use numbers and authority patterns only when well-established; otherwise choose a question or story moment.
MANDATORY REQUIREMENTS:
1. Spoken text MUST be in cinematic English and be between 135 and 145 words total; actual duration depends on the voice.
2. "hook": One concrete, curiosity-building opening (6-8 words).
3. "body": Exactly 4 rich, detailed sentences (116-120 words total, 29-30 each). Explain the hook's promise fully.
4. "cta": Closing question or final thought about the story ONLY (13-17 words).
5. A branded subscription outro is appended separately. NEVER ask viewers to subscribe or follow the channel in the hook, body, closing thought, or quote.
6. Count the spoken words before answering and revise the COMPLETE script now if it is too short. No separate expansion will be requested.

Return ONLY a valid JSON object with keys:
- "topic": "The specific topic chosen, or the exact supplied topic."
- "id": "{next_id}_{re.sub(r'[^a-zA-Z0-9]+', '_', subject.lower()).strip('_')}"
- "title": "Viral YouTube Short Title in English with #shorts"
- "card_title": "Specific story title in 2-6 WORDS IN ALL CAPS, not a generic category; for example THE BEAR WHO BECAME HUMAN."
- "topic_label": "Short English category in ALL CAPS. For myths identify the cultural origin when known, such as KOREAN MYTH, CHINESE MYTH, NORSE MYTH, or HINDU MYTHOLOGY; if uncertain use WORLD MYTHOLOGY. For crypto or space name the subject, such as BITCOIN, BLOCKCHAIN, BLACK HOLES, or NEUTRON STARS."
- "quote": "Profound philosophical quote in quotation marks"
- "tags": ["shorts", "{channel}", "{tag_default}"]
- "hook": "Specific opening using one hook formula in English (6-8 words)."
- "body": "Four descriptive sentences delivering the hook's promise in English (116-120 words total)."
- "cta": "Final question or thought about the story in English, without any subscription or follow request (13-17 words)."
- "queries": [
    "precise English query for scene 1 (hook)",
    "precise English query for scene 2 (body sentence 1)",
    "precise English query for scene 3 (body sentence 2)",
    "precise English query for scene 4 (body sentence 3)",
    "precise English query for scene 5 (body sentence 4)",
    "precise English query for scene 6 (story closing)"
  ],
- "sources": {json.dumps(sources_def)}
"""

    req = urllib.request.Request(
        url,
        data=json.dumps({
            "model": "baidu/ernie-5.5-flash-preview:free",
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "reasoning": {"effort": "low"},
            "max_tokens": 4000,
            "temperature": 0.35
        }).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {OPENROUTER_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com",
            "X-Title": "AutoDirectorPro"
        }
    )

    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("OpenRouter devolvió el guion vacío")
            content = content.strip()
            if content.startswith("```"):
                content = re.sub(r"^```\w*\n|```$", "", content).strip()
            raw = json.loads(content)
            if not isinstance(raw, dict):
                raise ValueError("El guion no es un objeto JSON")
            for field in ("hook", "body", "cta"):
                if not isinstance(raw.get(field), str) or not raw[field].strip():
                    raise ValueError(f"El guion tiene el campo {field} vacío o inválido")
            if len(raw['body'].split()) < 95:
                raise ValueError("El cuerpo del guion está incompleto; se necesita el relato completo")
            if auto_topic:
                if not isinstance(raw.get('topic'), str) or not 5 <= len(raw['topic'].strip()) <= 240:
                    raise ValueError("El campo topic debe contener un tema específico válido")
                spoken = [remove_subscription_calls(raw[field]) for field in ('hook', 'body', 'cta')]
                if any(not text for text in spoken) or not 135 <= sum(len(text.split()) for text in spoken) <= 145:
                    raise ValueError("El guion completo debe tener entre 135 y 145 palabras")
                if not 6 <= len(spoken[0].split()) <= 8:
                    raise ValueError("El hook debe tener entre 6 y 8 palabras")
            # Los campos opcionales null deben usar los valores por defecto.
            raw = {key: value for key, value in raw.items() if value is not None}
            for field in ("id", "title", "card_title", "topic_label", "quote"):
                if field in raw and not isinstance(raw[field], str):
                    raw.pop(field)
            for field in ("queries", "sources", "tags"):
                if field in raw and (not isinstance(raw[field], list) or
                                     any(not isinstance(item, str) or not item.strip() for item in raw[field])):
                    raw.pop(field)
            break
        except (ValueError, KeyError, IndexError, TypeError) as error:
            if attempt == 2:
                raise ValueError(f"No se obtuvo un guion válido tras 3 intentos gratuitos: {error}") from None
            print(f"   ⚠️ Guion inválido o incompleto. Reintentando con modelo gratuito ({attempt + 2}/3)...")

    if auto_topic:
        topic = raw['topic'].strip()
    hook = raw.get("hook", "").strip()
    body = raw.get("body", "").strip()
    cta = raw.get("cta", "").strip()

    # Dividir el body en 4 oraciones limpias para formar exactamente 6 escenas
    hook = remove_subscription_calls(hook)
    body = remove_subscription_calls(body)
    cta = remove_subscription_calls(cta)
    body_sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', body.strip()) if s.strip()]
    if len(body_sentences) < 4:
        words_b = body.split()
        chunk = max(1, len(words_b) // 4)
        s1 = " ".join(words_b[:chunk])
        s2 = " ".join(words_b[chunk:chunk*2])
        s3 = " ".join(words_b[chunk*2:chunk*3])
        s4 = " ".join(words_b[chunk*3:])
        scenes_text = [hook, s1, s2, s3, s4, cta]
    else:
        s1 = body_sentences[0]
        s2 = body_sentences[1]
        s3 = body_sentences[2]
        s4 = " ".join(body_sentences[3:])
        scenes_text = [hook, s1, s2, s3, s4, cta]

    queries = raw.get("queries", queries_def)
    while len(queries) < 6:
        queries.append(queries_def[len(queries) % len(queries_def)])
    sources = raw.get("sources", sources_def)
    while len(sources) < 6:
        sources.append(sources_def[len(sources) % len(sources_def)])

    scenes = []
    for i in range(6):
        scenes.append({
            "scene_num": i + 1,
            "spoken_text": scenes_text[i],
            "source_type": sources[i],
            "search_query": queries[i]
        })

    default_label = {"mythosbite": "WORLD MYTHOLOGY", "cryptobite": "CRYPTO", "cosmobite": "DEEP SPACE"}[channel]
    topic_label = (raw.get("topic_label") or default_label).strip().upper()[:28] or default_label
    storyboard = {
        "topic": topic,
        "id": raw.get("id", f"{next_id}_{re.sub(r'[^a-zA-Z0-9]+', '_', topic.lower()).strip('_')}"),
        "title": raw.get("title", f"{topic} #shorts"),
        "card_title": raw.get("card_title", topic.upper()[:18]),
        "topic_label": topic_label,
        "quote": remove_subscription_calls(raw.get("quote", f"The mystery of {topic}")),
        "tags": raw.get("tags", ["shorts", channel]),
        "scenes": scenes
    }
    return storyboard


# ==========================================
# 2. MOTORES DE DESCARGA MULTI-FUENTE (6 FUENTES)
# ==========================================
def download_pixabay_video(query, target_path):
    if os.path.exists(target_path) and os.path.getsize(target_path) > 100000:
        return True
    try:
        url = f"https://pixabay.com/api/videos/?key={PIXABAY_KEY}&q={urllib.parse.quote(query)}&per_page=5"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            hits = data.get("hits", [])
            if hits:
                v_url = hits[0].get("videos", {}).get("large", {}).get("url") or hits[0].get("videos", {}).get("medium", {}).get("url")
                if v_url:
                    with urllib.request.urlopen(urllib.request.Request(v_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=35) as vr, open(target_path, "wb") as f:
                        f.write(vr.read())
                    return True
    except Exception as e:
        print(f"      ⚠️ Pixabay Video ({query}): {e}")
    return False

def download_pixabay_photo(query, target_path):
    if os.path.exists(target_path) and os.path.getsize(target_path) > 10000:
        return True
    try:
        url = f"https://pixabay.com/api/?key={PIXABAY_KEY}&q={urllib.parse.quote(query)}&image_type=photo&per_page=5"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            hits = data.get("hits", [])
            if hits:
                img_url = hits[0].get("largeImageURL") or hits[0].get("webformatURL")
                if img_url:
                    with urllib.request.urlopen(urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=35) as ir, open(target_path, "wb") as f:
                        f.write(ir.read())
                    return True
    except Exception as e:
        print(f"      ⚠️ Pixabay Photo ({query}): {e}")
    return False

def download_coverr_video(query, target_path):
    if os.path.exists(target_path) and os.path.getsize(target_path) > 100000:
        return True
    try:
        url = f"https://api.coverr.co/videos?api_key={COVERR_KEY}&query={urllib.parse.quote(query)}&urls=true"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            hits = data.get("hits", [])
            if hits:
                v_url = hits[0].get("urls", {}).get("mp4") or hits[0].get("urls", {}).get("mp4_download")
                if v_url:
                    with urllib.request.urlopen(urllib.request.Request(v_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=35) as vr, open(target_path, "wb") as f:
                        f.write(vr.read())
                    return True
    except Exception as e:
        print(f"      ⚠️ Coverr ({query}): {e}")
    return False

def download_wikimedia(query, target_path):
    if os.path.exists(target_path) and os.path.getsize(target_path) > 10000:
        return True
    try:
        url = f"https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search&gsrsearch={urllib.parse.quote(query)}&gsrnamespace=6&gsrlimit=3&prop=imageinfo&iiprop=url"
        req = urllib.request.Request(url, headers={"User-Agent": "CosmoBiteBot/1.0 (https://github.com/manue; contact@example.com)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            pages = data.get("query", {}).get("pages", {})
            for pid, p in pages.items():
                img_url = p.get("imageinfo", [{}])[0].get("url")
                if img_url and not img_url.endswith(".svg"):
                    with urllib.request.urlopen(urllib.request.Request(img_url, headers={"User-Agent": "CosmoBiteBot/1.0 (https://github.com/manue; contact@example.com)"}), timeout=35) as ir, open(target_path, "wb") as f:
                        f.write(ir.read())
                    return True
    except Exception as e:
        print(f"      ⚠️ Wikimedia ({query}): {e}")
    return False

def download_nasa(query, target_path):
    if os.path.exists(target_path) and os.path.getsize(target_path) > 10000:
        return True
    try:
        url = f"https://images-api.nasa.gov/search?q={urllib.parse.quote(query)}&media_type=image"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            items = data.get("collection", {}).get("items", [])
            if items:
                links = items[0].get("links", [])
                if links:
                    img_url = links[0].get("href")
                    if img_url:
                        with urllib.request.urlopen(urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=35) as ir, open(target_path, "wb") as f:
                            f.write(ir.read())
                        return True
    except Exception as e:
        print(f"      ⚠️ NASA ({query}): {e}")
    return False

async def download_pexels_playwright(query, target_path, idx=1):
    """
    Descarga video de Pexels en máxima calidad (1080p/4K) usando Playwright (sin API key).
    
    ¿CÓMO LO HACE EL BOT PASO A PASO?
    1. Abre la web como un usuario real: Playwright entra en segundo plano (headless)
       a la URL de búsqueda de Pexels simulando ser un navegador Chrome normal:
       https://www.pexels.com/search/videos/{query}/
    2. Extrae el ID del mejor vídeo: Analiza las tarjetas de resultados (a[href*='/video/'])
       y obtiene el identificador único del vídeo (ej. 3194277 o 29408907).
    3. Aprovecha el endpoint público de descarga directa: Pexels cuenta con una URL pública
       que no requiere inicio de sesión ni API key:
       https://www.pexels.com/download/video/{id}/
    4. Descarga el MP4 en máxima calidad (1080p / 4K): La URL redirige al CDN oficial de Pexels
       y el script descarga directamente el archivo .mp4 al directorio de assets.
    """
    if os.path.exists(target_path) and os.path.getsize(target_path) > 100000:
        return True
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("      ⚠️ Playwright no está instalado o no disponible en este entorno.")
        return False

    clean_q = urllib.parse.quote(query)
    search_url = f"https://www.pexels.com/search/videos/{clean_q}/"
    print(f"      🔍 [Playwright Pexels] Buscando video para: '{query}'...")

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            try:
                await page.goto(search_url, timeout=20000, wait_until="domcontentloaded")
                links = await page.query_selector_all("a[href*='/video/']")
                video_ids = []
                for a in links:
                    href = await a.get_attribute("href")
                    if href:
                        m = re.search(r'-(\d+)/?$', href)
                        if m and m.group(1) not in video_ids:
                            video_ids.append(m.group(1))

                await browser.close()
                if not video_ids:
                    return False

                chosen_id = video_ids[(idx - 1) % len(video_ids)]
                dl_url = f"https://www.pexels.com/download/video/{chosen_id}/"
                print(f"      📥 [Playwright Pexels] Descargando video 4K/HD ID {chosen_id}...")

                req = urllib.request.Request(
                    dl_url,
                    headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
                )
                with urllib.request.urlopen(req, timeout=40) as resp:
                    with open(target_path, "wb") as f:
                        f.write(resp.read())

                if os.path.exists(target_path) and os.path.getsize(target_path) > 100000:
                    mb = round(os.path.getsize(target_path) / 1024 / 1024, 2)
                    print(f"      ✅ [Playwright Pexels] Guardado con éxito ({mb} MB)")
                    return True
            except Exception as e:
                print(f"      ⚠️ Error en sesión Playwright: {e}")
                try:
                    await browser.close()
                except Exception:
                    pass
    except Exception as e:
        print(f"      ⚠️ No se pudo inicializar Playwright: {e}")
    return False


# ==============================================================================
# SISTEMA DE CASCADA TRY / CATCH (TRY / EXCEPT) PARA RECURSOS VISUALES
# ==============================================================================
async def fetch_scene_asset_cascada(s_num, s_type, s_query, assets_dir, fallback_vids, topic, channel="cosmobite"):
    """
    ARQUITECTURA DE RESILIENCIA POR TRY / CATCH:
    ---------------------------------------------
    1. ¿QUÉ HACE 'try'?
       Ejecuta el intento de descarga. Si la API responde con error 404, 500, timeout
       o cae internet, Python normalmente lanzaría una excepción que pararía TODO el script.
    
    2. ¿QUÉ HACE 'except Exception as err'?
       Captura esa excepción ('catch'), ejecuta el bloque de aviso y PERMITE QUE EL PROGRAMA
       CONTINÚE hacia el siguiente nivel de fallback (Coverr -> NASA -> Pixabay -> Pexels -> Local).

    3. ORDEN DE LA CASCADA:
       - Nivel 1: Fuente primaria asignada por la IA (Pexels 4K, Coverr, Pixabay, NASA o Wikimedia).
       - Nivel 2: Alternativa visual de alto calibre (Pexels Playwright o Coverr; NASA solo en espacio).
       - Nivel 3: Pixabay Video y Foto (biblioteca masiva de stock).
       - Nivel 4: Wikimedia Art (arte histórico para mitología) u otra alternativa.
       - Nivel 5: Query simplificada (primera palabra) por si la frase era muy rebuscada.
       - Nivel 6: Fondos locales pre-descargados del canal (red de seguridad 100% infalible).
    """
    asset_info = None

    # =========================================================================
    # NIVEL 1: Intentar la fuente primaria solicitada por el guion
    # =========================================================================
    try:
        # Bloque TRY: si ocurre cualquier fallo de conexión o descarga, salta al EXCEPT
        if s_type == "pexels_video":
            target = os.path.join(assets_dir, f"scene_{s_num}_pexels.mp4")
            if await download_pexels_playwright(s_query, target, idx=s_num):
                asset_info = ("video", target, "Pexels Playwright (4K/1080p)")
        elif s_type == "coverr_video":
            target = os.path.join(assets_dir, f"scene_{s_num}_coverr.mp4")
            if download_coverr_video(s_query, target):
                asset_info = ("video", target, "Coverr Video")
        elif s_type == "nasa_photo" and channel == "cosmobite":
            target = os.path.join(assets_dir, f"scene_{s_num}_nasa.jpg")
            if download_nasa(s_query, target):
                asset_info = ("photo", target, "NASA Photo")
        elif s_type == "pixabay_video":
            target = os.path.join(assets_dir, f"scene_{s_num}_pixabay.mp4")
            if download_pixabay_video(s_query, target):
                asset_info = ("video", target, "Pixabay Video")
        elif s_type == "pixabay_photo":
            target = os.path.join(assets_dir, f"scene_{s_num}_pix_photo.jpg")
            if download_pixabay_photo(s_query, target):
                asset_info = ("photo", target, "Pixabay Photo")
        elif s_type == "wikimedia_art":
            target = os.path.join(assets_dir, f"scene_{s_num}_wikimedia.jpg")
            if download_wikimedia(s_query, target):
                asset_info = ("photo", target, "Wikimedia Art")
    except Exception as err:
        # Bloque EXCEPT (Catch): atrapa el fallo del Nivel 1 y evita que el programa se rompa
        print(f"      [Try/Catch Nivel 1] ⚠️ Error en {s_type} ('{err}'). Pasando a Nivel 2 (Alternativas)...")

    # =========================================================================
    # NIVEL 2: Alternativa Premium cruzada (Pexels / Coverr / NASA)
    # =========================================================================
    if not asset_info:
        try:
            # TRY: Si la escena no era Pexels, probar Pexels (alta calidad)
            if s_type != "pexels_video":
                target_pex = os.path.join(assets_dir, f"scene_{s_num}_fallback_pex.mp4")
                if await download_pexels_playwright(s_query, target_pex, idx=s_num):
                    asset_info = ("video", target_pex, "Pexels Fallback (4K/1080p)")

            # TRY: Si sigue sin recurso y no era Coverr, probar Coverr
            if not asset_info and s_type != "coverr_video":
                target_cov = os.path.join(assets_dir, f"scene_{s_num}_fallback_cov.mp4")
                if download_coverr_video(s_query, target_cov):
                    asset_info = ("video", target_cov, "Coverr Fallback")
            
            # TRY: Si sigue sin recurso, intentamos archivo oficial de NASA (SOLO para Cosmobite)
            if not asset_info and s_type != "nasa_photo" and channel == "cosmobite":
                target_nasa = os.path.join(assets_dir, f"scene_{s_num}_fallback_nasa.jpg")
                if download_nasa(s_query, target_nasa):
                    asset_info = ("photo", target_nasa, "NASA Fallback")
        except Exception as err:
            # EXCEPT: Captura errores del Nivel 2 y sigue al Nivel 3
            print(f"      [Try/Catch Nivel 2] ⚠️ Fallo en alternativa Pexels/Coverr ('{err}'). Pasando a Nivel 3 (Pixabay)...")

    # =========================================================================
    # NIVEL 3: Si no anduvo, pasar a Pixabay Video y luego Pixabay Foto
    # =========================================================================
    if not asset_info:
        try:
            if s_type != "pixabay_video":
                target_pix_v = os.path.join(assets_dir, f"scene_{s_num}_fallback_pix.mp4")
                if download_pixabay_video(s_query, target_pix_v):
                    asset_info = ("video", target_pix_v, "Pixabay Video Fallback")
            if not asset_info and s_type != "pixabay_photo":
                target_pix_p = os.path.join(assets_dir, f"scene_{s_num}_fallback_pix.jpg")
                if download_pixabay_photo(s_query, target_pix_p):
                    asset_info = ("photo", target_pix_p, "Pixabay Photo Fallback")
        except Exception as err:
            # EXCEPT: Captura cualquier fallo de Pixabay y sigue
            print(f"      [Try/Catch Nivel 3] ⚠️ Fallo en Pixabay ('{err}'). Pasando a Nivel 4...")

    # =========================================================================
    # NIVEL 4: Alternativas históricas / artísticas secundarias
    # =========================================================================
    if not asset_info:
        try:
            if channel == "mythosbite" and s_type != "wikimedia_art":
                target_wiki = os.path.join(assets_dir, f"scene_{s_num}_fallback_wiki.jpg")
                if download_wikimedia(s_query, target_wiki):
                    asset_info = ("photo", target_wiki, "Wikimedia Fallback")
        except Exception as err:
            print(f"      [Try/Catch Nivel 4] ⚠️ Fallo en alternativa secundaria ('{err}'). Pasando a Nivel 5...")

    # =========================================================================
    # NIVEL 5: Si la query era muy larga y no devolvió nada, reintentar simplificada
    # =========================================================================
    if not asset_info:
        try:
            simple_q = s_query.split()[0] if s_query else topic.split()[0]
            target_simple_v = os.path.join(assets_dir, f"scene_{s_num}_simple.mp4")
            if download_pixabay_video(simple_q, target_simple_v):
                asset_info = ("video", target_simple_v, f"Pixabay Simple Video ({simple_q})")
            else:
                target_simple_p = os.path.join(assets_dir, f"scene_{s_num}_simple.jpg")
                if download_pixabay_photo(simple_q, target_simple_p):
                    asset_info = ("photo", target_simple_p, f"Pixabay Simple Photo ({simple_q})")
        except Exception as err:
            print(f"      [Try/Catch Nivel 5] ⚠️ Fallo en query simple ('{err}'). Pasando a red de seguridad...")

    # =========================================================================
    # NIVEL 6: Red de seguridad local del canal (100% infalible)
    # =========================================================================
    if not asset_info and fallback_vids:
        try:
            # Si todas las conexiones externas fallaron, usamos los videos HD ya descargados en el canal
            fb_file = fallback_vids[(s_num - 1) % len(fallback_vids)]
            asset_info = ("video", fb_file, "Local Channel Background")
        except Exception as err:
            print(f"      [Try/Catch Nivel 6] ⚠️ Error en fondo local: {err}")

    return asset_info


# ==========================================
# 3. PIPELINE DE PRODUCCIÓN MAESTRA
# ==========================================
def restore_caption_punctuation(words, narration):
    tokens = narration.split()
    def normalized(text):
        return re.sub(r"[\W_]+", "", html.unescape(text)).casefold()
    matches = difflib.SequenceMatcher(None, [normalized(token) for token in tokens],
                                      [normalized(word["text"]) for word in words], autojunk=False)
    for match in matches.get_matching_blocks():
        for offset in range(match.size):
            words[match.b + offset]["text"] = tokens[match.a + offset]


def write_caption_ass(path, words, duration, title, label, handle, accent):
    if not words:
        raise ValueError("Faltan los tiempos de palabras para generar subtitulos sincronizados")

    def safe(text):
        return " ".join(html.unescape(text).translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"})).split())

    def stamp(seconds):
        total = round(seconds * 100)
        minutes, rest = divmod(total, 6000)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}"

    color = accent.removeprefix("0x")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", color):
        raise ValueError("Color de subtitulos invalido")
    color = "&H" + (color[4:6] + color[2:4] + color[:2]).upper() + "&"
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Arial,64,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,-1,0,0,0,100,100,0,0,1,4,1,2,85,150,360,1
Style: Label,Arial,31,&H00FFFFFF,&H00FFFFFF,&H00101010,&H00000000,-1,0,0,0,100,100,1,0,1,0,0,7,0,0,0,1
Style: Brand,Arial,27,&H20FFFFFF,&H00FFFFFF,&H00101010,&H00000000,0,0,0,0,100,100,0,0,1,1,0,9,0,0,0,1
Style: Title,Arial,76,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,-1,0,0,0,100,100,0,0,1,3,1,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    end = stamp(duration)
    label = safe(label)
    width = min(650, max(280, len(label) * 19 + 48))
    events = [
        f"Dialogue: 0,0:00:00.00,{end},Label,,0,0,0,,{{\\an7\\pos(70,110)\\p1\\1c&H101010&\\1a&H60&}}m 0 0 l {width} 0 l {width} 68 l 0 68\n",
        f"Dialogue: 1,0:00:00.00,{end},Label,,0,0,0,,{{\\pos(94,126)\\1c{color}}}{label}\n",
        f"Dialogue: 1,0:00:00.00,{end},Brand,,0,0,0,,{{\\pos(1010,134)}}{safe(handle)}\n",
    ]
    title_words = safe(title.upper()).split()
    if len(" ".join(title_words)) > 22 and len(title_words) > 1:
        split = min(range(1, len(title_words)), key=lambda n: abs(len(" ".join(title_words[:n])) - len(" ".join(title_words[n:]))))
        title_text = " ".join(title_words[:split]) + r"\N" + " ".join(title_words[split:])
    else:
        title_text = " ".join(title_words)
    title_size = max(44, min(76, int(2350 / max(1, max(map(len, title_text.split(r"\N")))))))
    events.append(f"Dialogue: 1,0:00:00.00,{stamp(min(2, duration))},Title,,0,0,0,,{{\\pos(70,245)\\fs{title_size}\\fad(100,200)}}{title_text}\n")

    groups, group = [], []
    for word in words:
        text = safe(word["text"])
        start = word["offset"] / 10000000
        stop = min(duration, (word["offset"] + word["duration"]) / 10000000)
        if not text or not 0 <= start < stop:
            raise ValueError("Tiempo o palabra de subtitulo invalido")
        if group and (len(group) == 6 or len(" ".join(w[2] for w in group)) + len(text) + 1 > 48):
            groups.append(group)
            group = []
        group.append((start, stop, text))
        if text.endswith((".", "!", "?")):
            groups.append(group)
            group = []
    if group:
        groups.append(group)

    for group in groups:
        plain = [w[2] for w in group]
        # shortcut: resaltar la palabra mas larga; usar seleccion editorial si hace falta precision semantica.
        highlight = max(range(len(plain)), key=lambda i: len(plain[i]))
        styled = [f"{{\\1c{color}}}{word}{{\\1c&HFFFFFF&}}" if i == highlight else word for i, word in enumerate(plain)]
        if len(" ".join(plain)) > 28 and len(plain) > 1:
            split = min(range(1, len(plain)), key=lambda n: abs(len(" ".join(plain[:n])) - len(" ".join(plain[n:]))))
            text = " ".join(styled[:split]) + r"\N" + " ".join(styled[split:])
            longest = max(len(" ".join(plain[:split])), len(" ".join(plain[split:])))
        else:
            text, longest = " ".join(styled), len(" ".join(plain))
        size = max(44, min(64, int(1700 / max(1, longest))))
        events.append(f"Dialogue: 2,{stamp(group[0][0])},{stamp(group[-1][1])},Caption,,0,0,0,,{{\\fs{size}}}{text}\n")
    with open(path, "w", encoding="utf-8") as subtitles:
        subtitles.write(header + "".join(events))


async def produce_short_pro(channel, topic, target_duration=50, do_upload=False, privacy="private", scene1_duration=None, hook_audio_seconds=0.0, hook_audio_speed=1.0):
    channel_dir = os.path.join(BASE_DIR, "channels", channel)
    outro_path = os.path.join(channel_dir, "branding", "outro_subscribe_4s.mp4")
    if not os.path.isfile(outro_path):
        raise FileNotFoundError(f"Falta el cierre de suscripcion de {channel}: {outro_path}")
    output_dir = os.path.join(BASE_DIR, "nuevos_videos", channel, "videos")
    audios_dir = os.path.join(BASE_DIR, "nuevos_videos", channel, "audios")
    catalog_path = os.path.join(channel_dir, "catalog.json" if channel != "cosmobite" else "catalog_50s.json")
    txt_dir = os.path.join(channel_dir, "temp_texts")
    
    clean_topic = re.sub(r'[^a-zA-Z0-9]+', '_', topic.lower()).strip('_')
    assets_dir = os.path.join(channel_dir, f"assets_{clean_topic}")
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(audios_dir, exist_ok=True)
    os.makedirs(txt_dir, exist_ok=True)
    os.makedirs(assets_dir, exist_ok=True)

    catalog = []
    if os.path.exists(catalog_path):
        with open(catalog_path, "r", encoding="utf-8") as f:
            catalog = json.load(f)

    max_id = 0
    for x in catalog:
        try:
            m = int(str(x.get("id", "0")).split("_")[0])
            if m > max_id: max_id = m
        except Exception:
            pass
    next_id = f"{max_id + 1:02d}"

    print("=" * 70)
    print(f"🎬 DIRECTOR IA PRO (6 FUENTES VINCULADAS AL GUION)")
    print(f"📌 CANAL: {channel.upper()} | ID: {next_id} | TEMA: '{topic}' | TARGET: {target_duration}s")
    print("=" * 70)

    # 1. Storyboard
    print("1️⃣ [Storyboard] Desglosando historia en 6 escenas sincronizadas...")
    storyboard = generate_storyboard(channel, topic, next_id, target_duration)
    scenes = storyboard.get("scenes", [])
    if len(scenes) < 6:
        print(f"⚠️ Alerta: se generaron {len(scenes)} escenas. Se ajustará la edición.")
    
    full_text = " ".join([s.get("spoken_text", "") for s in scenes])
    words = len(full_text.split())
    print(f"✅ Storyboard listo con {len(scenes)} escenas ({words} palabras): '{storyboard.get('title')}'")

    # 2. Locución
    cfg = CHANNEL_CONFIG.get(channel, CHANNEL_CONFIG["cosmobite" if "cosmo" in channel else "mythosbite"])
    audio_path = os.path.join(audios_dir, f"{storyboard['id']}_narration.mp3")
    print(f"2️⃣ [Voz] Generando locución neuronal ({cfg['voice']}, rate: {cfg['voice_rate']})...")
    
    clean_audio_text = full_text.replace("’", "'").replace("“", '"').replace("”", '"').replace("—", "-").replace("–", "-")
    clean_audio_text = re.sub(r'[\r\n\t]+', ' ', clean_audio_text)
    clean_audio_text = re.sub(r'\s+', ' ', clean_audio_text).strip()

    audio_saved = False
    word_boundaries = []
    for attempt in range(3):
        try:
            word_boundaries = []
            comm = edge_tts.Communicate(clean_audio_text, cfg["voice"], rate=cfg["voice_rate"], pitch=cfg.get("voice_pitch", "-1Hz"), boundary="WordBoundary")
            with open(audio_path, "wb") as audio:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        audio.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        word_boundaries.append(chunk)
            if os.path.exists(audio_path) and os.path.getsize(audio_path) > 10000 and word_boundaries:
                audio_saved = True
                break
        except Exception as e:
            print(f"   ⚠️ Reintentando locución (intento {attempt+1}/3): {e}")
            await asyncio.sleep(2)

    if not audio_saved:
        raise RuntimeError("Fallo generando audio y tiempos de subtitulos con edge_tts tras 3 intentos.")

    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", audio_path]
    dur = float(subprocess.check_output(cmd).decode().strip())
    restore_caption_punctuation(word_boundaries, clean_audio_text)
    print(f"🎙️ Duración de narración lograda: {dur:.1f} segundos")

    # 3. Descarga multi-fuente escena por escena
    print("3️⃣ [Fuentes] Descargando el recurso exacto para cada frase del guion...")
    scene_assets = []
    
    # Directorio fallback si alguna fuente externa no tiene stock
    bg_dir = os.path.join(channel_dir, "backgrounds")
    fallback_vids = [os.path.join(bg_dir, f) for f in os.listdir(bg_dir) if f.endswith(".mp4")] if os.path.exists(bg_dir) else []

    for s in scenes:
        s_num = s.get("scene_num", len(scene_assets) + 1)
        s_type = s.get("source_type", "pixabay_video")
        s_query = s.get("search_query", topic)
        s_text = s.get("spoken_text", "")
        print(f"   🎬 Escena {s_num}: '{s_query}' [{s_type}] -> \"{s_text[:38]}...\"")

        # Ejecutar la cascada Try / Catch / Fallback comentada
        asset_info = await fetch_scene_asset_cascada(s_num, s_type, s_query, assets_dir, fallback_vids, topic, channel=channel)

        if asset_info:
            scene_assets.append((asset_info[0], asset_info[1]))
            source_label = asset_info[2] if len(asset_info) > 2 else "Stock"
            print(f"      ✅ Recurso {asset_info[0].upper()} asegurado vía [{source_label}] para la escena {s_num}")
        else:
            print(f"      ⚠️ No se pudo obtener recurso para escena {s_num}")

    num_scenes = len(scene_assets)
    hook_delay = 0.0
    hook_speed = max(0.5, min(2.0, float(hook_audio_speed or 1.0)))
    if float(hook_audio_seconds or 0.0) > 0 and num_scenes > 0 and scene_assets[0][0] == "video":
        try:
            has_a = subprocess.check_output(
                [
                    "ffprobe", "-v", "error", "-select_streams", "a",
                    "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                    scene_assets[0][1],
                ],
                text=True,
            ).strip()
            if has_a:
                clip_eff_dur = 0.0
                try:
                    _cd_out = subprocess.check_output(
                        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", scene_assets[0][1]],
                        text=True,
                    ).strip()
                    clip_eff_dur = float(_cd_out) / hook_speed
                except Exception:
                    clip_eff_dur = 0.0
                hook_delay = min(float(hook_audio_seconds), clip_eff_dur) if clip_eff_dur > 0 else float(hook_audio_seconds)
                try:
                    import struct, math
                    raw_pcm = subprocess.check_output(
                        [
                            "ffmpeg", "-v", "error", "-i", scene_assets[0][1],
                            "-af", "highpass=f=250,lowpass=f=3400,aresample=16000",
                            "-ac", "1", "-f", "s16le", "-",
                        ]
                    )
                    win = 4000  # 0.25s @ 16kHz
                    dbs = []
                    for pos in range(0, len(raw_pcm), 2 * win):
                        chunk = raw_pcm[pos:pos + 2 * win]
                        if len(chunk) < 200:
                            continue
                        samples = struct.unpack("<" + "h" * (len(chunk) // 2), chunk)
                        rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768.0
                        dbs.append(20.0 * math.log10(max(1e-6, rms)))
                    if dbs:
                        peak_db = max(dbs)
                        thresh = max(-32.0, peak_db - 9.0)
                        active = [idx for idx, db in enumerate(dbs) if db >= thresh]
                        if active:
                            speech_end = ((active[-1] + 1) * 0.25) / hook_speed
                            hook_delay = max(2.5, min(clip_eff_dur or 8.0, speech_end + 0.15))
                except Exception:
                    pass
                if scene1_duration is not None and float(scene1_duration) < hook_delay:
                    scene1_duration = hook_delay
                offset_ticks = int(round(hook_delay * 10_000_000))
                for wb in word_boundaries:
                    if "offset" in wb:
                        wb["offset"] = int(wb["offset"]) + offset_ticks
                dur = dur + hook_delay
                print(f"🔊 [Audio Hook] Fin de habla detectado en {hook_delay:.2f}s ({hook_speed:.2f}x); narración arranca enseguida.", flush=True)
        except Exception as exc:
            print(f"   ⚠️ [Audio Hook] No se pudo aplicar audio nativo ({exc}); usando solo narración.", flush=True)
            hook_delay = 0.0

    if scene1_duration is not None and num_scenes > 1 and 0 < float(scene1_duration) < dur:
        first_dur = float(scene1_duration)
        rest_dur = (dur - first_dur) / (num_scenes - 1)
        scene_durs = [first_dur] + [rest_dur] * (num_scenes - 1)
        print(f"\n4️⃣ [Montaje] Ensamblando {num_scenes} escenas (Escena 1: {first_dur:.2f}s, Escenas 2-{num_scenes}: {rest_dur:.2f}s c/u)...")
    else:
        cut_dur = dur / num_scenes
        scene_durs = [cut_dur] * num_scenes
        print(f"\n4️⃣ [Montaje] Ensamblando {num_scenes} escenas sincronizadas ({cut_dur:.2f}s c/u)...")

    # 4. Construcción del Filter Complex
    inputs = []
    filter_parts = []
    concat_inputs = []
    next_input_idx = 0

    def _probe_clip_dur(path):
        try:
            out = subprocess.check_output(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    path,
                ],
                text=True,
            ).strip()
            return float(out)
        except Exception:
            return 0.0

    for i in range(num_scenes):
        m_type, m_path = scene_assets[i]
        seg_dur = scene_durs[i]
        if m_type == "video":
            clip_dur = _probe_clip_dur(m_path) if i == 0 else 0.0
            eff_clip_dur = (clip_dur / hook_speed) if (i == 0 and clip_dur > 0) else clip_dur
            if i == 0 and 0.5 < eff_clip_dur < (seg_dur - 0.15):
                # Ping-pong (boomerang): two independent decoders (0->5s forward + 5->3s reverse) to avoid split+reverse deadlock
                idx_f = next_input_idx
                idx_r = next_input_idx + 1
                next_input_idx += 2
                inputs.extend(["-i", m_path, "-i", m_path])
                loop_extra = "" if (2.0 * clip_dur - 0.15) >= seg_dur else "loop=loop=-1:size=600:start=0,"
                filter_parts.append(
                    f"[{idx_f}:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    f"setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{i}_f];"
                    f"[{idx_r}:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    f"setsar=1,fps=30,format=yuv420p,reverse,trim=start=0.04,setpts=PTS-STARTPTS[v{i}_rb];"
                    f"[v{i}_f][v{i}_rb]concat=n=2:v=1:a=0,{loop_extra}"
                    f"trim=0:{seg_dur:.2f},setpts=PTS-STARTPTS[v{i}];"
                )
            else:
                in_idx = next_input_idx
                next_input_idx += 1
                inputs.extend(["-stream_loop", "-1", "-i", m_path])
                speed_v = f"setpts=PTS/{hook_speed:.4f}," if (i == 0 and abs(hook_speed - 1.0) > 1e-3) else ""
                filter_parts.append(
                    f"[{in_idx}:v]{speed_v}scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    f"setsar=1,fps=30,format=yuv420p,trim=0:{seg_dur:.2f},setpts=PTS-STARTPTS[v{i}];"
                )
        else:
            in_idx = next_input_idx
            next_input_idx += 1
            inputs.extend(["-loop", "1", "-t", f"{seg_dur:.2f}", "-i", m_path])
            filter_parts.append(
                f"[{in_idx}:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                f"zoompan=z='min(zoom+0.0016,1.25)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={int(seg_dur*30)}:s=1080x1920:fps=30,"
                f"setsar=1,fps=30,format=yuv420p,trim=0:{seg_dur:.2f},setpts=PTS-STARTPTS[v{i}];"
            )
        concat_inputs.append(f"[v{i}]")

    concat_str = "".join(concat_inputs) + f"concat=n={num_scenes}:v=1:a=0[bg_dynamic];"
    filter_parts.append(concat_str)

    # 5. Subtitulos sincronizados y marca discreta
    quote_str = storyboard.get("quote", f"The truth of {topic}")
    safe_title = storyboard.get("card_title", channel.upper())
    captions_path = os.path.join(txt_dir, f"{storyboard['id']}_captions.ass")
    write_caption_ass(captions_path, word_boundaries, dur, safe_title, storyboard["topic_label"], cfg["handle"], cfg["title_color"])
    escaped_captions = captions_path.replace("\\", "/").replace(":", "\\:")
    filter_parts.append(
        f"gradients=s=1080x1920:r=30:d={dur}:c0=black@0:c1=black@0.38:"
        "x0=0:y0=1320:x1=0:y1=1920:speed=0,format=rgba[shade];"
        f"[bg_dynamic][shade]overlay=shortest=1,ass=filename='{escaped_captions}'[final_v]"
    )

    audio_index = next_input_idx
    outro_index = next_input_idx + 1
    if hook_delay > 0:
        fade_d = min(0.30, hook_delay * 0.25)
        fade_start = max(0.0, hook_delay - fade_d)
        delay_ms = int(round((hook_delay + 0.10) * 1000))
        speed_a = f"atempo={hook_speed:.4f}," if abs(hook_speed - 1.0) > 1e-3 else ""
        audio_mix_filter = (
            f"[0:a]aresample=48000,aformat=channel_layouts=stereo,{speed_a}atrim=0:{hook_delay:.2f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={fade_start:.2f}:d={fade_d:.2f}[hook_a];"
            f"[{audio_index}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms}[narr_a];"
            f"[hook_a][narr_a]amix=inputs=2:duration=longest:normalize=0,apad,atrim=duration={dur},asetpts=PTS-STARTPTS[main_a];"
        )
    else:
        audio_mix_filter = (
            f"[{audio_index}:a]aresample=48000,aformat=channel_layouts=stereo,apad,"
            f"atrim=duration={dur},asetpts=PTS-STARTPTS[main_a];"
        )
    filter_parts.append(
        f";[final_v]fps=30,tpad=stop_mode=clone:stop_duration=1,trim=duration={dur},setpts=PTS-STARTPTS[main_v];"
        f"{audio_mix_filter}"
        f"[{outro_index}:v]scale=1080:1920,setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[outro_v];"
        f"[{outro_index}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[outro_a];"
        "[main_v][main_a][outro_v][outro_a]concat=n=2:v=1:a=1[complete_v][complete_a]"
    )
    full_filter = "".join(filter_parts)
    output_video = os.path.join(output_dir, f"{storyboard['id']}_short.mp4")

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-i", audio_path,
        "-i", outro_path,
        "-filter_complex", full_filter,
        "-map", "[complete_v]",
        "-map", "[complete_a]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        output_video
    ]

    print(f"5️⃣ [Render] Exportando Short Full HD 1080x1920 ({dur:.1f}s + cierre de 4s)...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("❌ Error FFmpeg:", res.stderr[-800:])
        raise RuntimeError("Fallo en render FFmpeg")

    # Guardar en catálogo
    catalog_item = {
        "id": storyboard["id"],
        "title": storyboard.get("title", f"{topic} #shorts"),
        "card_title": safe_title,
        "topic_label": storyboard["topic_label"],
        "narration": full_text,
        "quote": quote_str,
        "tags": storyboard.get("tags", ["shorts", channel]),
        "scenes": scenes
    }
    catalog.append(catalog_item)
    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False)

    v_size = round(os.path.getsize(output_video) / 1024 / 1024, 1)
    print(f"\n🎉 ¡PRODUCCIÓN COMPLETA CON ÉXITO!")
    print(f"📁 Video: {output_video} ({dur + 4:.1f}s, {v_size} MB)")
    print(f"🎯 6 Fuentes sincronizadas al guion 100%!")

    if do_upload:
        upload_short_to_youtube(channel, output_video, catalog_item, privacy=privacy)

    return output_video


def ensure_youtube_token(channel, force_reauth=False):
    """Verifica que exista token.pickle para el canal; si no existe o force_reauth=True, abre el navegador para autorizar."""
    import pickle
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    channel_dir = os.path.join(BASE_DIR, "channels", channel)
    token_file = os.path.join(channel_dir, "token.pickle")
    client_secret = os.path.join(BASE_DIR, "client_secret.com.json")
    scopes = [
        "https://www.googleapis.com/auth/youtube",
        "https://www.googleapis.com/auth/youtube.upload"
    ]

    creds = None
    if not force_reauth and os.path.exists(token_file):
        try:
            with open(token_file, "rb") as f:
                creds = pickle.load(f)
        except Exception:
            creds = None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            with open(token_file, "wb") as f:
                pickle.dump(creds, f)
        except Exception:
            creds = None

    if not creds or not creds.valid:
        print("\n" + "=" * 65)
        print(f"🔐 VINCULANDO CANAL DE YOUTUBE: {channel.upper()}")
        print("👉 Se abrirá tu navegador. Elegí la cuenta de Google y el canal correspondiente.")
        print("=" * 65)
        flow = InstalledAppFlow.from_client_secrets_file(client_secret, scopes)
        creds = flow.run_local_server(port=0)
        with open(token_file, "wb") as f:
            pickle.dump(creds, f)
        try:
            yt = build("youtube", "v3", credentials=creds)
            r = yt.channels().list(part="snippet", mine=True).execute()
            items = r.get("items", [])
            if items:
                ch_title = items[0]["snippet"]["title"]
                ch_handle = items[0]["snippet"].get("customUrl", "")
                print(f"\n🎉 ¡ÉXITO! Canal conectado: {ch_title} ({ch_handle})")
        except Exception:
            pass
        print(f"💾 Credenciales guardadas en: {token_file}\n")

    return creds


def upload_short_to_youtube(channel, video_path, item, privacy="private"):
    """Sube el Short generado directamente al canal de YouTube correspondiente."""
    from datetime import datetime
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    cfg = CHANNEL_CONFIG.get(channel, CHANNEL_CONFIG["cosmobite"])
    channel_dir = os.path.join(BASE_DIR, "channels", channel)
    progress_file = os.path.join(channel_dir, "upload_progress_pro.json")

    print(f"\n6️⃣ [YouTube] Conectando con {cfg['handle']} para subir video ({privacy.upper()})...")
    try:
        creds = ensure_youtube_token(channel)
        youtube = build("youtube", "v3", credentials=creds)

        description = (
            f"{item.get('narration', '')}\n\n"
            f"\"{item.get('quote', '')}\"\n\n"
            f"Subscribe to {cfg['handle']} for daily shorts!\n"
            f"#shorts #{channel}"
        )

        body = {
            "snippet": {
                "title": item["title"][:100],
                "description": description,
                "tags": item.get("tags", ["shorts", channel]),
                "categoryId": "28" if channel == "cosmobite" else ("27" if channel == "mythosbite" else "25")
            },
            "status": {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": False
            }
        }

        media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
        req = youtube.videos().insert(part=",".join(body.keys()), body=body, media_body=media)

        resp = None
        while resp is None:
            status, resp = req.next_chunk()
            if status:
                print(f"   📤 Subiendo: {int(status.progress() * 100)}%")

        yt_id = resp.get("id")
        yt_url = f"https://youtube.com/shorts/{yt_id}"
        print(f"   🚀 ¡SUBIDO A YOUTUBE CON ÉXITO!: {yt_url}")

        progress = {}
        if os.path.exists(progress_file):
            try:
                with open(progress_file, "r", encoding="utf-8") as f:
                    progress = json.load(f)
            except Exception:
                progress = {}

        progress[item["id"]] = {
            "id": item["id"],
            "title": item["title"],
            "youtube_id": yt_id,
            "url": yt_url,
            "privacy": privacy,
            "uploaded_at": datetime.now().isoformat(),
            "status": "uploaded"
        }
        with open(progress_file, "w", encoding="utf-8") as f:
            json.dump(progress, f, indent=2, ensure_ascii=False)

        return yt_url
    except Exception as err:
        print(f"   ❌ Error al subir a YouTube: {err}")
        return None


def upload_last_rendered(channel, privacy="private"):
    """Sube el último video generado en el catálogo del canal sin volver a renderizar."""
    channel_dir = os.path.join(BASE_DIR, "channels", channel)
    videos_dir = os.path.join(BASE_DIR, "nuevos_videos", channel, "videos")
    legacy_dir = os.path.join(channel_dir, "output")
    catalog_path = os.path.join(channel_dir, "catalog.json" if channel != "cosmobite" else "catalog_50s.json")
    if not os.path.exists(catalog_path):
        print(f"❌ No existe catálogo en {catalog_path}")
        return
    with open(catalog_path, "r", encoding="utf-8") as f:
        catalog = json.load(f)
    if not catalog:
        print("❌ El catálogo está vacío.")
        return
    last_item = catalog[-1]
    video_path = os.path.join(videos_dir, f"{last_item['id']}_short.mp4")
    if not os.path.exists(video_path):
        video_path = os.path.join(legacy_dir, f"{last_item['id']}_short.mp4")
    if not os.path.exists(video_path):
        print(f"❌ No se encontró el archivo de video: {video_path}")
        return
    upload_short_to_youtube(channel, video_path, last_item, privacy=privacy)


def main():
    parser = argparse.ArgumentParser(description="Auto Director Pro (6 Fuentes Sincronizadas + YouTube Upload)")
    parser.add_argument("--channel", type=str, default="cosmobite", help="Canal: cosmobite (o cosmo), mythosbite, cryptobite")
    parser.add_argument("--topic", type=str, default="", help="Tema del video")
    parser.add_argument("--duration", type=int, default=50, help="Duración objetivo en segundos (default: 50)")
    parser.add_argument("--upload", action="store_true", help="Subir automáticamente a YouTube al terminar el render")
    parser.add_argument("--upload-last", action="store_true", help="Subir únicamente el último video ya generado del canal")
    parser.add_argument("--connect", action="store_true", help="Vincular/autorizar el canal de YouTube en el navegador")
    parser.add_argument("--privacy", type=str, default="private", choices=["private", "unlisted", "public"], help="Privacidad en YouTube (default: private)")
    args = parser.parse_args()

    ch = args.channel.lower().strip()
    if "cosmo" in ch:
        channel = "cosmobite"
    elif "myth" in ch:
        channel = "mythosbite"
    elif "crypto" in ch:
        channel = "cryptobite"
    else:
        channel = ch

    if args.connect:
        ensure_youtube_token(channel, force_reauth=True)
        return

    if args.upload_last:
        upload_last_rendered(channel, privacy=args.privacy)
        return

    topic = args.topic.strip()
    if not topic:
        if channel == "cosmobite":
            topic = "El Monstruoso Agujero Negro TON 618 y el Fin del Tiempo"
        elif channel == "cryptobite":
            topic = "La Psicologia del Dinero Silencioso"
        else:
            topic = "El Minotauro en el Laberinto de Creta"
        print(f"ℹ️ No se especificó tema. Usando tema estelar: '{topic}'")

    asyncio.run(produce_short_pro(channel, topic, target_duration=args.duration, do_upload=args.upload, privacy=args.privacy))

if __name__ == "__main__":
    main()
