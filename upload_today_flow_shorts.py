#!/usr/bin/env python3
"""
Sube y programa 1/día por canal todos los Shorts generados hoy en lotes_flow/
(cryptovoxels_palitos, palitos_virales, palitos_personalidad, estilos_virales),
respetando los slots ya ocupados en YouTube y guardando estado tras cada subida.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flow_daily_factory as fdf
from autopilot.policy import similar_title

TARGET_BATCHES = (
    "cryptovoxels_palitos",
    "palitos_virales",
    "palitos_personalidad",
    "estilos_virales",
)
MANIFEST_PATH = ROOT / "lotes_flow" / "today_upload_manifest.json"


def _load_catalog_lookup(channel: str) -> dict[str, dict[str, Any]]:
    cat_file = ROOT / "channels" / channel / ("catalog_50s.json" if channel == "cosmobite" else "catalog.json")
    rows = fdf._load_json(cat_file, [])
    by_slug: dict[str, dict[str, Any]] = {}
    if isinstance(rows, list):
        for r in rows:
            if isinstance(r, dict):
                t = str(r.get("title") or "").replace("#shorts", "").strip()
                if t:
                    by_slug[fdf.fhb._slugify(t)] = r
    return by_slug


def build_or_load_manifest() -> list[dict[str, Any]]:
    existing = fdf._load_json(MANIFEST_PATH, [])
    by_path: dict[str, dict[str, Any]] = {}
    if isinstance(existing, list):
        for row in existing:
            if isinstance(row, dict) and row.get("video_mp4"):
                by_path[str(Path(row["video_mp4"]).resolve())] = row

    ledger_by_mp4: dict[str, dict[str, Any]] = {}
    for row in fdf.fhb.load_ledger():
        if isinstance(row, dict) and row.get("video_mp4"):
            ledger_by_mp4[str(Path(row["video_mp4"]).resolve())] = row

    cat_cache = {ch: _load_catalog_lookup(ch) for ch in ("cosmobite", "mythosbite", "cryptobite")}
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for batch in TARGET_BATCHES:
        for ch in ("mythosbite", "cosmobite", "cryptobite"):
            vdir = ROOT / "lotes_flow" / batch / ch / "videos"
            if not vdir.is_dir():
                continue
            for mp4 in sorted(vdir.glob("*_short.mp4"), key=lambda p: p.stat().st_mtime):
                key = str(mp4.resolve())
                if key in seen:
                    continue
                seen.add(key)
                if key in by_path:
                    items.append(by_path[key])
                    continue

                led = ledger_by_mp4.get(key, {})
                topic = str(led.get("topic") or mp4.stem.replace("_flow_scene1_8s_short", "").replace("_flow_scene1_7s_short", "").replace("_flow_scene1_6s_short", "").replace("_", " ")).strip()
                slug = fdf.fhb._slugify(topic)
                cat = cat_cache[ch].get(slug, {})
                title = str(cat.get("title") or f"{topic} #shorts").strip()
                if "#shorts" not in title.lower():
                    title = f"{title} #shorts"
                items.append({
                    "batch": batch,
                    "channel": ch,
                    "topic": topic,
                    "title": title[:100],
                    "narration": str(cat.get("narration") or ""),
                    "quote": str(cat.get("quote") or ""),
                    "tags": cat.get("tags") or [],
                    "video_mp4": key,
                    "uploaded": False,
                    "youtube_id": None,
                    "publish_at": None,
                })

    fdf._save_json(MANIFEST_PATH, items)
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="Subir y programar 1/día por canal los Shorts generados hoy.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--start-date", default=None, help="YYYY-MM-DD (default: hoy si >2h antes del horario, sino mañana)")
    args = parser.parse_args()

    items = build_or_load_manifest()
    start_dt = (
        datetime.strptime(args.start_date, "%Y-%m-%d").replace(tzinfo=fdf.LOCAL_TZ)
        if args.start_date
        else fdf.now_local()
    )

    from googleapiclient.http import MediaFileUpload

    for ch in ("mythosbite", "cosmobite", "cryptobite"):
        pending = [m for m in items if m["channel"] == ch and not m.get("uploaded")]
        if not pending:
            print(f"[{ch}] Nada pendiente.")
            continue

        cfg = fdf.UPLOAD_CHANNEL_CFG[ch]
        yt, ch_item = fdf._build_yt_client(ch)
        uploads_pl = ch_item["contentDetails"]["relatedPlaylists"]["uploads"]
        taken_slots, yt_titles = fdf._fetch_channel_video_info(yt, uploads_pl)

        print(f"\n=== {ch.upper()} ({len(pending)} pendientes | {cfg['hour_art']:02d}:{cfg['minute_art']:02d} UTC-3) ===")
        ch_cursor = start_dt
        for item in pending:
            vpath = Path(item["video_mp4"])
            if not vpath.is_file():
                print(f"  ⚠️ Falta archivo: {vpath}")
                continue
            title = str(item["title"])[:100]
            if any(similar_title(title, ex) for ex in yt_titles):
                print(f"  ⏭️ Ya existe similar en YouTube, marcando/omitiendo: {title}")
                item["uploaded"] = True
                item["skipped_existing"] = True
                fdf._save_json(MANIFEST_PATH, items)
                continue

            publish_utc, publish_local = fdf._next_free_slot(taken_slots, ch_cursor, cfg["hour_art"], cfg["minute_art"])
            ch_cursor = publish_local + timedelta(days=1)

            if args.dry_run:
                print(f"  [dry-run] {publish_local.strftime('%Y-%m-%d %H:%M UTC-3')} | {title} | {vpath.name}")
                continue

            desc_lines = [p for p in [item.get("narration", "").strip(), item.get("quote", "").strip(), cfg["footer"]] if p]
            tags = list(dict.fromkeys([*(item.get("tags") or []), *cfg["default_tags"]]))[:15]
            body = {
                "snippet": {
                    "title": title,
                    "description": "\n\n".join(desc_lines),
                    "tags": tags,
                    "categoryId": cfg["categoryId"],
                },
                "status": {
                    "privacyStatus": "private",
                    "publishAt": publish_utc,
                    "selfDeclaredMadeForKids": False,
                },
            }
            print(f"  📤 Subiendo {vpath.name} -> {publish_local.strftime('%Y-%m-%d %H:%M UTC-3')}...", flush=True)
            try:
                media = MediaFileUpload(str(vpath), chunksize=-1, resumable=True, mimetype="video/mp4")
                req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
                resp = None
                while resp is None:
                    _, resp = req.next_chunk()
                vid_id = resp.get("id")
                item["uploaded"] = True
                item["youtube_id"] = vid_id
                item["publish_at"] = publish_utc
                item["uploaded_at"] = fdf.now_local().isoformat()
                fdf._save_json(MANIFEST_PATH, items)
                yt_titles.append(title)
                print(f"  ✅ Programado: https://youtube.com/shorts/{vid_id} ({publish_local.strftime('%Y-%m-%d %H:%M UTC-3')})", flush=True)
                time.sleep(2)
            except Exception as exc:
                print(f"  ❌ Error subiendo {vpath.name}: {exc}", flush=True)
                if "quota" in str(exc).lower() or "uploadlimitexceeded" in str(exc).lower():
                    print("  ⛔ Cuota diaria de YouTube alcanzada; el resto quedó guardado en today_upload_manifest.json para continuar mañana.", flush=True)
                    return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
