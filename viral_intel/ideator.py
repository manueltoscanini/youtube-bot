"""Convert viral teardowns into deduplicated video ideas and auto_director_pro storyboards."""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from autopilot.policy import similar_title

from .llm import BASE_DIR, LLMClient
from .radar import load_channel_sources, niche_dir

CHANNEL_RULES = {
    "cosmobite": (
        "Deep space, astronomy, astrophysics, black holes, extreme cosmic phenomena. "
        "Distinguish established science from hypotheses. NEVER mention finance, crypto, or mythology."
    ),
    "mythosbite": (
        "World mythology, ancient gods, folklore, legendary monsters, tragic curses. "
        "Identify the cultural origin and present as folklore. NEVER mention modern tech, space physics, or finance."
    ),
    "cryptobite": (
        "Cryptocurrency, Bitcoin, macro finance, market psychology, financial history. "
        "Timeless education ONLY — no price predictions, investment advice, or guaranteed profits. "
        "NEVER mention astronomy or mythology."
    ),
}


def load_known_titles(channel: str, root: Path = BASE_DIR) -> list[str]:
    """Collect existing titles from local catalogs and channels_audit.json so we never repeat topics."""
    titles: list[str] = []
    ch_dir = root / "channels" / channel
    for path in (ch_dir / "catalog.json", ch_dir / "catalog_50s.json"):
        if path.exists():
            try:
                rows = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(rows, list):
                    titles.extend(r["title"] for r in rows if isinstance(r, dict) and r.get("title"))
            except Exception:
                pass
    if channel == "cryptobite" and (root / "catalog.json").exists():
        try:
            rows = json.loads((root / "catalog.json").read_text(encoding="utf-8-sig"))
            if isinstance(rows, list):
                titles.extend(r["title"] for r in rows if isinstance(r, dict) and r.get("title"))
        except Exception:
            pass
    audit_path = root / "channels_audit.json"
    if audit_path.exists():
        try:
            audit = json.loads(audit_path.read_text(encoding="utf-8-sig"))
            for vid in (audit.get(channel) or {}).get("videos") or []:
                if isinstance(vid, dict) and vid.get("title"):
                    titles.append(vid["title"])
        except Exception:
            pass
    return list(dict.fromkeys(t for t in titles if t))


def generate_ideas_from_analyses(
    analyses: list[dict[str, Any]],
    *,
    channel: str,
    count: int = 3,
    llm: LLMClient | None = None,
    root: Path = BASE_DIR,
    save: bool = True,
) -> dict[str, Any]:
    """Generate fresh, non-duplicate viral ideas modeled on analyzed outlier hooks & structures."""
    if not analyses:
        raise ValueError("Provide at least one viral analysis to generate ideas.")

    known = load_known_titles(channel, root=root)
    niche = CHANNEL_RULES.get(channel) or load_channel_sources(channel).get("niche", channel)

    compact_refs = []
    for item in analyses[:5]:
        compact_refs.append({
            "source_url": (item.get("meta") or {}).get("url"),
            "outlier_score": (item.get("meta") or {}).get("outlier_score"),
            "format": item.get("format_breakdown"),
            "topic_angle": item.get("topic_angle"),
            "hook_analysis": item.get("hook_analysis"),
            "replication_playbook": item.get("replication_playbook"),
        })

    system = (
        "You are an elite viral YouTube Shorts creative director. "
        "Adapt proven viral hook formulas and structural mechanics into 100% original topics for our channel. "
        "Never repeat forbidden titles. Never ask viewers to subscribe or follow. Return STRICT JSON only."
    )
    prompt = f"""Target channel: `{channel}`
Channel niche & rules: {niche}

PROVEN VIRAL PATTERNS TO MODEL:
{json.dumps(compact_refs, ensure_ascii=False, indent=2)}

FORBIDDEN / ALREADY COVERED TITLES (DO NOT REPEAT OR REPHRASE):
{json.dumps(known[-60:], ensure_ascii=False)}

Generate {count} fresh, original YouTube Shorts ideas in English for `{channel}` that borrow the HOOK STRUCTURE and RETENTION MECHANICS from the references above (NOT their topic if off-niche).

Return STRICT JSON:
{{
  "ideas": [
    {{
      "topic": "Specific factual topic name",
      "title": "Compelling YouTube Short title under 85 chars (no hashtags, no < >)",
      "hook": "6-8 word scroll-stopping opening line for the first 3 seconds",
      "hook_pattern": "Name of hook formula applied",
      "angle": "Why this angle creates curiosity tension",
      "inspired_by_url": "Source URL whose structure inspired this idea",
      "estimated_viral_score": 88
    }}
  ]
}}"""

    client = llm or LLMClient()
    res = client.complete(
        prompt,
        system=system,
        expect_json=True,
        temperature=0.5,
        max_tokens=4096,
    )
    parsed = res.get("json")
    raw_ideas: list[dict[str, Any]] = []
    if isinstance(parsed, dict) and isinstance(parsed.get("ideas"), list):
        raw_ideas = [x for x in parsed["ideas"] if isinstance(x, dict)]
    elif isinstance(parsed, list):
        raw_ideas = [x for x in parsed if isinstance(x, dict)]
    elif isinstance(parsed, dict) and parsed.get("topic") and parsed.get("title"):
        # Recover multiple objects if free model truncated the outer array wrapper
        decoder = json.JSONDecoder()
        text = res.get("text") or ""
        idx = 0
        while idx < len(text):
            pos = text.find("{", idx)
            if pos == -1:
                break
            try:
                obj, end = decoder.raw_decode(text, pos)
                if isinstance(obj, dict) and obj.get("topic") and obj.get("title"):
                    raw_ideas.append(obj)
                idx = end
            except json.JSONDecodeError:
                idx = pos + 1
        if not raw_ideas:
            raw_ideas = [parsed]

    filtered: list[dict[str, Any]] = []
    skipped: list[str] = []
    for idea in raw_ideas or []:
        topic = str(idea.get("topic", "")).strip()
        title = str(idea.get("title", "")).strip()
        if not topic or not title:
            continue
        if any(similar_title(topic, k) or similar_title(title, k) for k in known):
            skipped.append(title)
            continue
        filtered.append(idea)
        known.append(title)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "provider": res["provider"],
        "model": res["model"],
        "ideas": filtered,
        "skipped_duplicates": skipped,
    }

    if save:
        ideas_dir = niche_dir(channel) / "ideas"
        ideas_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
        out_path = ideas_dir / f"{day}_ideas.json"
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        payload["saved_to"] = str(out_path)
    return payload


