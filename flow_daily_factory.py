#!/usr/bin/env python3
"""
Fábrica diaria local de Shorts con inicio cinemático de 5 segundos de Google Flow (Veo 3.1 Lite).

Funciona de forma 100% independiente a tu bot de Azure:
  - Todos los días produce 1 Short completo por canal (cosmobite, mythosbite, cryptobite = 3/día)
    con el mismo pipeline de auto_director_pro + Azure OpenAI + viral_intel, pero con Escena 1
    de 5.0 segundos generada en Google Flow (10 créditos/clip = 30 créditos/día ≈ 900/mes).
  - Es idempotente: se puede disparar varias veces al día (mañana, tarde, noche, al iniciar sesión);
    si los 3 videos de hoy ya están hechos, termina al instante sin gastar créditos. Si falta alguno,
    solo genera el que falta.
  - Guarda todo ordenado en lotes_flow/mensual/YYYY-MM/<canal>/ con manifest.json listo para subir
    una vez al mes con `upload-month` (1 video por día por canal en horarios aparte de Azure:
    18:30 MythosBite, 19:00 CosmoBite, 19:30 CryptoBite UTC-3).

Comandos:
  python flow_daily_factory.py run-today
  python flow_daily_factory.py status
  python flow_daily_factory.py upload-month --month 2026-11 --dry-run
  python flow_daily_factory.py upload-month --month 2026-11
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flow_hook_bot as fhb  # noqa: E402
from autopilot.policy import CHANNELS, similar_title  # noqa: E402

LOCAL_TZ = timezone(timedelta(hours=-3))
MENSUAL_DIR = ROOT / "lotes_flow" / "mensual"
STATE_PATH = MENSUAL_DIR / "factory_state.json"
LOCK_PATH = MENSUAL_DIR / ".factory.lock"


def set_output_subdir(subdir: str) -> None:
    """Permite apuntar la fábrica a lotes_flow/<subdir> con su propio estado y lock."""
    global MENSUAL_DIR, STATE_PATH, LOCK_PATH
    clean = (subdir or "mensual").strip().strip("/\\") or "mensual"
    MENSUAL_DIR = ROOT / "lotes_flow" / clean
    STATE_PATH = MENSUAL_DIR / "factory_state.json"
    LOCK_PATH = MENSUAL_DIR / ".factory.lock"

UPLOAD_CHANNEL_CFG: dict[str, dict[str, Any]] = {
    "mythosbite": {
        "handle": "@mythosbite",
        "categoryId": "27",
        "hour_art": 18,
        "minute_art": 30,
        "footer": "Subscribe to @MythosBite for daily dark mythology & ancient legends!",
        "default_tags": ["shorts", "mythology", "folklore", "legends", "ancienthistory", "mythosbite"],
    },
    "cosmobite": {
        "handle": "@cosmobite60",
        "categoryId": "28",
        "hour_art": 19,
        "minute_art": 0,
        "footer": "Subscribe to @CosmoBite60 for daily deep-space & astrophysics Shorts!",
        "default_tags": ["shorts", "space", "astronomy", "universe", "astrophysics", "cosmobite"],
    },
    "cryptobite": {
        "handle": "@cryptobite60",
        "categoryId": "27",
        "hour_art": 19,
        "minute_art": 30,
        "footer": "Subscribe to @CryptoBite60 for daily crypto, Bitcoin & finance Shorts!",
        "default_tags": ["shorts", "crypto", "bitcoin", "finance", "blockchain", "cryptobite"],
    },
}


def now_local() -> datetime:
    return datetime.now(LOCAL_TZ)


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class _ProcessLock:
    def __init__(self, path: Path):
        self.path = path
        self.fh = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+b")
        self.fh.seek(0)
        self.fh.write(b"1")
        self.fh.flush()
        self.fh.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.fh.close()
            self.fh = None
            raise RuntimeError("Ya hay otra instancia de flow_daily_factory corriendo.") from exc
        return self

    def __exit__(self, *args):
        if self.fh is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.fh.close()
            self.fh = None


def load_state() -> dict[str, Any]:
    data = _load_json(STATE_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("days", {})
    data.setdefault("used_topics", {ch: [] for ch in CHANNELS})
    for ch in CHANNELS:
        data["used_topics"].setdefault(ch, [])
    return data


def save_state(state: dict[str, Any]) -> None:
    _save_json(STATE_PATH, state)


def collect_known_titles(channel: str, state: dict[str, Any]) -> list[str]:
    titles: list[str] = list(state.get("used_topics", {}).get(channel, []))
    ch_dir = ROOT / "channels" / channel
    for cat_name in ("catalog.json", "catalog_50s.json"):
        rows = _load_json(ch_dir / cat_name, [])
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    for k in ("title", "topic", "card_title"):
                        if row.get(k):
                            titles.append(str(row[k]))
    if channel == "cryptobite":
        rows = _load_json(ROOT / "catalog.json", [])
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("title"):
                    titles.append(str(row["title"]))
    for day_map in (state.get("days") or {}).values():
        entry = (day_map or {}).get(channel)
        if isinstance(entry, dict):
            for k in ("topic", "title"):
                if entry.get(k):
                    titles.append(str(entry[k]))
    # También deduplicar contra las otras fábricas locales (mensual, stickman_3dias, fruit_3dias, pixar_3dias) y el ledger global
    for other_sub in ("mensual", "stickman_3dias", "fruit_3dias", "pixar_3dias"):
        other_state_path = ROOT / "lotes_flow" / other_sub / "factory_state.json"
        if other_state_path.resolve() == STATE_PATH.resolve():
            continue
        other_state = _load_json(other_state_path, {})
        if isinstance(other_state, dict):
            for t in (other_state.get("used_topics") or {}).get(channel, []) or []:
                if t:
                    titles.append(str(t))
            for day_map in (other_state.get("days") or {}).values():
                entry = (day_map or {}).get(channel)
                if isinstance(entry, dict):
                    for k in ("topic", "title"):
                        if entry.get(k):
                            titles.append(str(entry[k]))
    for row in fhb.load_ledger():
        if isinstance(row, dict) and row.get("channel") == channel and row.get("topic"):
            titles.append(str(row["topic"]))
    return list(dict.fromkeys(t.strip() for t in titles if str(t).strip()))


def _clean_azure_flow_flags(account: str, container: str, channel: str) -> list[dict[str, Any]]:
    """Lee la cola viral de Azure en modo seguro (limpia flow_hook_blob residual si existiera)."""
    queue_blob = f"viral_intel/{channel}/ideas_queue.json"
    queue = fhb._az_blob_download_json(account, container, queue_blob)
    if not isinstance(queue, list):
        return []
    changed = False
    for row in queue:
        if isinstance(row, dict) and any(k in row for k in ("flow_hook_blob", "flow_hook_seconds", "flow_hook_prompt")):
            row.pop("flow_hook_blob", None)
            row.pop("flow_hook_seconds", None)
            row.pop("flow_hook_prompt", None)
            changed = True
    if changed:
        try:
            fhb._az_blob_upload_json(account, container, queue_blob, queue)
        except Exception:
            pass
    return queue


def pick_next_topic(
    channel: str,
    known: list[str],
    *,
    account_name: str = "ytp3dzadlrijn7uw",
    container: str = "autopilot",
    prefer_cached_clips: bool = True,
) -> dict[str, Any]:
    """Elige un tema viral deduplicado para el canal (prioriza clips Flow ya cacheados si existen, luego cola viral, luego LLM)."""
    # 1. Buscar en cola viral de Azure (sin alterar el trabajo de Azure)
    queue = _clean_azure_flow_flags(account_name, container, channel)

    if prefer_cached_clips:
        cache_dir = ROOT / "lotes_flow" / "azure_hooks" / channel
        if cache_dir.is_dir():
            cached_mp4s = sorted(cache_dir.glob("*_flow_*.mp4"))
            for item in queue:
                if not isinstance(item, dict) or item.get("used"):
                    continue
                topic = str(item.get("topic") or "").strip()
                if not topic or any(similar_title(topic, t) for t in known):
                    continue
                slug = fhb._slugify(topic)
                for mp4 in cached_mp4s:
                    if mp4.name.startswith(slug) and mp4.stat().st_size > 100_000:
                        return {
                            "topic": topic,
                            "hook": str(item.get("hook") or ""),
                            "angle": str(item.get("angle") or ""),
                            "title_hint": str(item.get("title") or ""),
                            "cached_clip": mp4,
                            "source": "azure_viral_queue_cached_clip",
                        }

    # 2. Siguiente mejor idea de la cola viral de Azure (eligiendo desde el fondo/top libre para no pisar a Azure)
    candidates: list[tuple[float, dict[str, Any]]] = []
    for item in queue:
        if not isinstance(item, dict) or item.get("used") or item.get("skipped_duplicate"):
            continue
        topic = str(item.get("topic") or "").strip()
        title = str(item.get("title") or "").strip()
        if not topic:
            continue
        if any(similar_title(topic, t) or (title and similar_title(title, t)) for t in known):
            continue
        candidates.append((float(item.get("estimated_viral_score") or 0), item))
    if candidates:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        # Pick the 2nd highest when >= 4 exist so Azure's top pick and local Flow pick don't collide the same morning.
        chosen = candidates[min(1, len(candidates) - 1)][1] if len(candidates) >= 4 else candidates[0][1]
        return {
            "topic": str(chosen["topic"]).strip(),
            "hook": str(chosen.get("hook") or ""),
            "angle": str(chosen.get("angle") or ""),
            "title_hint": str(chosen.get("title") or ""),
            "source": "azure_viral_queue",
        }

    # 3. Fallback: generar 1 tema fresco deduplicado con Azure OpenAI
    from viral_intel.llm import LLMClient

    niche_desc = {
        "cosmobite": "deep space, astrophysics, black holes, exoplanets, and mind-blowing cosmic phenomena",
        "mythosbite": "world mythology, ancient gods, folklore, dark legends, and epic monsters",
        "cryptobite": "Bitcoin, cryptocurrency history, market psychology, monetary systems, and macro finance",
    }[channel]
    llm = LLMClient()
    forbidden = known[-80:]
    res = llm.complete(
        f"Propose ONE fresh, highly clickable YouTube Shorts topic in English for channel {channel} ({niche_desc}).\n"
        f"Forbidden existing topics/titles (do NOT repeat or rephrase): {json.dumps(forbidden, ensure_ascii=False)}\n"
        "Return JSON with keys: topic, hook, angle.",
        system="You are a viral YouTube Shorts strategist. Return ONLY valid JSON.",
        expect_json=True,
        temperature=0.7,
        max_tokens=250,
    )
    obj = res.get("json") if isinstance(res, dict) else None
    if isinstance(obj, dict) and str(obj.get("topic") or "").strip():
        return {
            "topic": str(obj["topic"]).strip(),
            "hook": str(obj.get("hook") or ""),
            "angle": str(obj.get("angle") or ""),
            "source": "azure_openai_fallback",
        }
    raise RuntimeError(f"No se pudo obtener un tema nuevo para {channel}")


def is_channel_done_for_day(state: dict[str, Any], day_str: str, channel: str) -> bool:
    entry = (state.get("days", {}).get(day_str) or {}).get(channel)
    if not isinstance(entry, dict):
        return False
    mp4 = Path(str(entry.get("video_mp4") or ""))
    return entry.get("status") == "done" and mp4.is_file() and mp4.stat().st_size > 500_000


def produce_one_for_day(
    channel: str,
    day_str: str,
    state: dict[str, Any],
    *,
    model: str = "veo-lite",
    scene1_duration: float = 7.0,
    max_credits: int = 20,
    account_name: str = "ytp3dzadlrijn7uw",
    container: str = "autopilot",
    explicit_topic: str | None = None,
    explicit_clip: Path | None = None,
    hook_style: str = "stickman_viral",
) -> dict[str, Any]:
    month_str = day_str[:7]
    ch_dir = MENSUAL_DIR / month_str / channel
    clips_dir = ch_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = ch_dir / "manifest.json"

    known = collect_known_titles(channel, state)
    if explicit_topic:
        idea = {"topic": explicit_topic, "hook": "", "angle": "", "source": "manual"}
    else:
        idea = pick_next_topic(channel, known, account_name=account_name, container=container)

    topic = idea["topic"]
    slug = fhb._slugify(topic)
    clip_dest = clips_dir / f"{day_str}_{slug}_flow_{model.replace('.', '_')}.mp4"
    video_name = f"{day_str}_{slug}_flow5s_short.mp4"

    cached = explicit_clip or idea.get("cached_clip")
    if cached and Path(cached).is_file() and Path(cached).stat().st_size > 100_000:
        if not clip_dest.is_file() or clip_dest.stat().st_size < 100_000:
            shutil.copyfile(Path(cached), clip_dest)
        prompt = f"(reutilizado de {Path(cached).name})"
        print(f"  ♻️ [{channel}] Reutilizando clip Flow existente (0 créditos): {clip_dest.name}", flush=True)
    else:
        prompt = fhb.build_hook_prompt(
            channel,
            topic,
            aspect="9:16",
            viral_hook=idea.get("hook", ""),
            angle=idea.get("angle", ""),
            hook_style=hook_style,
        )
        fhb.generate_flow_clip(
            prompt,
            clip_dest,
            model=model,
            aspect="9:16",
            max_credits=max_credits,
        )

    clip_dur = fhb.probe_duration(clip_dest)

    scene2_dest: Path | None = None
    hook_audio_seconds = 0.0
    target_duration = 50
    if hook_style == "fruit_viral":
        hook_audio_seconds = 6.0
        target_duration = 38
        s2_prompt = fhb.build_scene2_prompt(channel, topic, prompt, aspect="9:16")
        scene2_dest = clips_dir / f"{day_str}_{slug}_scene2_flow_{model.replace('.', '_')}.mp4"
        fhb.generate_flow_clip(
            s2_prompt,
            scene2_dest,
            model=model,
            aspect="9:16",
            max_credits=max_credits,
        )
    elif hook_style == "pixar_viral":
        hook_audio_seconds = 6.0
        target_duration = 34

    from viral_intel.ideator import render_idea_with_bot
    from viral_intel.llm import LLMClient

    print(
        f"🎥 [{channel}] Renderizando Short completo (inicio Flow = {scene1_duration:.1f}s de clip {clip_dur:.2f}s): {topic}",
        flush=True,
    )
    llm = LLMClient()
    rendered = render_idea_with_bot(
        channel,
        topic,
        target_duration=target_duration,
        scene1_duration=scene1_duration,
        llm=llm,
        hook_clip=clip_dest,
        hook_variant=0,
        output_dir=ch_dir,
        output_name=video_name,
        hook_audio_seconds=hook_audio_seconds,
        scene2_clip=scene2_dest,
    )
    vid_dur = fhb.probe_duration(rendered)
    size_mb = round(rendered.stat().st_size / (1024 * 1024), 2)

    cat_file = ROOT / "channels" / channel / ("catalog_50s.json" if channel == "cosmobite" else "catalog.json")
    cat_meta: dict[str, Any] = {}
    cat_rows = _load_json(cat_file, [])
    if isinstance(cat_rows, list) and cat_rows:
        last_cat = cat_rows[-1]
        if isinstance(last_cat, dict):
            cat_meta = {
                "title": last_cat.get("title", f"{topic} #shorts"),
                "card_title": last_cat.get("card_title", ""),
                "topic_label": last_cat.get("topic_label", ""),
                "narration": last_cat.get("narration", ""),
                "quote": last_cat.get("quote", ""),
                "tags": last_cat.get("tags", []),
            }

    entry = {
        "date": day_str,
        "month": month_str,
        "channel": channel,
        "status": "done",
        "topic": topic,
        "title": cat_meta.get("title") or idea.get("title_hint") or f"{topic} #shorts",
        "card_title": cat_meta.get("card_title", ""),
        "topic_label": cat_meta.get("topic_label", ""),
        "narration": cat_meta.get("narration", ""),
        "quote": cat_meta.get("quote", ""),
        "tags": cat_meta.get("tags", []),
        "model": model,
        "scene1_duration": scene1_duration,
        "hook_prompt": prompt,
        "hook_clip": str(clip_dest.resolve()),
        "clip_duration": round(clip_dur, 2),
        "video_mp4": str(rendered.resolve()),
        "video_duration": round(vid_dur, 2),
        "size_mb": size_mb,
        "source": idea.get("source", ""),
        "created_at": now_local().isoformat(),
        "uploaded": False,
        "youtube_id": None,
        "publish_at": None,
    }

    manifest = _load_json(manifest_path, [])
    if not isinstance(manifest, list):
        manifest = []
    manifest = [m for m in manifest if not (isinstance(m, dict) and m.get("date") == day_str)]
    manifest.append(entry)
    manifest.sort(key=lambda m: str(m.get("date", "")))
    _save_json(manifest_path, manifest)

    state.setdefault("days", {}).setdefault(day_str, {})[channel] = {
        "status": "done",
        "topic": topic,
        "title": entry["title"],
        "video_mp4": entry["video_mp4"],
        "created_at": entry["created_at"],
    }
    used_list = state.setdefault("used_topics", {}).setdefault(channel, [])
    for txt in (topic, entry["title"]):
        if txt and txt not in used_list:
            used_list.append(txt)
    save_state(state)

    fhb.append_ledger({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "daily-factory-5s",
        "date": day_str,
        "channel": channel,
        "topic": topic,
        "title": entry["title"],
        "model": model,
        "scene1_duration": scene1_duration,
        "hook_clip": entry["hook_clip"],
        "video_mp4": entry["video_mp4"],
        "video_duration": entry["video_duration"],
    })
    print(f"✅ [{channel}] LISTO ({day_str}): {rendered.name} ({vid_dur:.2f}s | {size_mb} MB)", flush=True)
    return entry


def cmd_run_today(args: argparse.Namespace) -> int:
    day_str = args.date or now_local().date().isoformat()
    channels = list(CHANNELS) if args.channel == "all" else [args.channel]

    with _ProcessLock(LOCK_PATH):
        state = load_state()
        pending = [ch for ch in channels if args.force or not is_channel_done_for_day(state, day_str, ch)]
        if not pending:
            print(f"✅ [{day_str}] Los {len(channels)} canales ya tienen su video Flow 5s de hoy. Nada que hacer.", flush=True)
            return 0

        print(f"🚀 [{day_str}] Faltan {len(pending)}/{len(channels)} canales hoy: {', '.join(pending)}", flush=True)
        errors = 0
        for ch in pending:
            try:
                produce_one_for_day(
                    ch,
                    day_str,
                    state,
                    model=args.model,
                    scene1_duration=float(args.scene1_duration),
                    max_credits=int(args.max_credits),
                    account_name=args.account_name,
                    container=args.container,
                    hook_style=args.hook_style,
                )
            except Exception as exc:
                errors += 1
                print(f"❌ [{ch}] Falló hoy ({day_str}): {exc}", flush=True)
        return 0 if errors == 0 else 1


def cmd_backfill(args: argparse.Namespace) -> int:
    today = now_local().date()
    days_count = max(1, int(args.days))
    if args.since:
        start_date = datetime.strptime(args.since, "%Y-%m-%d").date()
        total_days = (today - start_date).days + 1
        dates = [(start_date + timedelta(days=i)).isoformat() for i in range(max(0, total_days))]
    else:
        dates = [(today - timedelta(days=offset)).isoformat() for offset in range(days_count - 1, -1, -1)]

    channels = list(CHANNELS) if args.channel == "all" else [args.channel]

    with _ProcessLock(LOCK_PATH):
        state = load_state()
        plan: list[tuple[str, list[str]]] = []
        total_pending = 0
        for day_str in dates:
            pending = [ch for ch in channels if args.force or not is_channel_done_for_day(state, day_str, ch)]
            if pending:
                plan.append((day_str, pending))
                total_pending += len(pending)

        if not plan:
            print(f"✅ Todos los días del rango ({dates[0]} .. {dates[-1]}) ya están completos.", flush=True)
            return 0

        print(
            f"📅 Backfill Flow 5s ({dates[0]} .. {dates[-1]}): {len(plan)} días con pendientes ({total_pending} videos en total).",
            flush=True,
        )
        if args.dry_run:
            for day_str, pending in plan:
                print(f"  [dry-run] {day_str}: {', '.join(pending)}", flush=True)
            return 0

        errors = 0
        done_now = 0
        for day_str, pending in plan:
            print(f"\n🚀 [{day_str}] Generando {len(pending)}/{len(channels)} canales: {', '.join(pending)}", flush=True)
            for ch in pending:
                try:
                    produce_one_for_day(
                        ch,
                        day_str,
                        state,
                        model=args.model,
                        scene1_duration=float(args.scene1_duration),
                        max_credits=int(args.max_credits),
                        account_name=args.account_name,
                        container=args.container,
                        hook_style=args.hook_style,
                    )
                    done_now += 1
                except Exception as exc:
                    errors += 1
                    msg = str(exc)
                    print(f"❌ [{ch}] Falló ({day_str}): {msg}", flush=True)
                    lowered = msg.lower()
                    if any(k in lowered for k in ("auth_error", "credit_error", "not signed in", "auth login", "insufficient credit")):
                        print("⛔ Deteniendo backfill para evitar reintentos fallidos (revisar sesión/créditos de Flow).", flush=True)
                        return 1
        print(f"\n🏁 Backfill terminado: {done_now} generados, {errors} errores.", flush=True)
        return 0 if errors == 0 else 1


def cmd_status(args: argparse.Namespace) -> int:
    state = load_state()
    today = now_local().date().isoformat()
    month = args.month or today[:7]
    print(f"Fecha local (UTC-3): {today} | Mes: {month}")
    print("\n== Estado de HOY ==")
    for ch in CHANNELS:
        done = is_channel_done_for_day(state, today, ch)
        entry = (state.get("days", {}).get(today) or {}).get(ch) or {}
        mark = "✅ LISTO" if done else "⏳ PENDIENTE"
        print(f"  {ch:11s}: {mark}  {entry.get('title', '')}")

    print(f"\n== Acumulado del mes {month} (listos para subir) ==")
    for ch in CHANNELS:
        manifest = _load_json(MENSUAL_DIR / month / ch / "manifest.json", [])
        total = len(manifest)
        uploaded = sum(1 for m in manifest if isinstance(m, dict) and m.get("uploaded"))
        print(f"  {ch:11s}: {total} videos generados ({total - uploaded} pendientes de subir, {uploaded} subidos)")
    return 0


def _build_yt_client(channel: str):
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    token_path = ROOT / "channels" / channel / "token.pickle"
    with open(token_path, "rb") as fh:
        creds = pickle.load(fh)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        with open(token_path, "wb") as fh:
            pickle.dump(creds, fh)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    res = yt.channels().list(part="snippet,contentDetails", mine=True).execute()
    items = res.get("items") or []
    if len(items) != 1:
        raise RuntimeError(f"{channel}: expected 1 channel, got {len(items)}")
    ch_item = items[0]
    custom_url = (ch_item["snippet"].get("customUrl") or "").lower()
    expected = UPLOAD_CHANNEL_CFG[channel]["handle"]
    if custom_url != expected:
        raise RuntimeError(f"{channel}: token apunta a {custom_url}, esperado {expected}")
    return yt, ch_item


def _fetch_channel_video_info(yt, uploads_playlist_id: str) -> tuple[set[str], list[str]]:
    vid_ids: list[str] = []
    token = None
    while True:
        r = yt.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_playlist_id,
            maxResults=50,
            pageToken=token,
        ).execute()
        vid_ids.extend(x["contentDetails"]["videoId"] for x in r.get("items", []))
        token = r.get("nextPageToken")
        if not token:
            break
    taken_slots: set[str] = set()
    titles: list[str] = []
    for i in range(0, len(vid_ids), 50):
        resp = yt.videos().list(part="snippet,status", id=",".join(vid_ids[i : i + 50])).execute()
        for item in resp.get("items", []):
            t = (item.get("snippet") or {}).get("title")
            if t:
                titles.append(t)
            pub = (item.get("status") or {}).get("publishAt")
            if pub:
                taken_slots.add(pub[:16])
    return taken_slots, titles


def _next_free_slot(
    taken_slots: set[str],
    start_date: datetime,
    hour_art: int,
    minute_art: int,
) -> tuple[str, datetime]:
    cur = start_date.replace(hour=hour_art, minute=minute_art, second=0, microsecond=0)
    min_allowed = now_local() + timedelta(hours=2)
    while True:
        if cur >= min_allowed:
            utc_iso = cur.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if utc_iso[:16] not in taken_slots:
                taken_slots.add(utc_iso[:16])
                return utc_iso, cur
        cur += timedelta(days=1)


def cmd_upload_month(args: argparse.Namespace) -> int:
    from googleapiclient.http import MediaFileUpload

    month = args.month or now_local().strftime("%Y-%m")
    channels = list(CHANNELS) if args.channel == "all" else [args.channel]
    start_dt = (
        datetime.strptime(args.start_date, "%Y-%m-%d").replace(tzinfo=LOCAL_TZ)
        if args.start_date
        else (now_local() + timedelta(days=1))
    )

    for ch in channels:
        ch_start_dt = start_dt
        manifest_path = MENSUAL_DIR / month / ch / "manifest.json"
        manifest = _load_json(manifest_path, [])
        pending = [m for m in manifest if isinstance(m, dict) and not m.get("uploaded")]
        if not pending:
            print(f"[{ch}] No hay videos pendientes de subir para {month}.", flush=True)
            continue

        cfg = UPLOAD_CHANNEL_CFG[ch]
        yt, ch_item = _build_yt_client(ch)
        uploads_pl = ch_item["contentDetails"]["relatedPlaylists"]["uploads"]
        taken_slots, yt_titles = _fetch_channel_video_info(yt, uploads_pl)

        print(
            f"\n================ SUBIDA MENSUAL: {ch.upper()} ({len(pending)} videos | horario {cfg['hour_art']:02d}:{cfg['minute_art']:02d} UTC-3) ================",
            flush=True,
        )
        for item in pending:
            video_path = Path(str(item.get("video_mp4") or ""))
            if not video_path.is_file():
                print(f"  ⚠️ Falta archivo MP4, omitiendo: {video_path}", flush=True)
                continue
            title = str(item.get("title") or f"{item.get('topic', ch)} #shorts")[:100]
            if any(similar_title(title, existing) for existing in yt_titles):
                print(f"  ⏭️ Ya existe un título muy similar en YouTube, omitiendo: {title}", flush=True)
                continue

            publish_utc, publish_local = _next_free_slot(taken_slots, ch_start_dt, cfg["hour_art"], cfg["minute_art"])
            ch_start_dt_next = publish_local + timedelta(days=1)
            if args.dry_run:
                print(f"  [dry-run] {video_path.name} -> {publish_local.strftime('%Y-%m-%d %H:%M UTC-3')} | {title}", flush=True)
                ch_start_dt = ch_start_dt_next
                continue

            tags = [str(t)[:20] for t in (item.get("tags") or cfg["default_tags"]) if str(t).strip()][:15]
            narration = str(item.get("narration") or "")
            quote = str(item.get("quote") or "")
            desc = f"{narration}\n\n\"{quote}\"\n\n{cfg['footer']}\n#shorts #{ch}\n[flow-daily:{item.get('date')}]"
            body = {
                "snippet": {
                    "title": title,
                    "description": desc[:4800],
                    "tags": tags,
                    "categoryId": cfg["categoryId"],
                },
                "status": {
                    "privacyStatus": "private",
                    "publishAt": publish_utc,
                    "selfDeclaredMadeForKids": False,
                },
            }
            print(f"  📤 Subiendo {video_path.name} -> programar {publish_local.strftime('%Y-%m-%d %H:%M UTC-3')}...", flush=True)
            media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True, mimetype="video/mp4")
            req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            vid_id = resp.get("id")
            item["uploaded"] = True
            item["youtube_id"] = vid_id
            item["publish_at"] = publish_utc
            item["uploaded_at"] = now_local().isoformat()
            _save_json(manifest_path, manifest)
            yt_titles.append(title)
            ch_start_dt = ch_start_dt_next
            print(f"  ✅ Programado: https://youtube.com/shorts/{vid_id} ({publish_local.strftime('%Y-%m-%d %H:%M UTC-3')})", flush=True)
            time.sleep(2)

    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fábrica diaria local Flow 5s (1/día por canal) + subida mensual aparte de Azure")
    p.add_argument(
        "--output-subdir",
        default="mensual",
        help="Subcarpeta dentro de lotes_flow/ para guardar videos y estado (default: mensual)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run-today", help="Genera el video diario Flow 5s de cada canal faltante de hoy (idempotente)")
    p_run.add_argument("--channel", default="all", choices=["all", "cosmobite", "mythosbite", "cryptobite"])
    p_run.add_argument("--date", default=None, help="Fecha YYYY-MM-DD (default: hoy UTC-3)")
    p_run.add_argument("--model", default="veo-lite")
    p_run.add_argument("--scene1-duration", type=float, default=7.0)
    p_run.add_argument("--hook-style", default="stickman_viral", choices=list(fhb.HOOK_STYLE_CHOICES))
    p_run.add_argument("--max-credits", type=int, default=20)
    p_run.add_argument("--account-name", default="ytp3dzadlrijn7uw")
    p_run.add_argument("--container", default="autopilot")
    p_run.add_argument("--force", action="store_true", help="Regenerar aunque hoy ya figure hecho")
    p_run.set_defaults(func=cmd_run_today)

    p_bf = sub.add_parser("backfill", help="Genera todos los días faltantes de los últimos N días (idempotente)")
    p_bf.add_argument("--days", type=int, default=10, help="Cantidad de días hacia atrás incluyendo hoy (default: 10)")
    p_bf.add_argument("--since", default=None, help="Fecha inicio YYYY-MM-DD (ignora --days si se especifica)")
    p_bf.add_argument("--channel", default="all", choices=["all", "cosmobite", "mythosbite", "cryptobite"])
    p_bf.add_argument("--model", default="veo-lite")
    p_bf.add_argument("--scene1-duration", type=float, default=7.0)
    p_bf.add_argument("--hook-style", default="stickman_viral", choices=list(fhb.HOOK_STYLE_CHOICES))
    p_bf.add_argument("--max-credits", type=int, default=20)
    p_bf.add_argument("--account-name", default="ytp3dzadlrijn7uw")
    p_bf.add_argument("--container", default="autopilot")
    p_bf.add_argument("--force", action="store_true", help="Regenerar aunque el día ya figure hecho")
    p_bf.add_argument("--dry-run", action="store_true", help="Solo mostrar días/canales faltantes sin generar nada")
    p_bf.set_defaults(func=cmd_backfill)

    p_st = sub.add_parser("status", help="Ver estado de hoy y acumulado mensual por canal")
    p_st.add_argument("--month", default=None, help="Mes YYYY-MM (default: mes actual)")
    p_st.set_defaults(func=cmd_status)

    p_up = sub.add_parser("upload-month", help="Subir y programar 1 video por día por canal aparte de Azure")
    p_up.add_argument("--month", default=None, help="Mes YYYY-MM (default: mes actual)")
    p_up.add_argument("--channel", default="all", choices=["all", "cosmobite", "mythosbite", "cryptobite"])
    p_up.add_argument("--start-date", default=None, help="Fecha inicio YYYY-MM-DD (default: mañana)")
    p_up.add_argument("--dry-run", action="store_true", help="Simular calendario sin subir nada")
    p_up.set_defaults(func=cmd_upload_month)

    return p


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args()
    set_output_subdir(getattr(args, "output_subdir", "mensual"))
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
