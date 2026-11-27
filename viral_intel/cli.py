"""Command-line interface for viral_intel (`python -m viral_intel ...`)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analyzer import analyze_video
from .ideator import generate_ideas_from_analyses, purge_old_videos, render_idea_with_bot
from .llm import DEFAULT_VISION_MODEL, LLMClient
from .radar import DATA_DIR, scan_channel


def _build_llm(args: argparse.Namespace) -> LLMClient:
    model = args.model
    if getattr(args, "vision", False) and not model and args.provider != "azure":
        model = DEFAULT_VISION_MODEL
    return LLMClient(provider=args.provider, model=model)


def _cmd_radar(args: argparse.Namespace) -> int:
    report = scan_channel(
        args.channel,
        limit_per_source=args.limit,
        min_score=args.min_score,
        min_views=args.min_views,
        cookies_from_browser=args.cookies,
        skip_seen=not args.include_seen,
    )
    skipped = report.get("skipped_already_seen", 0)
    print(
        f"Radar complete for {args.channel}: scanned {report['total_scanned']} videos, "
        f"found {report['total_outliers']} new outliers (skipped {skipped} already analyzed)."
    )
    for idx, item in enumerate(report["outliers"][:10], 1):
        print(
            f"  {idx:>2}. [{item['outlier_score']}x | {item['outlier_tier']}] "
            f"{item['views']:,} views (med {int(item['baseline_views']):,}) — {item['title'][:75]} | {item['url']}"
        )
    if report.get("errors"):
        print("\nWarnings:")
        for err in report["errors"]:
            print(f"  - {err['url']}: {err['error']}")
    if report.get("saved_to"):
        print(f"\nSaved: {report['saved_to']}")
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    llm = _build_llm(args)
    result = analyze_video(
        args.source,
        channel=args.channel,
        llm=llm,
        max_frames=args.frames,
        send_frames=args.vision,
        send_audio=args.audio,
        cookies_from_browser=args.cookies,
    )
    hook = (result.get("hook_analysis") or {}).get("spoken_hook", "")
    print(f"Analyzed with {result['provider']}/{result['model']} (fit: {result.get('channel_fit_score', 'N/A')}/100)")
    print(f"  Hook: {hook}")
    print(f"  JSON: {result.get('saved_json')}")
    print(f"  MD:   {result.get('saved_md')}")
    return 0


def _cmd_ideate(args: argparse.Namespace) -> int:
    analyses = []
    for path_str in args.analysis:
        analyses.append(json.loads(Path(path_str).read_text(encoding="utf-8")))
    llm = _build_llm(args)
    out = generate_ideas_from_analyses(analyses, channel=args.channel, count=args.count, llm=llm)
    print(f"Generated {len(out['ideas'])} fresh ideas for {args.channel} (skipped {len(out['skipped_duplicates'])} duplicates):")
    for idx, idea in enumerate(out["ideas"], 1):
        print(f"  {idx}. {idea.get('title')} — Hook: {idea.get('hook')}")
    print(f"Saved: {out.get('saved_to')}")

    if args.render and out["ideas"]:
        chosen = out["ideas"][0]
        print(f"\nRendering top idea with auto_director_pro (local, no upload): {chosen['topic']}")
        mp4 = render_idea_with_bot(
            args.channel,
            chosen["topic"],
            llm=llm,
            hook_clip=args.hook_clip,
            hook_variant=args.hook_variant,
            output_dir=args.output_dir,
        )
        print(f"Rendered MP4: {mp4}")
    return 0


def _cmd_purge(args: argparse.Namespace) -> int:
    removed = purge_old_videos(days=args.days, dry_run=args.dry_run)
    verb = "Would delete" if args.dry_run else "Deleted"
    print(f"{verb} {len(removed)} local MP4 file(s) older than {args.days} day(s).")
    for path in removed:
        print(f"  - {path}")
    return 0


def _cmd_pipeline(args: argparse.Namespace) -> int:
    radar_report = scan_channel(
        args.channel,
        limit_per_source=args.limit,
        min_score=args.min_score,
        min_views=args.min_views,
        cookies_from_browser=args.cookies,
        skip_seen=not args.include_seen,
    )
    outliers = radar_report.get("outliers") or []
    skipped = radar_report.get("skipped_already_seen", 0)
    print(
        f"[1/3] Radar scanned {radar_report.get('total_scanned', 0)} videos and found "
        f"{len(outliers)} new outliers for {args.channel} (skipped {skipped} seen)."
    )
    for err in radar_report.get("errors") or []:
        print(f"  [warn] {err['url']}: {err['error']}", file=sys.stderr)
    if not outliers:
        print("No outliers matched the threshold. Try lowering --min-score.")
        return 0

    llm = _build_llm(args)
    analyses = []
    for item in outliers[: args.top]:
        print(f"[2/3] Analyzing outlier ({item['outlier_score']}x): {item['url']}")
        try:
            analyses.append(
                analyze_video(
                    item["url"],
                    channel=args.channel,
                    llm=llm,
                    max_frames=args.frames,
                    send_frames=args.vision,
                    send_audio=args.audio,
                    cookies_from_browser=args.cookies,
                    outlier_meta=item,
                )
            )
        except Exception as exc:
            print(f"  Skipped {item['url']}: {exc}", file=sys.stderr)

    if not analyses:
        print("No outliers could be analyzed.")
        return 1

    print(f"[3/3] Generating {args.ideas} fresh ideas for {args.channel}...")
    ideas_out = generate_ideas_from_analyses(analyses, channel=args.channel, count=args.ideas, llm=llm)
    for idx, idea in enumerate(ideas_out["ideas"], 1):
        print(f"  {idx}. {idea.get('title')} — Hook: {idea.get('hook')}")
    print(f"\nIdeas saved to: {ideas_out.get('saved_to')}")
    if args.render and ideas_out["ideas"]:
        chosen = ideas_out["ideas"][0]
        print(f"\nRendering top idea locally (no upload): {chosen['topic']}")
        mp4 = render_idea_with_bot(args.channel, chosen["topic"], llm=llm)
        print(f"Rendered MP4: {mp4}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m viral_intel",
        description="Multi-platform viral outlier radar, teardown analyzer, and idea generator.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_radar = sub.add_parser("radar", help="Scan channel competitor feeds and rank viral outliers")
    p_radar.add_argument("--channel", default="cosmobite", choices=["cosmobite", "mythosbite", "cryptobite"])
    p_radar.add_argument("--limit", type=int, default=25, help="Recent videos per source")
    p_radar.add_argument("--min-score", type=float, default=None, help="Minimum outlier lift (views/median)")
    p_radar.add_argument("--min-views", type=int, default=1000)
    p_radar.add_argument("--include-seen", action="store_true", help="Include previously analyzed videos")
    p_radar.add_argument("--cookies", default=None, help="Browser for yt-dlp cookies (chrome, edge, firefox)")
    p_radar.set_defaults(func=_cmd_radar)

    p_an = sub.add_parser("analyze", help="Download and reverse-engineer a single viral video URL or local MP4")
    p_an.add_argument("source", help="Instagram Reel / TikTok / YouTube URL or local MP4 path")
    p_an.add_argument("--channel", default="cosmobite", choices=["cosmobite", "mythosbite", "cryptobite"])
    p_an.add_argument("--provider", default="auto", choices=["auto", "openrouter", "azure"])
    p_an.add_argument("--model", default=None, help="Explicit OpenRouter model or Azure deployment")
    p_an.add_argument("--vision", action="store_true", help="Attach ffmpeg keyframes to a multimodal model")
    p_an.add_argument("--audio", action="store_true", help="Attach mp3 audio when no text transcript exists")
    p_an.add_argument("--frames", type=int, default=6, help="Max keyframes when --vision is enabled")
    p_an.add_argument("--cookies", default=None)
    p_an.set_defaults(func=_cmd_analyze)

    p_id = sub.add_parser("ideate", help="Generate fresh ideas from one or more saved analysis JSON files")
    p_id.add_argument("analysis", nargs="+", help="Path(s) to analysis JSON files")
    p_id.add_argument("--channel", default="cosmobite", choices=["cosmobite", "mythosbite", "cryptobite"])
    p_id.add_argument("--count", type=int, default=3)
    p_id.add_argument("--provider", default="auto", choices=["auto", "openrouter", "azure"])
    p_id.add_argument("--model", default=None)
    p_id.add_argument("--render", action="store_true", help="Also render the #1 idea locally via auto_director_pro")
    p_id.add_argument("--hook-clip", default=None, help="Optional 5-6s Higgsfield MP4 clip to use as Scene 1 hook")
    p_id.add_argument("--hook-variant", type=int, default=0, help="Micro-variation index (0, 1, 2) when reusing a hook clip")
    p_id.add_argument("--output-dir", default=None, help="Optional folder to save a copy of the rendered MP4")
    p_id.set_defaults(func=_cmd_ideate)

    p_purge = sub.add_parser("purge", help="Delete local rendered MP4 videos older than N days (default 2)")
    p_purge.add_argument("--days", type=int, default=2, help="Retention window in days (default 2)")
    p_purge.add_argument("--dry-run", action="store_true", help="List files without deleting")
    p_purge.set_defaults(func=_cmd_purge)

    p_pipe = sub.add_parser("pipeline", help="Run daily batch: radar -> analyze top 3 outliers -> generate 6 ideas")
    p_pipe.add_argument("--channel", default="cosmobite", choices=["cosmobite", "mythosbite", "cryptobite"])
    p_pipe.add_argument("--limit", type=int, default=25)
    p_pipe.add_argument("--top", type=int, default=3, help="How many top new outliers to dissect (default 3/day)")
    p_pipe.add_argument("--ideas", type=int, default=6, help="Fresh ideas to generate from the batch (default 6/day)")
    p_pipe.add_argument("--min-score", type=float, default=None)
    p_pipe.add_argument("--min-views", type=int, default=1000)
    p_pipe.add_argument("--include-seen", action="store_true", help="Allow re-analyzing previously seen videos")
    p_pipe.add_argument("--provider", default="auto", choices=["auto", "openrouter", "azure"])
    p_pipe.add_argument("--model", default=None)
    p_pipe.add_argument("--vision", action="store_true")
    p_pipe.add_argument("--audio", action="store_true")
    p_pipe.add_argument("--frames", type=int, default=6)
    p_pipe.add_argument("--cookies", default=None)
    p_pipe.add_argument("--render", action="store_true", help="Render the #1 generated idea locally")
    p_pipe.set_defaults(func=_cmd_pipeline)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
