"""Bridge between viral_intel (outlier radar + Azure AI teardown/ideator) and Azure autopilot state."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .policy import CHANNELS, similar_title

LOG = logging.getLogger("autopilot")


def _merge_seen_dicts(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    a = a or {}
    b = b or {}
    ids = sorted(set(a.get("seen_ids") or []) | set(b.get("seen_ids") or []))
    urls = sorted(set(a.get("seen_urls") or []) | set(b.get("seen_urls") or []))
    out: dict[str, Any] = {"seen_ids": ids, "seen_urls": urls}
    if "history" in a or "history" in b:
        seen_keys = set()
        merged_hist = []
        for entry in list(a.get("history") or []) + list(b.get("history") or []):
            if not isinstance(entry, dict):
                continue
            key = (entry.get("channel", ""), entry.get("id", ""), entry.get("url", ""))
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged_hist.append(entry)
        out["history"] = merged_hist[-2000:]
    return out


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json_file(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def sync_seen_from_store(store, channel: str) -> None:
    """Merge persisted Blob/LocalStore seen history into viral_intel's local JSON files."""
    from viral_intel import radar

    remote_master = store.get_json("viral_intel/seen_master.json", {})
    local_master = _read_json_file(radar.MASTER_SEEN_FILE)
    merged_master = _merge_seen_dicts(remote_master, local_master)
    _write_json_file(radar.MASTER_SEEN_FILE, merged_master)

    local_path = radar.niche_dir(channel) / "seen.json"
    remote_ch = store.get_json(f"viral_intel/{channel}/seen.json", {})
    local_ch = _read_json_file(local_path)
    merged_ch = _merge_seen_dicts(remote_ch, local_ch)
    _write_json_file(local_path, merged_ch)


def sync_seen_to_store(store, channel: str) -> None:
    """Persist viral_intel's seen history back to Blob/LocalStore."""
    from viral_intel import radar

    master = _merge_seen_dicts(
        store.get_json("viral_intel/seen_master.json", {}),
        _read_json_file(radar.MASTER_SEEN_FILE),
    )
    store.put_json("viral_intel/seen_master.json", master)

    local_path = radar.niche_dir(channel) / "seen.json"
    ch_seen = _merge_seen_dicts(
        store.get_json(f"viral_intel/{channel}/seen.json", {}),
        _read_json_file(local_path),
    )
    store.put_json(f"viral_intel/{channel}/seen.json", ch_seen)


def seed_local_viral_state(store, source: Path) -> dict[str, int]:
    """Import local viral_intel seen history and generated ideas into private cloud storage."""
    source = Path(source)
    vroot = source / "viral_intel"
    counts = {"seen_master": 0, "ideas_imported": 0}
    if not vroot.exists():
        return counts

    local_master = _read_json_file(vroot / "seen_master.json")
    if local_master:
        merged = _merge_seen_dicts(store.get_json("viral_intel/seen_master.json", {}), local_master)
        store.put_json("viral_intel/seen_master.json", merged)
        counts["seen_master"] = len(merged.get("seen_ids") or [])

    for channel in CHANNELS:
        ch_dir = vroot / "niches" / channel
        local_seen = _read_json_file(ch_dir / "seen.json")
        if local_seen:
            merged_ch = _merge_seen_dicts(store.get_json(f"viral_intel/{channel}/seen.json", {}), local_seen)
            store.put_json(f"viral_intel/{channel}/seen.json", merged_ch)

        ideas_dir = ch_dir / "ideas"
        if ideas_dir.exists():
            queue = list(store.get_json(f"viral_intel/{channel}/ideas_queue.json", []) or [])
            existing_titles = [str(x.get("title", "")) for x in queue if isinstance(x, dict)]
            existing_topics = [str(x.get("topic", "")) for x in queue if isinstance(x, dict)]
            added = 0
            for path in sorted(ideas_dir.glob("*.json")):
                payload = _read_json_file(path)
                for idea in payload.get("ideas") or []:
                    if not isinstance(idea, dict):
                        continue
                    topic = str(idea.get("topic", "")).strip()
                    title = str(idea.get("title", "")).strip()
                    if not topic or not title:
                        continue
                    if any(similar_title(topic, t) or similar_title(title, t) for t in existing_titles + existing_topics):
                        continue
                    queue.append({**idea, "used": False, "seeded_from": path.name})
                    existing_titles.append(title)
                    existing_topics.append(topic)
                    added += 1
            if added:
                store.put_json(f"viral_intel/{channel}/ideas_queue.json", queue)
                counts["ideas_imported"] += added
    return counts