def _prepare_hook_clip_variant(hook_clip: Path, variant: int, work_dir: Path) -> Path:
    """Create a subtle visual micro-variation (zoom/flip/color) when reusing a hook clip."""
    import subprocess
    from .extractor import _find_binary

    src = Path(hook_clip).resolve()
    if variant % 3 == 0:
        return src
    ffmpeg = _find_binary("ffmpeg")
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"{src.stem}_var{variant % 3}.mp4"
    if variant % 3 == 1:
        vf = "scale=iw*1.06:ih*1.06,crop=iw/1.06:ih/1.06,eq=contrast=1.04:saturation=1.06"
        pts = "setpts=0.97*PTS"
    else:
        vf = "hflip,scale=iw*1.05:ih*1.05,crop=iw/1.05:ih/1.05,eq=brightness=0.02:saturation=1.04"
        pts = "setpts=1.03*PTS"
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(src),
            "-vf", f"{vf},{pts}",
            "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "19",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return out if proc.returncode == 0 and out.exists() else src


def render_idea_with_bot(
    channel: str,
    topic: str,
    *,
    target_duration: int = 50,
    scene1_duration: float | None = None,
    llm: LLMClient | None = None,
    hook_clip: str | Path | None = None,
    hook_variant: int = 0,
    output_dir: str | Path | None = None,
    output_name: str | None = None,
    hook_audio_seconds: float = 0.0,
    hook_audio_speed: float = 1.0,
    scene2_clip: str | Path | None = None,
) -> Path:
    """Invoke auto_director_pro.py locally (do_upload=False), with optional Azure routing and Scene 1 Higgsfield hook clip."""
    import io
    import shutil
    import tempfile
    import urllib.request

    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    import auto_director_pro  # type: ignore

    client = llm or LLMClient()
    old_open = urllib.request.urlopen
    old_fetch = auto_director_pro.fetch_scene_asset_cascada

    temp_var_dir: Path | None = None
    resolved_hook: Path | None = None
    if hook_clip:
        clip_path = Path(hook_clip).expanduser().resolve()
        if not clip_path.exists():
            raise FileNotFoundError(f"Hook clip not found: {clip_path}")
        if hook_variant % 3 != 0:
            temp_var_dir = Path(tempfile.mkdtemp(prefix="hook-var-"))
            resolved_hook = _prepare_hook_clip_variant(clip_path, hook_variant, temp_var_dir)
        else:
            resolved_hook = clip_path

    resolved_scene2: Path | None = None
    if scene2_clip:
        s2_path = Path(scene2_clip).expanduser().resolve()
        if not s2_path.exists():
            raise FileNotFoundError(f"Scene 2 clip not found: {s2_path}")
        resolved_scene2 = s2_path

    def routed_open(request, *args, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if url == "https://openrouter.ai/api/v1/chat/completions" and client.provider == "azure":
            payload = json.loads(request.data.decode("utf-8"))
            msgs = payload.get("messages") or []
            sys_parts = [m["content"] for m in msgs if m.get("role") == "system"]
            sys_parts.append(
                "CRITICAL: Always meet the exact minimum word count. "
                "Write 4 rich, detailed body sentences totaling 120-132 words so the script is never too short."
            )
            sys_msg = "\n".join(sys_parts)
            user_msg = "\n".join(m["content"] for m in msgs if m.get("role") != "system")
            res = client.complete(
                user_msg,
                system=sys_msg,
                expect_json=bool(payload.get("response_format")),
                temperature=float(payload.get("temperature", 0.5)),
                max_tokens=max(4096, int(payload.get("max_tokens", 4096))),
            )
            text_out = res["text"]
            parsed_out = res.get("json")
            for _fix in range(2):
                if not (isinstance(parsed_out, dict) and isinstance(parsed_out.get("body"), str)):
                    break
                wc = len(parsed_out["body"].split())
                if wc >= 100:
                    break
                fix_res = client.complete(
                    f"{user_msg}\n\nSTRICT LENGTH REQUIREMENT: Your previous 'body' had only {wc} words, "
                    "which fails validation (minimum is 100 words). Expand ONLY 'body' into 4 detailed, "
                    "vivid sentences totaling AT LEAST 125 words (32-36 words per sentence). Return the complete JSON.",
                    system=sys_msg,
                    expect_json=True,
                    temperature=0.55,
                    max_tokens=4096,
                )
                text_out = fix_res["text"]
                parsed_out = fix_res.get("json")
            fake_resp = {"choices": [{"message": {"content": text_out}}]}
            return io.BytesIO(json.dumps(fake_resp).encode("utf-8"))
        return old_open(request, *args, **kwargs)

    async def hooked_fetch(s_num, s_type, s_query, assets_dir, fallback_vids, topic_arg, channel="cosmobite"):
        if s_num == 1 and resolved_hook is not None:
            return ("video", str(resolved_hook), f"Higgsfield Hook (var {hook_variant % 3})")
        if s_num == 2 and resolved_scene2 is not None:
            return ("video", str(resolved_scene2), "Flow Scene 2 Bridge")
        return await old_fetch(s_num, s_type, s_query, assets_dir, fallback_vids, topic_arg, channel=channel)

    urllib.request.urlopen = routed_open
    auto_director_pro.fetch_scene_asset_cascada = hooked_fetch
    old_pitch = auto_director_pro.CHANNEL_CONFIG.get(channel, {}).get("voice_pitch")
    old_voice = auto_director_pro.CHANNEL_CONFIG.get(channel, {}).get("voice")
    if channel == "cryptobite":
        if not old_pitch:
            auto_director_pro.CHANNEL_CONFIG["cryptobite"]["voice_pitch"] = "+0Hz"
        # Keep en-US-AndrewMultilingualNeural (en-US-AndrewNeural intermittently fails with 1006 on edge-tts)
    try:
        output = Path(
            asyncio.run(
                auto_director_pro.produce_short_pro(
                    channel,
                    topic,
                    target_duration,
                    do_upload=False,
                    scene1_duration=scene1_duration,
                    hook_audio_seconds=hook_audio_seconds,
                    hook_audio_speed=hook_audio_speed,
                )
            )
        )
    finally:
        urllib.request.urlopen = old_open
        auto_director_pro.fetch_scene_asset_cascada = old_fetch
        if channel == "cryptobite":
            if old_pitch is None:
                auto_director_pro.CHANNEL_CONFIG["cryptobite"].pop("voice_pitch", None)
            if old_voice is not None:
                auto_director_pro.CHANNEL_CONFIG["cryptobite"]["voice"] = old_voice
        if temp_var_dir:
            shutil.rmtree(temp_var_dir, ignore_errors=True)

    if output_dir or output_name:
        dest_dir = Path(output_dir) if output_dir else output.parent
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_name = output_name or output.name
        dest_path = dest_dir / dest_name
        shutil.copy2(output, dest_path)
        return dest_path
    return output


def purge_old_videos(days: int = 2, *, root: Path = BASE_DIR, dry_run: bool = False) -> list[str]:
    """Delete rendered local MP4 files older than `days` days under nuevos_videos/."""
    import time

    cutoff = time.time() - max(0, days) * 86400
    target_root = root / "nuevos_videos"
    removed: list[str] = []
    if not target_root.exists():
        return removed
    for mp4 in target_root.rglob("*.mp4"):
        try:
            if mp4.stat().st_mtime < cutoff:
                removed.append(str(mp4))
                if not dry_run:
                    mp4.unlink()
        except OSError:
            continue
    return removed
