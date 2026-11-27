"""Multi-platform outlier radar (YouTube Shorts, Instagram Reels, TikTok) via yt-dlp.

Calculates each creator's median view baseline separately per platform and format
(Short/Reel vs Long), then scores outlier lift = views / median_views.
"""
from __future__ import annotations

import json
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .extractor import detect_platform, find_ytdlp

NICHES_DIR = Path(__file__).resolve().parent / "niches"
MASTER_SEEN_FILE = Path(__file__).resolve().parent / "seen_master.json"
DATA_DIR = Path(__file__).resolve().parent / "data"
SOURCES_FILE = Path(__file__).resolve().parent / "sources.json"


def niche_dir(channel: str) -> Path:
    return NICHES_DIR / channel


def _read_seen_file(path: Path) -> dict[str, set[str]]:
    if not path.exists():
        return {"seen_ids": set(), "seen_urls": set()}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {
            "seen_ids": set(raw.get("seen_ids") or []),
            "seen_urls": set(raw.get("seen_urls") or []),
        }
    except Exception:
        return {"seen_ids": set(), "seen_urls": set()}


def load_seen(channel: str) -> dict[str, set[str]]:
    """Load combined seen IDs/URLs from both the master history and the channel history."""
    master = _read_seen_file(MASTER_SEEN_FILE)
    local = _read_seen_file(niche_dir(channel) / "seen.json")
    return {
        "seen_ids": master["seen_ids"] | local["seen_ids"],
        "seen_urls": master["seen_urls"] | local["seen_urls"],
    }


