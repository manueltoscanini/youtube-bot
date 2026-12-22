"""Viral video teardown engine powered by OpenRouter or Azure OpenAI.

Combines transcript + optional keyframes + hook-formulas rules to produce a
structured JSON teardown and human-readable Markdown swipe file.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .extractor import extract_bundle
from .llm import BASE_DIR, LLMClient, get_env
from .radar import load_channel_sources, mark_seen, niche_dir

HOOK_SKILL_PATH = BASE_DIR / "hook-formulas-1.0.0" / "SKILL.md"


def _load_hook_rules_excerpt(max_chars: int = 1600) -> str:
    if not HOOK_SKILL_PATH.exists():
        return "Hook anatomy: [PATTERN] + [SPECIFICITY] + [TENSION] in the first 3 seconds."
    text = HOOK_SKILL_PATH.read_text(encoding="utf-8", errors="ignore")
    # Strip YAML frontmatter
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2].strip()
    return text[:max_chars]


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "video").lower()).strip("-")
    return slug[:40] or "video"


def build_teardown_prompt(
    bundle: dict[str, Any],
    *,
    channel: str,
    niche: str,
    outlier_meta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    info = bundle.get("info") or {}
    hook_rules = _load_hook_rules_excerpt()
    transcript = bundle.get("transcript_text") or ""
    has_frames = bool(bundle.get("frames"))
    has_audio = bool(bundle.get("audio_path")) and not transcript

    outlier_block = ""
    if outlier_meta:
        outlier_block = (
            f"\nOUTLIER METRICS:\n"
            f"- Views: {outlier_meta.get('views')} | Creator median: {outlier_meta.get('baseline_views')} "
            f"| Lift: {outlier_meta.get('outlier_score')}x ({outlier_meta.get('outlier_tier')})\n"
        )

    system = (
        "You are a viral short-form video strategist and retention analyst. "
        "Reverse-engineer ONLY what is actually present in the transcript, caption, frames, or audio. "
        "Never invent quotes or scenes that are not evidenced. Return STRICT valid JSON only."
    )

    prompt = f"""Analyze this short-form video for adaptation to our channel `{channel}` (niche: {niche}).

VIDEO METADATA:
- Platform: {bundle.get('platform')}
- Creator: {info.get('uploader') or 'unknown'}
- URL: {info.get('url')}
- Title: {info.get('title') or ''}
- Caption/Description: {(info.get('description') or '')[:600]}
- Duration: {info.get('duration_seconds')}s
- Views: {info.get('views')} | Likes: {info.get('likes')} | Comments: {info.get('comments')}
{outlier_block}
TRANSCRIPT ({bundle.get('transcript_source', 'none')}):
{transcript if transcript else '(No text transcript extracted yet — use attached audio/frames/caption if present, otherwise note the limitation.)'}

REFERENCE HOOK RULES:
{hook_rules}

CONTEXT ATTACHED:
- Keyframes attached: {'yes (' + str(len(bundle.get('frames', []))) + ' frames)' if has_frames else 'no'}
- Audio attached for transcription: {'yes' if has_audio else 'no'}

