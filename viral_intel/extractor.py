"""Pure-stdlib video downloader, subtitle/Whisper transcriber, and ffmpeg keyframe extractor.

Combines the best zero-bloat patterns from Mharis-code/videoanalyzer and mcp-video-analyzer:
- Auto-detects yt-dlp / python -m yt_dlp / uvx yt-dlp
- Downloads <=720p video + info.json + VTT subtitles (en/es)
- Parses and dedupes rolling VTT cues
- Optional pure-stdlib Whisper transcription via Groq (free tier) or OpenAI
- Duration-aware ffmpeg frame extraction (no OpenCV/PyTorch needed)
"""
from __future__ import annotations

import io
import json
import mimetypes
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .llm import get_env

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi"}
TS_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})\s+-->\s+(\d{2}):(\d{2}):(\d{2})[.,](\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>")

GROQ_WHISPER_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
OPENAI_WHISPER_URL = "https://api.openai.com/v1/audio/transcriptions"

_YTDLP_CACHE: list[str] | None = None


def detect_platform(url_or_path: str) -> str:
    parsed = urlparse(url_or_path)
    host = (parsed.netloc or "").lower()
    if "instagram.com" in host or "instagr.am" in host:
        return "instagram"
    if "tiktok.com" in host:
        return "tiktok"
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube_shorts" if "/shorts/" in (parsed.path or "").lower() else "youtube"
    if "x.com" in host or "twitter.com" in host:
        return "x"
    if parsed.scheme in ("http", "https"):
        return "web"
    return "local"


def is_url(source: str) -> bool:
    if source.startswith("-"):
        return False
    parsed = urlparse(source)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def find_ytdlp() -> list[str]:
    """Locate yt-dlp binary, python module, or uvx fallback."""
    global _YTDLP_CACHE
    if _YTDLP_CACHE is not None:
        return list(_YTDLP_CACHE)

    for binary in ("yt-dlp", "yt-dlp.exe"):
        found = shutil.which(binary)
        if found:
            _YTDLP_CACHE = [found]
            return list(_YTDLP_CACHE)

    try:
        probe = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--version"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if probe.returncode == 0:
            _YTDLP_CACHE = [sys.executable, "-m", "yt_dlp"]
            return list(_YTDLP_CACHE)
    except Exception:
        pass

    uvx = shutil.which("uvx") or shutil.which("uvx.exe")
    if uvx:
        _YTDLP_CACHE = [uvx, "yt-dlp"]
        return list(_YTDLP_CACHE)

    uv = shutil.which("uv") or shutil.which("uv.exe")
    if uv:
        _YTDLP_CACHE = [uv, "tool", "run", "yt-dlp"]
        return list(_YTDLP_CACHE)

    raise RuntimeError(
        "yt-dlp not found. Install it with `pip install yt-dlp` or ensure `uv` is on PATH."
    )


def _find_binary(name: str) -> str:
    found = shutil.which(name) or shutil.which(f"{name}.exe")
    if found:
        return found
    win_default = Path(f"C:/ffmpeg/bin/{name}.exe")
    if win_default.exists():
        return str(win_default)
    raise RuntimeError(f"{name} not found on PATH.")


def _pick_video(out_dir: Path) -> Path | None:
    for ext in (".mp4", ".mkv", ".webm", ".mov"):
        for candidate in sorted(out_dir.glob(f"video*{ext}")):
            return candidate
    for candidate in sorted(out_dir.glob("video.*")):
        if candidate.suffix.lower() in VIDEO_EXTS:
            return candidate
    return None


def _pick_subtitle(out_dir: Path) -> Path | None:
    candidates = sorted(out_dir.glob("video*.vtt"))
    if not candidates:
        return None
    for lang in (".en.", ".en-", ".es.", ".es-"):
        for cand in candidates:
            if lang in cand.name.lower():
                return cand
    return candidates[0]


def download_media(
    source: str,
    out_dir: Path,
    *,
    cookies_from_browser: str | None = None,
    download_video: bool = True,
) -> dict[str, Any]:
    """Download URL with yt-dlp (or metadata + subtitles only when download_video=False) or resolve a local file."""
    if not is_url(source):
        local = Path(source).expanduser().resolve()
        if not local.exists():
            raise FileNotFoundError(f"Local video not found: {local}")
        return {
            "video_path": str(local),
            "subtitle_path": None,
            "platform": "local",
            "info": {"title": local.stem, "url": str(local), "uploader": "local"},
            "downloaded": False,
        }

    ytdlp_cmd = find_ytdlp()
    out_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(out_dir / "video.%(ext)s")

    cmd = [*ytdlp_cmd]
    if download_video:
        cmd += [
            "-f", "bv*[height<=720]+ba/b[height<=720]/bv+ba/b",
            "--merge-output-format", "mp4",
        ]
    else:
        cmd += ["--skip-download"]

    cmd += [
        "--write-info-json",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs", "en,en-US,en-GB,en-orig,es,es-419,es-ES",
        "--sub-format", "vtt",
        "--convert-subs", "vtt",
        "--no-playlist",
        "--ignore-errors",
        "-o", output_template,
    ]
    if cookies_from_browser:
        cmd += ["--cookies-from-browser", cookies_from_browser]
    cmd += ["--", source]

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    video = _pick_video(out_dir) if download_video else None
    subtitle = _pick_subtitle(out_dir)
    info_path = out_dir / "video.info.json"

    if download_video and video is None:
        hint = ""
        if re.search(r"login|cookie|rate.?limit|private|empty media", proc.stderr, re.I):
            hint = " Tip: try --cookies-from-browser chrome or edge."
        raise RuntimeError(f"yt-dlp failed to download {source}: {proc.stderr[-300:]}{hint}")
    if not download_video and not info_path.exists() and subtitle is None:
        raise RuntimeError(f"yt-dlp failed to fetch metadata/subtitles for {source}: {proc.stderr[-300:]}")

    info: dict[str, Any] = {"url": source}
    if info_path.exists():
        try:
            raw = json.loads(info_path.read_text(encoding="utf-8"))
            info = {
                "id": raw.get("id"),
                "title": raw.get("title"),
                "description": (raw.get("description") or "")[:1500],
                "uploader": raw.get("uploader") or raw.get("channel") or raw.get("uploader_id"),
                "duration": raw.get("duration"),
                "views": raw.get("view_count"),
                "likes": raw.get("like_count"),
                "comments": raw.get("comment_count"),
                "upload_date": raw.get("upload_date"),
                "url": raw.get("webpage_url") or source,
            }
        except Exception:
            pass

    return {
        "video_path": str(video) if video else None,
        "subtitle_path": str(subtitle) if subtitle else None,
        "platform": detect_platform(source),
        "info": info,
        "downloaded": bool(video),
    }


def _to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_vtt(path: str | Path) -> list[dict[str, Any]]:
    """Parse WebVTT subtitles and collapse YouTube rolling duplicates."""
    lines = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    segments: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        match = TS_RE.match(lines[i])
        if not match:
            i += 1
            continue
        start = _to_seconds(*match.groups()[:4])
        end = _to_seconds(*match.groups()[4:])
        i += 1
        cue_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            cleaned = TAG_RE.sub("", lines[i]).strip()
            if cleaned:
                cue_lines.append(cleaned)
            i += 1
        text = " ".join(cue_lines).strip()
        if text:
            segments.append({"start": round(start, 2), "end": round(end, 2), "text": text})
        i += 1

    deduped: list[dict[str, Any]] = []
    for seg in segments:
        if deduped and seg["text"] == deduped[-1]["text"]:
            deduped[-1]["end"] = seg["end"]
            continue
        if deduped and seg["text"].startswith(deduped[-1]["text"] + " "):
            deduped[-1]["text"] = seg["text"]
            deduped[-1]["end"] = seg["end"]
            continue
        deduped.append(seg)
    return deduped


def format_transcript(segments: list[dict[str, Any]]) -> str:
    rows = []
    for seg in segments:
        sec = int(seg.get("start", 0))
        rows.append(f"[{sec // 60:02d}:{sec % 60:02d}] {seg['text']}")
    return "\n".join(rows)


def probe_video(video_path: str | Path) -> dict[str, Any]:
    ffprobe = _find_binary("ffprobe")
    proc = subprocess.run(
        [
            ffprobe,
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(Path(video_path).resolve()),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(fmt.get("duration") or vstream.get("duration") or 0.0)
    return {
        "duration_seconds": round(duration, 2),
        "width": vstream.get("width"),
        "height": vstream.get("height"),
        "has_audio": astream is not None,
    }


def extract_audio_mp3(video_path: str | Path, out_path: Path) -> Path:
    """Extract compact mono 16kHz 64kbps mp3 (~480 KB/min)."""
    ffmpeg = _find_binary("ffmpeg")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(Path(video_path).resolve()),
            "-vn",
            "-acodec", "libmp3lame",
            "-ar", "16000",
            "-ac", "1",
            "-b:a", "64k",
            str(out_path.resolve()),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg audio extraction failed: {proc.stderr.strip()}")
    return out_path


def _multipart_upload(fields: dict[str, str], file_path: Path) -> tuple[bytes, str]:
    boundary = f"----ViralIntel{uuid.uuid4().hex}"
    eol = b"\r\n"
    buf = io.BytesIO()
    for name, value in fields.items():
        buf.write(f"--{boundary}".encode() + eol)
        buf.write(f'Content-Disposition: form-data; name="{name}"'.encode() + eol + eol)
        buf.write(str(value).encode() + eol)
    mime = mimetypes.guess_type(file_path.name)[0] or "audio/mpeg"
    buf.write(f"--{boundary}".encode() + eol)
    buf.write(f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"'.encode() + eol)
    buf.write(f"Content-Type: {mime}".encode() + eol + eol)
    buf.write(file_path.read_bytes() + eol)
    buf.write(f"--{boundary}--".encode() + eol)
    return buf.getvalue(), boundary


def transcribe_via_whisper_api(audio_path: Path) -> tuple[list[dict[str, Any]], str] | tuple[None, None]:
    """Optional pure-stdlib transcription via Groq Whisper (free tier) or OpenAI Whisper."""
    groq_key = get_env("GROQ_API_KEY")
    openai_key = get_env("OPENAI_API_KEY")
    if groq_key:
        endpoint, key, model, label = GROQ_WHISPER_URL, groq_key, "whisper-large-v3", "whisper (groq)"
    elif openai_key:
        endpoint, key, model, label = OPENAI_WHISPER_URL, openai_key, "whisper-1", "whisper (openai)"
    else:
        return None, None

    body, boundary = _multipart_upload(
        {"model": model, "response_format": "verbose_json", "temperature": "0"},
        audio_path,
    )
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": "viral-intel/1.0 (python-urllib)",
    }
    ctx = ssl.create_default_context()
    for attempt in range(3):
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw_segs = data.get("segments") or []
            if raw_segs:
                segs = [
                    {
                        "start": round(float(s.get("start", 0)), 2),
                        "end": round(float(s.get("end", 0)), 2),
                        "text": str(s.get("text", "")).strip(),
                    }
                    for s in raw_segs
                    if str(s.get("text", "")).strip()
                ]
                return segs, label
            text = str(data.get("text", "")).strip()
            return ([{"start": 0.0, "end": 0.0, "text": text}] if text else []), label
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < 2:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise RuntimeError(f"Whisper API HTTP {exc.code}") from None
    return None, None


def extract_keyframes(
    video_path: str | Path,
    out_dir: Path,
    *,
    max_frames: int = 8,
    resolution: int = 512,
    duration_seconds: float | None = None,
) -> list[dict[str, Any]]:
    """Extract evenly-spaced keyframes using ffmpeg, keeping the opening hook visible."""
    if max_frames <= 0:
        return []
    ffmpeg = _find_binary("ffmpeg")
    dur = duration_seconds if duration_seconds and duration_seconds > 0 else probe_video(video_path)["duration_seconds"]
    fps = min(1.0, max(0.05, max_frames / max(dur, 1.0)))

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("frame_*.jpg"):
        old.unlink()

    pattern = str((out_dir / "frame_%04d.jpg").resolve()).replace("\\", "/")
    cmd = [
        ffmpeg,
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(Path(video_path).resolve()),
        "-vf", f"fps={fps:.4f},scale={resolution}:-2",
        "-frames:v", str(max_frames),
        "-q:v", "4",
        pattern,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg keyframe extraction failed: {proc.stderr.strip()}")

    frames = sorted(out_dir.glob("frame_*.jpg"))
    return [
        {
            "index": i,
            "timestamp_seconds": round(i / fps if fps > 0 else 0.0, 2),
            "path": str(path),
        }
        for i, path in enumerate(frames)
    ]


def extract_bundle(
    source: str,
    *,
    work_dir: Path | None = None,
    max_frames: int = 6,
    extract_audio: bool = True,
    cookies_from_browser: str | None = None,
    download_video: bool = True,
) -> dict[str, Any]:
    """End-to-end extraction: download -> metadata -> transcript (VTT or Whisper) -> frames -> audio."""
    work = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="viral-intel-"))
    work.mkdir(parents=True, exist_ok=True)

    need_media = download_video or max_frames > 0
    dl = download_media(
        source,
        work / "download",
        cookies_from_browser=cookies_from_browser,
        download_video=need_media,
    )
    video_path = Path(dl["video_path"]) if dl.get("video_path") else None
    if video_path is not None:
        probe = probe_video(video_path)
    else:
        probe = {"duration_seconds": float(dl["info"].get("duration") or 0.0), "width": None, "height": None, "has_audio": False}
    duration = probe["duration_seconds"] or float(dl["info"].get("duration") or 0.0)

    segments: list[dict[str, Any]] = []
    transcript_source = "none"
    if dl.get("subtitle_path"):
        try:
            segments = parse_vtt(dl["subtitle_path"])
            if segments:
                transcript_source = "captions"
        except Exception:
            pass

    audio_path: Path | None = None
    if video_path is not None and extract_audio and probe.get("has_audio"):
        try:
            audio_path = extract_audio_mp3(video_path, work / "audio.mp3")
        except Exception:
            audio_path = None

    if not segments and audio_path is not None:
        try:
            whisper_segs, w_label = transcribe_via_whisper_api(audio_path)
            if whisper_segs:
                segments = whisper_segs
                transcript_source = w_label or "whisper"
        except Exception:
            pass

    frames = (
        extract_keyframes(
            video_path,
            work / "frames",
            max_frames=max_frames,
            duration_seconds=duration,
        )
        if video_path is not None and max_frames > 0
        else []
    )

    return {
        "work_dir": str(work),
        "video_path": str(video_path) if video_path else None,
        "audio_path": str(audio_path) if audio_path else None,
        "platform": dl["platform"],
        "info": {**dl["info"], "duration_seconds": duration, "width": probe["width"], "height": probe["height"]},
        "transcript_source": transcript_source,
        "transcript_segments": segments,
        "transcript_text": format_transcript(segments),
        "frames": frames,
    }