def mark_seen(
    channel: str,
    *,
    video_id: str | None = None,
    url: str | None = None,
    title: str | None = None,
) -> None:
    """Record a dissected video in both the per-niche seen.json and global seen_master.json."""
    # 1. Per-niche seen.json
    local_path = niche_dir(channel) / "seen.json"
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local = _read_seen_file(local_path)
    if video_id:
        local["seen_ids"].add(str(video_id))
    if url:
        local["seen_urls"].add(str(url))
    local_path.write_text(
        json.dumps(
            {"seen_ids": sorted(local["seen_ids"]), "seen_urls": sorted(local["seen_urls"])},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 2. Global master seen_master.json (with audit log of entries)
    master_raw: dict[str, Any] = {"seen_ids": [], "seen_urls": [], "history": []}
    if MASTER_SEEN_FILE.exists():
        try:
            master_raw = json.loads(MASTER_SEEN_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    m_ids = set(master_raw.get("seen_ids") or [])
    m_urls = set(master_raw.get("seen_urls") or [])
    history = list(master_raw.get("history") or [])
    if video_id:
        m_ids.add(str(video_id))
    if url:
        m_urls.add(str(url))
    history.append({
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "id": str(video_id or ""),
        "url": str(url or ""),
        "title": str(title or "")[:160],
    })
    MASTER_SEEN_FILE.write_text(
        json.dumps(
            {
                "seen_ids": sorted(m_ids),
                "seen_urls": sorted(m_urls),
                "history": history[-2000:],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def is_seen(item: dict[str, Any], seen: dict[str, set[str]]) -> bool:
    vid = str(item.get("id") or "")
    url = str(item.get("url") or "")
    return bool((vid and vid in seen["seen_ids"]) or (url and url in seen["seen_urls"]))


def classify_outlier(score: float) -> str:
    if score >= 5.0:
        return "huge"
    if score >= 2.0:
        return "strong"
    if score >= 1.5:
        return "mild"
    return "normal"


def baseline_confidence(sample_size: int) -> str:
    if sample_size >= 20:
        return "high"
    if sample_size >= 10:
        return "medium"
    return "low"


def _normalize_url(entry: dict[str, Any], platform: str) -> str:
    url = entry.get("webpage_url") or entry.get("url") or ""
    vid = entry.get("id") or ""
    if url.startswith("http"):
        return url
    if platform in ("youtube", "youtube_shorts") and vid:
        return f"https://www.youtube.com/shorts/{vid}" if platform == "youtube_shorts" else f"https://www.youtube.com/watch?v={vid}"
    if platform == "instagram" and vid:
        return f"https://www.instagram.com/reel/{vid}/"
    return url


def fetch_feed(
    source_url: str,
    *,
    limit: int = 30,
    cookies_from_browser: str | None = None,
    platform_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch recent video metadata from a channel/profile URL without downloading video files."""
    ytdlp_cmd = find_ytdlp()
    platform = platform_hint or detect_platform(source_url)
    if platform == "youtube" and "/shorts" in source_url.lower():
        platform = "youtube_shorts"

    cmd = [
        *ytdlp_cmd,
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        "--ignore-errors",
        "--playlist-end", str(limit),
    ]
    if cookies_from_browser:
        cmd += ["--cookies-from-browser", cookies_from_browser]
    cmd += ["--", source_url]

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    entries: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        views = raw.get("view_count")
        likes = raw.get("like_count")
        comments = raw.get("comment_count")
        duration = raw.get("duration")
        url = _normalize_url(raw, platform)
        is_short = (
            platform in ("youtube_shorts", "tiktok", "instagram")
            or "/shorts/" in url
            or (isinstance(duration, (int, float)) and 0 < duration <= 75)
        )
        entries.append({
            "id": str(raw.get("id") or ""),
            "url": url,
            "title": (raw.get("title") or raw.get("description") or "").strip()[:180],
            "creator": raw.get("uploader") or raw.get("channel") or raw.get("uploader_id") or "",
            "platform": platform,
            "views": int(views) if isinstance(views, (int, float)) else None,
            "likes": int(likes) if isinstance(likes, (int, float)) else None,
            "comments": int(comments) if isinstance(comments, (int, float)) else None,
            "duration_seconds": float(duration) if isinstance(duration, (int, float)) else None,
            "is_short": is_short,
            "upload_date": raw.get("upload_date"),
            "source_url": source_url,
        })
    if not entries and proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-300:] or f"yt-dlp exited with {proc.returncode}")
    return entries


def score_outliers(
    entries: list[dict[str, Any]],
    *,
    min_score: float = 2.0,
    min_views: int = 1000,
    max_duration_seconds: float | None = 90.0,
) -> dict[str, Any]:
    """Compute per-creator median baseline and return ranked outliers."""
    filtered: list[dict[str, Any]] = []
    for item in entries:
        dur = item.get("duration_seconds")
        if max_duration_seconds and isinstance(dur, (int, float)) and dur > max_duration_seconds:
            continue
        filtered.append(item)

    # Group by (source_url, platform, is_short) so baselines are never mixed across formats/platforms.
    groups: dict[tuple[str, str, bool], list[dict[str, Any]]] = {}
    for item in filtered:
        key = (item.get("source_url") or item.get("creator") or "unknown", item.get("platform") or "other", bool(item.get("is_short")))
        groups.setdefault(key, []).append(item)

    scored: list[dict[str, Any]] = []
    baselines: list[dict[str, Any]] = []
    for (src, platform, is_short), items in groups.items():
        view_values = [x["views"] for x in items if isinstance(x.get("views"), int) and x["views"] > 0]
        if not view_values:
            continue
        median_views = float(statistics.median(view_values))
        if median_views <= 0:
            continue
        sample_size = len(view_values)
        conf = baseline_confidence(sample_size)
        creator = next((x["creator"] for x in items if x.get("creator")), src)
        baselines.append({
            "source_url": src,
            "creator": creator,
            "platform": platform,
            "is_short": is_short,
            "sample_size": sample_size,
            "median_views": round(median_views, 1),
            "confidence": conf,
        })
        for x in items:
            views = x.get("views")
            if not isinstance(views, int) or views < min_views:
                continue
            lift = round(views / median_views, 2)
            tier = classify_outlier(lift)
            enriched = {
                **x,
                "baseline_views": round(median_views, 1),
                "baseline_method": "creator-recent-median",
                "neighbours_compared": sample_size,
                "baseline_confidence": conf,
                "outlier_score": lift,
                "outlier_tier": tier,
            }
            if lift >= min_score:
                scored.append(enriched)

    scored.sort(key=lambda r: (r["outlier_score"], r.get("views") or 0), reverse=True)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_scanned": len(entries),
        "total_outliers": len(scored),
        "baselines": baselines,
        "outliers": scored,
    }


def load_channel_sources(channel: str, sources_path: Path | None = None) -> dict[str, Any]:
    if sources_path is not None:
        data = json.loads(sources_path.read_text(encoding="utf-8"))
        if "sources" in data:
            return data
        if channel in data:
            return data[channel]
        raise ValueError(f"Unknown channel {channel!r} in {sources_path}")

    per_niche = niche_dir(channel) / "sources.json"
    if per_niche.exists():
        return json.loads(per_niche.read_text(encoding="utf-8"))

    if SOURCES_FILE.exists():
        data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
        if channel in data:
            return data[channel]
    available = sorted(p.name for p in NICHES_DIR.iterdir() if p.is_dir()) if NICHES_DIR.exists() else []
    raise ValueError(f"Unknown channel {channel!r}. Available: {', '.join(available)}")


def scan_channel(
    channel: str,
    *,
    limit_per_source: int = 30,
    min_score: float | None = None,
    min_views: int = 1000,
    cookies_from_browser: str | None = None,
    sources_path: Path | None = None,
    skip_seen: bool = True,
    save: bool = True,
) -> dict[str, Any]:
    cfg = load_channel_sources(channel, sources_path)
    threshold = min_score if min_score is not None else float(cfg.get("min_outlier_score", 2.0))
    max_dur = cfg.get("max_duration_seconds", 90)
    all_entries: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for src in cfg.get("sources", []):
        url = src["url"]
        try:
            items = fetch_feed(
                url,
                limit=limit_per_source,
                cookies_from_browser=cookies_from_browser,
                platform_hint=src.get("platform"),
            )
            all_entries.extend(items)
        except Exception as exc:
            errors.append({"url": url, "error": str(exc)})

    report = score_outliers(
        all_entries,
        min_score=threshold,
        min_views=min_views,
        max_duration_seconds=max_dur,
    )
    seen = load_seen(channel)
    if skip_seen:
        fresh = [item for item in report["outliers"] if not is_seen(item, seen)]
        report["skipped_already_seen"] = len(report["outliers"]) - len(fresh)
        report["outliers"] = fresh
        report["total_outliers"] = len(fresh)
    else:
        report["skipped_already_seen"] = 0

    report["channel"] = channel
    report["niche"] = cfg.get("niche", "")
    report["errors"] = errors

    if save:
        out_dir = niche_dir(channel)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "radar.json"
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        report["saved_to"] = str(out_path)
    return report