Return ONE JSON object with these EXACT keys:
{{
  "transcript_clean": "Verbatim transcript if available or transcribed from attached audio, else empty string",
  "format_breakdown": {{
    "category": "Educational | Story | Listicle | Commentary | Contrarian | Case Study | Demo | Mixed",
    "flavor": "One concise sentence describing the exact execution style",
    "why_it_works": "Psychological/structural reason this format drives retention and shares"
  }},
  "topic_angle": {{
    "topic": "Plain-language subject",
    "angle": "Specific reframe or contrarian twist",
    "common_belief_challenged": "What most viewers assume",
    "contrarian_reality": "The surprising truth revealed"
  }},
  "hook_analysis": {{
    "spoken_hook": "Verbatim opening line (first 3-5 seconds) or 'not available'",
    "hook_category": "Authority | Question | Pattern Interrupt | Shock | Promise | Story Open | Curiosity Gap | Factual Contrast",
    "visual_hook": "What appears visually in the first 3 seconds (or 'not visible' if no frames)",
    "hook_alignment": "How audio/text and visual reinforce each other",
    "swipeable_template": "Fill-in-the-blank madlib template reusable for our niche"
  }},
  "storytelling_structure": [
    {{"beat": 1, "section": "Hook", "timestamp": "0:00-0:04", "what_happens": "..."}}
  ],
  "cta_analysis": {{
    "primary_cta": "What the creator asks viewers to do (or none)",
    "placement": "early | mid | end | none",
    "mechanic": "comment_bait | follow | link | open_loop | question | none"
  }},
  "visual_production_notes": {{
    "pacing": "fast | medium | slow",
    "on_screen_text": "How captions/overlays are used",
    "pattern_interrupts": ["Specific visual or narrative resets used to hold retention"]
  }},
  "replication_playbook": [
    "3 to 5 concrete, specific moves to replicate in our channel"
  ],
  "channel_fit_score": 85,
  "channel_fit_reason": "Why this pattern/angle does or does not translate well to {channel}"
}}"""
    return system, prompt


def render_markdown_report(analysis: dict[str, Any]) -> str:
    meta = analysis.get("meta") or {}
    fmt = analysis.get("format_breakdown") or {}
    topic = analysis.get("topic_angle") or {}
    hook = analysis.get("hook_analysis") or {}
    cta = analysis.get("cta_analysis") or {}
    vis = analysis.get("visual_production_notes") or {}

    lines = [
        f"# Viral Teardown: {meta.get('title') or meta.get('url')}",
        "",
        f"- **Channel target:** `{analysis.get('channel')}` (Fit score: **{analysis.get('channel_fit_score', 'N/A')}/100**)",
        f"- **Source:** {meta.get('url')}",
        f"- **Creator:** {meta.get('uploader') or 'unknown'} | **Platform:** {meta.get('platform')} | **Duration:** {meta.get('duration_seconds')}s",
    ]
    if meta.get("outlier_score"):
        lines.append(
            f"- **Outlier lift:** **{meta['outlier_score']}x** ({meta.get('views')} views vs median {meta.get('baseline_views')})"
        )
    lines += [
        f"- **LLM:** `{analysis.get('provider')}` / `{analysis.get('model')}`",
        "",
        "## Format & Angle",
        f"- **Category:** {fmt.get('category', '')} — {fmt.get('flavor', '')}",
        f"- **Why it works:** {fmt.get('why_it_works', '')}",
        f"- **Topic:** {topic.get('topic', '')}",
        f"- **Angle:** {topic.get('angle', '')}",
        f"- **Belief challenged:** {topic.get('common_belief_challenged', '')} -> **Reality:** {topic.get('contrarian_reality', '')}",
        "",
        "## Hook Analysis",
        f"- **Spoken hook:** {hook.get('spoken_hook', '')}",
        f"- **Category:** {hook.get('hook_category', '')}",
        f"- **Visual hook:** {hook.get('visual_hook', '')}",
        f"- **Swipeable template:** `{hook.get('swipeable_template', '')}`",
        "",
        "## Storytelling Structure",
        "| Beat | Section | Timestamp | What Happens |",
        "|---:|---|---|---|",
    ]
    for row in analysis.get("storytelling_structure") or []:
        lines.append(
            f"| {row.get('beat', '')} | {row.get('section', '')} | {row.get('timestamp', '')} | {row.get('what_happens', '')} |"
        )
    lines += [
        "",
        "## CTA & Production",
        f"- **CTA:** {cta.get('primary_cta', '')} ({cta.get('placement', '')} / {cta.get('mechanic', '')})",
        f"- **Pacing:** {vis.get('pacing', '')} | **On-screen text:** {vis.get('on_screen_text', '')}",
        "",
        "## Replication Playbook",
    ]
    for tip in analysis.get("replication_playbook") or []:
        lines.append(f"- {tip}")
    lines += [
        "",
        f"## Channel Fit (`{analysis.get('channel')}`)",
        str(analysis.get("channel_fit_reason", "")),
        "",
    ]
    return "\n".join(lines)


def analyze_video(
    source: str,
    *,
    channel: str = "cosmobite",
    llm: LLMClient | None = None,
    max_frames: int = 6,
    send_frames: bool = False,
    send_audio: bool = False,
    cookies_from_browser: str | None = None,
    outlier_meta: dict[str, Any] | None = None,
    save: bool = True,
    keep_work_dir: bool = False,
) -> dict[str, Any]:
    """Extract a video and run a structured viral teardown with OpenRouter / Azure OpenAI."""
    try:
        niche = load_channel_sources(channel).get("niche", channel)
    except Exception:
        niche = channel

    need_video = bool(send_frames or send_audio or get_env("GROQ_API_KEY") or get_env("OPENAI_API_KEY"))
    try:
        bundle = extract_bundle(
            source,
            max_frames=max_frames if send_frames else 0,
            extract_audio=need_video,
            cookies_from_browser=cookies_from_browser,
            download_video=need_video,
        )
    except Exception as extract_err:
        if not outlier_meta or not (outlier_meta.get("title") or outlier_meta.get("description")):
            raise
        bundle = {
            "work_dir": None,
            "video_path": None,
            "audio_path": None,
            "platform": outlier_meta.get("platform") or "youtube_shorts",
            "info": {
                "id": outlier_meta.get("id"),
                "title": outlier_meta.get("title") or "",
                "description": (outlier_meta.get("description") or "")[:1500],
                "uploader": outlier_meta.get("creator") or outlier_meta.get("uploader") or "unknown",
                "duration_seconds": outlier_meta.get("duration_seconds"),
                "views": outlier_meta.get("views"),
                "likes": outlier_meta.get("likes"),
                "comments": outlier_meta.get("comments"),
                "url": outlier_meta.get("url") or source,
            },
            "transcript_source": f"metadata_fallback ({type(extract_err).__name__})",
            "transcript_segments": [],
            "transcript_text": "",
            "frames": [],
        }

    client = llm or LLMClient()
    system, prompt = build_teardown_prompt(bundle, channel=channel, niche=niche, outlier_meta=outlier_meta)

    image_paths = [f["path"] for f in bundle.get("frames", [])] if send_frames else None
    audio_path = bundle.get("audio_path") if (send_audio and not bundle.get("transcript_text")) else None

    result = client.complete(
        prompt,
        system=system,
        image_paths=image_paths,
        audio_path=audio_path,
        expect_json=True,
        required_keys=("hook_analysis", "format_breakdown", "replication_playbook"),
        temperature=0.3,
        max_tokens=4096,
    )
    parsed = result["json"] if isinstance(result.get("json"), dict) else {}

    info = bundle.get("info") or {}
    meta = {
        **info,
        "platform": bundle.get("platform"),
        "transcript_source": bundle.get("transcript_source"),
        "frames_sent": len(image_paths or []),
        "audio_sent": bool(audio_path),
    }
    if outlier_meta:
        meta["outlier_score"] = outlier_meta.get("outlier_score")
        meta["baseline_views"] = outlier_meta.get("baseline_views")
        meta["outlier_tier"] = outlier_meta.get("outlier_tier")

    analysis: dict[str, Any] = {
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "provider": result["provider"],
        "model": result["model"],
        "meta": meta,
        "transcript": bundle.get("transcript_text") or parsed.get("transcript_clean") or "",
        **parsed,
    }

    if save:
        analyses_dir = niche_dir(channel) / "analyses"
        analyses_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        slug = _slugify(info.get("uploader") or info.get("id") or info.get("title") or "video")
        vid_id = _slugify(str(info.get("id") or ""))[:14]
        stem = f"{day}_{bundle.get('platform')}_{slug}" + (f"_{vid_id}" if vid_id else "")
        json_path = analyses_dir / f"{stem}.json"
        md_path = analyses_dir / f"{stem}.md"
        json_path.write_text(json.dumps(analysis, indent=2, ensure_ascii=False), encoding="utf-8")
        md_path.write_text(render_markdown_report(analysis), encoding="utf-8")
        analysis["saved_json"] = str(json_path)
        analysis["saved_md"] = str(md_path)
        mark_seen(channel, video_id=info.get("id"), url=info.get("url") or source, title=info.get("title"))

    if not keep_work_dir and bundle.get("work_dir"):
        import shutil
        shutil.rmtree(bundle["work_dir"], ignore_errors=True)

    return analysis