class ViralTopicProvider:
    """Feeds fresh viral-outlier ideas (backed by Blob Storage + Azure OpenAI) to autopilot_daily."""

    def __init__(
        self,
        store,
        source: Path,
        llm_client=None,
        *,
        top_outliers: int = 3,
        ideas_per_batch: int = 6,
        limit_per_source: int = 25,
        max_refreshes: int = 2,
        youtube_clients: dict[str, Any] | None = None,
        scan_fn=None,
        analyze_fn=None,
        ideate_fn=None,
    ) -> None:
        self.store = store
        self.source = Path(source)
        self.llm = llm_client
        self.top_outliers = max(1, int(top_outliers))
        self.ideas_per_batch = max(1, int(ideas_per_batch))
        self.limit_per_source = max(5, int(limit_per_source))
        self.max_refreshes = max(1, int(max_refreshes))
        self.youtube_clients = youtube_clients or {}
        self._scan_fn = scan_fn
        self._analyze_fn = analyze_fn
        self._ideate_fn = ideate_fn
        self._refresh_counts: dict[str, int] = {}

    def _enrich_outlier_via_youtube_api(self, channel: str, item: dict[str, Any]) -> dict[str, Any]:
        """Enrich YouTube outlier metadata (full description, stats) via official YouTube Data API."""
        vid = str(item.get("id") or "").strip()
        yt = self.youtube_clients.get(channel)
        if not vid or yt is None or item.get("platform") not in ("youtube", "youtube_shorts"):
            return item
        try:
            resp = yt.service.videos().list(part="snippet,statistics", id=vid).execute()
            rows = resp.get("items") or []
            if not rows:
                return item
            snip = rows[0].get("snippet") or {}
            stats = rows[0].get("statistics") or {}
            enriched = dict(item)
            if snip.get("title"):
                enriched["title"] = snip["title"]
            if snip.get("description"):
                enriched["description"] = snip["description"][:1500]
            if snip.get("channelTitle") and not enriched.get("creator"):
                enriched["creator"] = snip["channelTitle"]
            if stats.get("likeCount"):
                enriched["likes"] = int(stats["likeCount"])
            if stats.get("commentCount"):
                enriched["comments"] = int(stats["commentCount"])
            return enriched
        except Exception:
            return item

    def _queue_key(self, channel: str) -> str:
        return f"viral_intel/{channel}/ideas_queue.json"

    def _load_queue(self, channel: str) -> list[dict[str, Any]]:
        raw = self.store.get_json(self._queue_key(channel), [])
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

    def _save_queue(self, channel: str, queue: list[dict[str, Any]]) -> None:
        # Keep recent history bounded (max 120 items per channel)
        self.store.put_json(self._queue_key(channel), queue[-120:])

    def _find_unused_index(self, queue: list[dict[str, Any]], known_titles: list[str]) -> tuple[int | None, bool]:
        dirty = False
        candidates: list[tuple[int, float, int]] = []
        for idx, item in enumerate(queue):
            if item.get("used") or item.get("skipped_duplicate"):
                continue
            topic = str(item.get("topic", "")).strip()
            title = str(item.get("title", "")).strip()
            if not topic or not title:
                item["skipped_duplicate"] = True
                dirty = True
                continue
            if any(similar_title(topic, t) or similar_title(title, t) for t in known_titles):
                item["skipped_duplicate"] = True
                dirty = True
                continue
            has_hook = 1 if str(item.get("flow_hook_blob") or "").strip() else 0
            score = float(item.get("estimated_viral_score") or 0)
            candidates.append((has_hook, score, idx))
        if not candidates:
            return None, dirty
        candidates.sort(key=lambda triple: (triple[0], triple[1]), reverse=True)
        return candidates[0][2], dirty

    def refresh_channel(self, channel: str, known_titles: list[str]) -> int:
        """Scan competitors -> dissect top outliers with Azure AI -> enqueue fresh ideas."""
        from viral_intel.analyzer import analyze_video
        from viral_intel.ideator import generate_ideas_from_analyses
        from viral_intel.llm import LLMClient
        from viral_intel.radar import scan_channel

        scan_fn = self._scan_fn or scan_channel
        analyze_fn = self._analyze_fn or analyze_video
        ideate_fn = self._ideate_fn or generate_ideas_from_analyses

        sync_seen_from_store(self.store, channel)
        report = scan_fn(
            channel,
            limit_per_source=self.limit_per_source,
            skip_seen=True,
            save=False,
        )
        outliers = report.get("outliers") or []
        LOG.info(
            "viral_intel[%s]: radar scanned %s videos, found %s new outliers (skipped %s seen)",
            channel,
            report.get("total_scanned", 0),
            len(outliers),
            report.get("skipped_already_seen", 0),
        )
        self.store.put_json(
            f"viral_intel/{channel}/latest_radar.json",
            {
                "generated_at": report.get("generated_at"),
                "channel": channel,
                "total_scanned": report.get("total_scanned", 0),
                "total_outliers": len(outliers),
                "skipped_already_seen": report.get("skipped_already_seen", 0),
                "top_outliers": outliers[:10],
                "errors": (report.get("errors") or [])[:10],
            },
        )
        if not outliers:
            return 0

        client = self.llm or LLMClient(provider="azure")
        analyses: list[dict[str, Any]] = []
        max_candidates = min(len(outliers), self.top_outliers * 2)
        for item in outliers[:max_candidates]:
            if len(analyses) >= self.top_outliers:
                break
            try:
                enriched_item = self._enrich_outlier_via_youtube_api(channel, item)
                LOG.info(
                    "viral_intel[%s]: analyzing outlier (%sx): %s",
                    channel,
                    enriched_item.get("outlier_score"),
                    enriched_item.get("url"),
                )
                analysis = analyze_fn(
                    enriched_item["url"],
                    channel=channel,
                    llm=client,
                    send_frames=False,
                    send_audio=False,
                    outlier_meta=enriched_item,
                    save=True,
                )
                analyses.append(analysis)
                sync_seen_to_store(self.store, channel)
            except Exception as error:
                LOG.warning("viral_intel[%s]: skipped outlier %s: %s", channel, item.get("url"), error)

        if not analyses:
            return 0

        self.store.put_json(
            f"viral_intel/{channel}/latest_analyses.json",
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "channel": channel,
                "count": len(analyses),
                "items": [
                    {
                        "url": (a.get("meta") or {}).get("url"),
                        "title": (a.get("meta") or {}).get("title"),
                        "outlier_score": (a.get("meta") or {}).get("outlier_score"),
                        "channel_fit_score": a.get("channel_fit_score"),
                        "hook": (a.get("hook_analysis") or {}).get("spoken_hook"),
                        "template": (a.get("hook_analysis") or {}).get("swipeable_template"),
                    }
                    for a in analyses
                ],
            },
        )

        out = ideate_fn(
            analyses,
            channel=channel,
            count=self.ideas_per_batch,
            llm=client,
            root=self.source,
            save=False,
        )
        new_ideas = out.get("ideas") or []
        queue = self._load_queue(channel)
        blocked = list(known_titles) + [str(x.get("title", "")) for x in queue] + [str(x.get("topic", "")) for x in queue]
        added = 0
        for idea in new_ideas:
            if not isinstance(idea, dict):
                continue
            topic = str(idea.get("topic", "")).strip()
            title = str(idea.get("title", "")).strip()
            if not topic or not title:
                continue
            if any(similar_title(topic, t) or similar_title(title, t) for t in blocked):
                continue
            queue.append(
                {
                    **idea,
                    "used": False,
                    "queued_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            blocked.extend([topic, title])
            added += 1
        if added:
            self._save_queue(channel, queue)
        LOG.info("viral_intel[%s]: queued %s new viral ideas from %s teardowns", channel, added, len(analyses))
        return added

    def next_idea(self, channel: str, known_titles: list[str], *, job_id: str | None = None) -> dict[str, Any] | None:
        """Return the highest-scoring unused viral idea for `channel`, refreshing via radar/AI if needed."""
        queue = self._load_queue(channel)
        idx, dirty = self._find_unused_index(queue, known_titles)
        if dirty:
            self._save_queue(channel, queue)

        if idx is None and self._refresh_counts.get(channel, 0) < self.max_refreshes:
            self._refresh_counts[channel] = self._refresh_counts.get(channel, 0) + 1
            try:
                added = self.refresh_channel(channel, known_titles)
            except Exception as error:
                LOG.warning("viral_intel[%s]: refresh failed, falling back to standard AI topic: %s", channel, error)
                return None
            if added <= 0:
                self._refresh_counts[channel] = self.max_refreshes
            queue = self._load_queue(channel)
            idx, dirty = self._find_unused_index(queue, known_titles)
            if dirty:
                self._save_queue(channel, queue)

        if idx is None:
            return None

        chosen = queue[idx]
        chosen["used"] = True
        chosen["used_at"] = datetime.now(timezone.utc).isoformat()
        if job_id:
            chosen["used_by_job"] = job_id
        self._save_queue(channel, queue)
        LOG.info(
            "viral_intel[%s]: selected viral idea '%s' (score=%s, inspired_by=%s)",
            channel,
            chosen.get("topic"),
            chosen.get("estimated_viral_score"),
            chosen.get("inspired_by_url"),
        )
        return dict(chosen)
