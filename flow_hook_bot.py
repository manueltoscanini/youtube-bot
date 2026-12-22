#!/usr/bin/env python3
"""
Google Flow Hook Bot — Genera clips de 5-8s con Google Flow (Veo 3.1 Lite / Omni Flash)
usando gflow-cli sobre tu sesion local de Chrome (Google AI Pro), y los inyecta como
Escena 1 (hook visual) en tu bot de YouTube Shorts (auto_director_pro / viral_intel)
o como clips 16:9 para tus videos largos 3D/Stickman.

Uso rapido:
  python flow_hook_bot.py login
  python flow_hook_bot.py status
  python flow_hook_bot.py make-short --channel cryptobite --topic "The man who paid $1 billion for two pizzas"
  python flow_hook_bot.py make-hook --aspect 16:9 --prompt "Cinematic..." --out-file hook.mp4
  python flow_hook_bot.py batch --plan lotes_flow/plan.json --max-clips 3
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
GFLOW_EXE = ROOT / ".venv-flow" / "Scripts" / "gflow.exe"
LOTES_FLOW_DIR = ROOT / "lotes_flow"
LEDGER_PATH = LOTES_FLOW_DIR / "flow_ledger.json"

CHANNEL_VISUAL_STYLES: dict[str, str] = {
    "cosmobite": (
        "Sweeping IMAX sci-fi cinema establishing shot in deep space, colossal astronomical scale, "
        "slow continuous orbital camera glide, volumetric starlight and realistic JWST/Hubble nebula textures, "
        "35mm anamorphic lens flare, deep shadow contrast, filmic color grading, "
        "single unbroken shot, no text, no watermarks, vertical 9:16 framing."
    ),
    "cryptobite": (
        "Sweeping Prestige-cinema financial thriller establishing shot, wide moody architectural or dramatic "
        "narrative scene with slow gliding dolly/crane camera motion, emerald and warm gold rim lighting, "
        "35mm anamorphic shallow depth of field, atmospheric haze, subtle 35mm film grain, "
        "single unbroken cinematic shot, no text, no logos, no watermarks, vertical 9:16 framing."
    ),
    "mythosbite": (
        "Epic big-budget dark-fantasy cinema establishing shot, grand sweeping crane or Steadicam glide "
        "through dramatic torchlight, swirling mist, and monumental ancient marble or bronze architecture, "
        "volumetric god-rays, rich atmospheric depth, 35mm anamorphic cinema look, "
        "single unbroken shot, no text, no modern objects, no watermarks, vertical 9:16 framing."
    ),
}

CHANNEL_STICKMAN_STYLES: dict[str, str] = {
    "cosmobite": (
        "Vibrant 2D/2.5D hand-drawn cartoon stick-figure characters with round white heads, bold black outlines, "
        "expressive cartoon eyes, raised eyebrows, and animated talking mouths, wearing colorful space-explorer outfits "
        "and open visors, reacting in comedic shock inside a rich illustrated cosmic scene, fast dynamic camera push-in, "
        "no text, no subtitles, no watermarks, vertical 9:16 framing."
    ),
    "cryptobite": (
        "Vibrant 2D/2.5D hand-drawn cartoon stick-figure characters with round white heads, bold black outlines, "
        "expressive cartoon eyes, eyebrows, and animated talking mouths, wearing colorful casual hoodies, caps, or sharp "
        "suits with props (laptops, golden coins, briefcases) inside a rich illustrated street or trading-room scene, "
        "fast dynamic camera motion, lively character acting, no text, no subtitles, no watermarks, vertical 9:16 framing."
    ),
    "mythosbite": (
        "Vibrant 2D/2.5D hand-drawn cartoon stick-figure characters with round white heads, bold black outlines, "
        "expressive cartoon eyes, eyebrows, beards, and animated talking mouths, wearing detailed ancient armor, helmets, "
        "or flowing capes with shields and torches inside a rich painted historical/mythological battleground, "
        "fast dynamic tracking camera, no text, no subtitles, no watermarks, vertical 9:16 framing."
    ),
}

HOOK_STYLE_CHOICES = ("stickman_viral", "fruit_viral", "pixar_viral", "cinematic")

CHANNEL_PIXAR_STYLES: dict[str, str] = {
    "cosmobite": (
        "Vertical 9:16 aspect ratio, fast macro push-in shot. A cute, chubby little glowing cosmic spirit or tiny "
        "rounded space-explorer creature with massive expressive glossy eyes, soft rounded geometry, tiny arms, and a "
        "miniature scarf/backpack in a dramatic cosmic environment. 3D animated feature film style, subsurface scattering, "
        "warm volumetric starlight, cinematic depth of field, no text, no subtitles, no watermarks."
    ),
    "cryptobite": (
        "Vertical 9:16 aspect ratio, fast macro push-in shot. A cute, chubby little glowing golden coin character or "
        "adorable rounded cyber-creature with massive expressive glossy eyes, soft rounded geometry, and tiny arms wearing "
        "oversized round glasses or a tiny tie in a neon financial vault. 3D animated feature film style, subsurface "
        "scattering, warm volumetric lighting, cinematic depth of field, no text, no subtitles, no watermarks."
    ),
    "mythosbite": (
        "Vertical 9:16 aspect ratio, fast macro push-in shot. A cute, chubby little glowing lantern spirit or miniature "
        "rounded mythical creature with massive expressive glossy eyes, soft rounded geometry, and tiny arms wearing an "
        "explorer cloak and holding a warm lantern in an ancient misty ruin or forest. 3D animated feature film style, "
        "subsurface scattering, warm volumetric lighting, cinematic depth of field, no text, no subtitles, no watermarks."
    ),
}

CHANNEL_FRUIT_STYLES: dict[str, str] = {
    "cosmobite": (
        "Vertical 9:16, 3d pixar-style cartoon animation, 35mm lens. Unmistakably a plump, vibrant cartoon fruit "
        "astronaut character (orange, blueberry, or strawberry) whose textured fruit body is its entire head and torso "
        "with a tiny green leaf or stem on top, stubby arms and legs in a tiny open-visor spacesuit, big expressive "
        "cartoon eyes and wide animated mouth right on the fruit skin, not a human head."
    ),
    "cryptobite": (
        "Vertical 9:16, 3d pixar-style cartoon animation, 35mm lens. Unmistakably a plump, vibrant cartoon fruit "
        "trader character (green lime, golden mango, avocado, or pineapple) whose textured fruit body is its entire head "
        "and torso with a tiny green leaf or crown on top, stubby arms and legs wearing a tiny hoodie, suit, or tie, "
        "big expressive cartoon eyes and wide animated mouth right on the fruit skin, not a human head."
    ),
    "mythosbite": (
        "Vertical 9:16, 3d pixar-style cartoon animation, 35mm lens. Unmistakably a plump, vibrant cartoon fruit "
        "explorer character (red apple, pomegranate, or golden mango) whose textured fruit body is its entire head and "
        "torso with a tiny stem or leaf on top, stubby arms and legs wearing a tiny ancient tunic, cloak, or explorer "
        "vest, big expressive cartoon eyes and wide animated mouth right on the fruit skin, not a human head."
    ),
}


def _slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return slug[:max_len].strip("_") or "video"


def _require_gflow() -> Path:
    if GFLOW_EXE.is_file():
        return GFLOW_EXE
    raise FileNotFoundError(
        f"No se encontro gflow-cli en {GFLOW_EXE}. "
        "Instala con: .venv-flow\\Scripts\\pip.exe install gflow-cli"
    )


def _run_gflow(args: list[str], *, capture: bool = False, timeout: int | None = 600) -> subprocess.CompletedProcess[str]:
    exe = _require_gflow()
    cmd = [str(exe), *args]
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if capture:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
    return subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def load_ledger() -> list[dict[str, Any]]:
    if not LEDGER_PATH.is_file():
        return []
    try:
        data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def append_ledger(entry: dict[str, Any]) -> None:
    LOTES_FLOW_DIR.mkdir(parents=True, exist_ok=True)
    rows = load_ledger()
    rows.append(entry)
    tmp = LEDGER_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LEDGER_PATH)


def build_hook_prompt(
    channel: str,
    topic: str,
    aspect: str = "9:16",
    *,
    viral_hook: str = "",
    angle: str = "",
    hook_style: str = "stickman_viral",
) -> str:
    """Genera un prompt para el hook de 5-7s usando Azure OpenAI (o fallback local)."""
    if hook_style == "stickman_viral":
        style = CHANNEL_STICKMAN_STYLES.get(channel, CHANNEL_STICKMAN_STYLES["cryptobite"])
    elif hook_style == "fruit_viral":
        style = CHANNEL_FRUIT_STYLES.get(channel, CHANNEL_FRUIT_STYLES["cryptobite"])
    elif hook_style == "pixar_viral":
        style = CHANNEL_PIXAR_STYLES.get(channel, CHANNEL_PIXAR_STYLES["cryptobite"])
    else:
        style = CHANNEL_VISUAL_STYLES.get(channel, CHANNEL_VISUAL_STYLES["cryptobite"])
    if aspect == "16:9":
        style = style.replace("vertical 9:16 framing", "widescreen 16:9 cinematic framing")

    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from viral_intel.llm import LLMClient

        llm = LLMClient()
        if getattr(llm, "api_key", None):
            if hook_style == "stickman_viral":
                sys_prompt = (
                    "You are a viral YouTube Shorts animation director writing a single Google Veo 3.1 opening hook prompt (7 seconds). "
                    "Design ONE scroll-stopping, high-energy MID-ACTION cartoon scene featuring expressive 2D/2.5D hand-drawn "
                    "stick-figure characters (round white heads, bold black outlines, expressive cartoon eyes, eyebrows, and "
                    "animated talking mouths, wearing colorful clothes, hats, hoodies, or armor) inside a rich illustrated world. "
                    "PERSONALITY & HOOK RULES: Give the stickmen strong personality and interaction—two contrasting characters "
                    "reacting, arguing, panicking, or showing off mid-action in the first 0.5 seconds (NEVER idle or faceless). "
                    "Use kinetic camera movement (fast whip-pan, rapid zoom-in on a shocked face, or dynamic tracking). "
                    "STRICT RULES: English only, NO on-screen text, NO subtitles, NO captions, NO UI, NO logos, NO watermarks, 50-75 words. "
                    "Return ONLY the prompt text."
                )
            elif hook_style == "fruit_viral":
                sys_prompt = (
                    "You are a viral YouTube Shorts director writing ONE Google Veo 3.1 opening hook prompt (8 seconds). "
                    "Feature unmistakably ONE plump cartoon fruit character (textured fruit body as its entire head and torso with "
                    "a tiny leaf/stem, stubby arms/legs, big glossy eyes and wide animated mouth directly on the fruit skin, NOT a "
                    "human head) reacting to the topic in a dramatic 3D Pixar-style environment. "
                    "RULES: Instant 0.0s cold-open with zero silence at the start—the fruit immediately shouts ONE short, punchy "
                    "spoken hook line in single quotes directly to camera (e.g. 'Wait, why are there two suns in this sky?!'). "
                    "NEVER use ALL-CAPS words in the spoken quote (use normal sentence case so Veo doesn't spell letters). "
                    "Include fast dynamic push-in camera motion. NO on-screen text, NO subtitles, NO watermarks, 65-95 words. "
                    "Return ONLY the prompt text."
                )
            elif hook_style == "pixar_viral":
                sys_prompt = (
                    "You are a 3D animated feature film director writing ONE Google Veo 3.1 opening hook prompt (8 seconds). "
                    "Design ONE cute, chubby 3D stylized character (a glowing spirit, tiny robot, golden coin character, or "
                    "adorable miniature creature—NEVER a fruit and NEVER mention trademarked studio names like Pixar or Disney). "
                    "Use '3D animated feature film style, soft rounded geometry, big expressive glossy eyes, subsurface scattering, "
                    "warm volumetric lighting, cinematic depth of field'. "
                    "RULES: Instant 0.0s cold-open with ZERO silence at the start—the character immediately shouts ONE short, "
                    "punchy spoken hook line in single quotes straight to camera (e.g. 'Wait, did that tree just move in front of me?!'). "
                    "NEVER use ALL-CAPS words in the spoken quote (use normal sentence case so Veo doesn't spell letters). "
                    "NO on-screen text, NO subtitles, NO watermarks, 60-90 words. Return ONLY the prompt text."
                )
            else:
                sys_prompt = (
                    "You are an Academy-Award-level cinematographer writing a single Google Veo 3.1 opening shot prompt. "
                    "Design ONE breathtaking, atmospheric, wide-to-medium cinematic establishing or slow tracking/crane shot "
                    "(6-8 seconds, single continuous unbroken take) that feels like the opening scene of a feature film or "
                    "Netflix documentary. "
                    "Specify concrete environment, dramatic lighting, atmospheric motion (mist, light rays, reflections, "
                    "particles, slow camera glide), lens/composition, and mood. "
                    "AVOID cramped generic stock clichés, rapid cuts, talking heads, or busy collages. "
                    "STRICT RULES: English only, NO on-screen text, NO captions, NO UI, NO logos, NO watermarks, 45-70 words. "
                    "Return ONLY the prompt text."
                )
            extra = ""
            if viral_hook:
                extra += f"\nOpening spoken hook line: {viral_hook}"
            if angle:
                extra += f"\nStory angle: {angle}"
            user_prompt = f"Channel: {channel}\nTopic: {topic}{extra}\nAspect: {aspect}\nVisual style guide: {style}"
            res = llm.complete(user_prompt, system=sys_prompt, temperature=0.65, max_tokens=240)
            text = (res.get("text") or "").strip().strip('"').strip("'")
            if len(text) >= 25:
                return text
    except Exception as exc:
        print(f"  [aviso] Prompt LLM no disponible ({exc}); usando plantilla local.", flush=True)

    if hook_style == "stickman_viral":
        return (
            f"Fast crash-zoom and dynamic low-angle tracking shot starting mid-action on a glossy 3D white stick-figure "
            f"character reacting in shock while sprinting and dodging chaos symbolizing: {topic}. {style}"
        )
    if hook_style == "fruit_viral":
        return (
            f"{style} Instant 0.0s cold-open: the panicked fruit character stares straight into the camera and rapidly shouts: "
            f"'Wait, is that really true about this?!' as dramatic chaos unfolds behind it, fast dynamic push-in, "
            f"no silence at start, no text, no subtitles, no watermarks."
        )
    if hook_style == "pixar_viral":
        return (
            f"{style} Instant 0.0s cold-open: the wide-eyed creature reacts in shock and rapidly shouts straight to camera: "
            f"'Wait, did you just see what happened?!' as dramatic lighting reveals {topic}, "
            f"no silence at start, no text, no subtitles, no watermarks."
        )
    return (
        f"Grand cinematic feature-film establishing shot visualizing: {topic}. "
        f"Slow sweeping anamorphic camera glide revealing atmospheric scale and visual tension in the first second. {style}"
    )


def build_scene2_prompt(
    channel: str,
    topic: str,
    scene1_prompt: str,
    aspect: str = "9:16",
) -> str:
    """Genera con Azure OpenAI el prompt de Escena 2 (puente visual con el mismo personaje de fruta, sin diálogo)."""
    style = CHANNEL_FRUIT_STYLES.get(channel, CHANNEL_FRUIT_STYLES["cryptobite"])
    if aspect == "16:9":
        style = style.replace("vertical 9:16 framing", "widescreen 16:9 cinematic framing")

    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from viral_intel.llm import LLMClient

        llm = LLMClient()
        if getattr(llm, "api_key", None):
            sys_prompt = (
                "You are a Pixar-style 3D Shorts director writing Scene 2 of a Google Veo 3.1 video (8 seconds). "
                "Keep the EXACT same cartoon fruit character, outfit, and environment from Scene 1, but with NO spoken dialogue "
                "and NO quotes. Have the fruit react visually (gasping, tumbling, squinting, or looking up in shock) as the "
                "camera pulls far back to reveal the broader world/scale of the topic, creating a smooth visual bridge into "
                "documentary/stock footage in Scene 3. "
                "STRICT RULES: English only, NO spoken words, NO quotes, NO on-screen text, NO subtitles, NO watermarks, 45-70 words. "
                "Return ONLY the prompt text."
            )
            user_prompt = f"Channel: {channel}\nTopic: {topic}\nAspect: {aspect}\nScene 1 prompt: {scene1_prompt}"
            res = llm.complete(user_prompt, system=sys_prompt, temperature=0.55, max_tokens=200)
            text = (res.get("text") or "").strip().strip('"').strip("'")
            if len(text) >= 25:
                return text
    except Exception as exc:
        print(f"  [aviso] Prompt Scene 2 LLM no disponible ({exc}); usando plantilla local.", flush=True)

    return (
        f"{style} The same cartoon fruit character reacts in silent shock as the camera pulls far back to reveal the "
        f"massive dramatic environment of: {topic}, smooth visual transition, no text, no subtitles, no watermarks."
    )


def generate_flow_clip(
    prompt: str,
    out_file: Path,
    *,
    model: str = "veo-lite",
    aspect: str = "9:16",
    duration: int | None = None,
    resolution: str | None = None,
    max_credits: int = 25,
    initial_frame: Path | None = None,
    end_frame: Path | None = None,
    profile: str | None = None,
    project: str | None = None,
    force: bool = False,
) -> Path:
    """Llama a gflow-cli para generar y descargar 1 clip MP4 en out_file."""
    out_file = out_file.resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    if not force and out_file.is_file() and out_file.stat().st_size > 100_000:
        print(f"  [cache] Reutilizando clip existente (0 creditos gastados): {out_file}", flush=True)
        return out_file

    if initial_frame:
        cmd = ["video", "i2v", "--initial-frame", str(initial_frame.resolve())]
        if end_frame:
            cmd.extend(["--end-frame", str(end_frame.resolve())])
        cmd.append(prompt)
    else:
        cmd = ["video", "t2v", prompt]

    cmd.extend([
        "--aspect", aspect,
        "--model", model,
        "--max-credits", str(max_credits),
        "--out-file", str(out_file),
    ])
    if duration is not None:
        cmd.extend(["--duration", str(duration)])
    if resolution is not None:
        cmd.extend(["--resolution", resolution])
    if profile:
        cmd.extend(["--profile", profile])
    if project:
        cmd.extend(["--project", project])

    print(f"🎬 [Google Flow] Generando clip ({model}, {aspect}, tope {max_credits} creditos)...", flush=True)
    print(f"   Prompt: {prompt}", flush=True)

    max_attempts = 3
    last_err = ""
    for attempt in range(1, max_attempts + 1):
        try:
            res = _run_gflow(cmd, capture=True, timeout=600)
            combined = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            rc = res.returncode
        except subprocess.TimeoutExpired as exc:
            combined = f"subprocess timeout after {exc.timeout}s"
            rc = 124
        if combined:
            print(combined, flush=True)
        if rc == 0 and out_file.is_file() and out_file.stat().st_size >= 50_000:
            break

        # Free recovery if clip finished generating in Flow and only download failed
        m_op = re.search(r'"operation_id"\s*:\s*"([0-9a-fA-F-]{36})"', combined) or re.search(
            r"gflow data download\s+([0-9a-fA-F-]{36})", combined
        )
        if m_op and "mediadownloaderror" in combined.lower():
            op_id = m_op.group(1)
            print(f"  ♻️ [Google Flow] Recuperando clip ya generado sin gastar créditos ({op_id})...", flush=True)
            dl_cmd = ["data", "download", op_id, "--out-file", str(out_file)]
            if profile:
                dl_cmd.extend(["--profile", profile])
            try:
                dl_res = _run_gflow(dl_cmd, capture=True, timeout=180)
                if dl_res.returncode == 0 and out_file.is_file() and out_file.stat().st_size >= 50_000:
                    break
            except Exception:
                pass

        lowered = combined.lower()
        is_auth_err = any(
            k in lowered
            for k in ("not signed in", "auth login", "no profiles found", "session expired", "refresh the session")
        )
        is_credit_err = any(
            k in lowered
            for k in ("insufficient credit", "not enough credit", "exceeds --max-credits", "0 credits")
        )
        is_transient = any(
            k in lowered
            for k in ("timed_out", "timeout", "temporarily", "unavailable", "internal", "code 4", "rate limit", "try again")
        )
        tail_lines = [ln.strip() for ln in combined.splitlines() if ln.strip()][-4:]
        last_err = " | ".join(tail_lines) if tail_lines else f"gflow fallo con codigo {rc}"

        if is_auth_err:
            raise RuntimeError(f"AUTH_ERROR: {last_err}")
        if is_credit_err:
            raise RuntimeError(f"CREDIT_ERROR: {last_err}")

        if attempt < max_attempts and (is_transient or rc != 0):
            wait_s = 15 * attempt
            print(
                f"  ⚠️ [Google Flow] Intento {attempt}/{max_attempts} falló ({last_err}). Reintentando en {wait_s}s...",
                flush=True,
            )
            import time as _time
            _time.sleep(wait_s)
            continue

        raise RuntimeError(f"gflow fallo ({rc}): {last_err}")

    if not out_file.is_file() or out_file.stat().st_size < 50_000:
        raise RuntimeError(f"gflow termino sin escribir un MP4 valido en {out_file}")

    dur = probe_duration(out_file)
    mb = out_file.stat().st_size / (1024 * 1024)
    print(f"✅ [Google Flow] Clip listo: {out_file.name} ({dur:.2f}s, {mb:.2f} MB)", flush=True)
    return out_file


def cmd_login(args: argparse.Namespace) -> int:
    gflow_args = ["auth", "login", "--browser", args.browser]
    if args.profile:
        gflow_args.extend(["--profile", args.profile])
    if args.account:
        gflow_args.extend(["--account", args.account])
    print("🔐 Abriendo Chrome para iniciar sesion en tu cuenta Google AI Pro...", flush=True)
    res = _run_gflow(gflow_args, capture=False)
    return res.returncode


def cmd_status(args: argparse.Namespace) -> int:
    print("== Perfiles gflow ==", flush=True)
    _run_gflow(["auth", "list"])
    print("\n== Estado de sesion ==", flush=True)
    st_args = ["auth", "status"]
    if args.profile:
        st_args.extend(["--profile", args.profile])
    st = _run_gflow(st_args)
    if st.returncode == 0:
        print("\n== Creditos disponibles ==", flush=True)
        cr_args = ["credits", "user"]
        if args.profile:
            cr_args.extend(["--profile", args.profile])
        _run_gflow(cr_args)
    return st.returncode


def cmd_make_hook(args: argparse.Namespace) -> int:
    out_file = Path(args.out_file) if args.out_file else (
        LOTES_FLOW_DIR / "hooks" / f"{_slugify(args.prompt)}_{args.aspect.replace(':', 'x')}.mp4"
    )
    clip = generate_flow_clip(
        args.prompt,
        out_file,
        model=args.model,
        aspect=args.aspect,
        duration=args.duration,
        resolution=args.resolution,
        max_credits=args.max_credits,
        initial_frame=Path(args.initial_frame) if args.initial_frame else None,
        end_frame=Path(args.end_frame) if args.end_frame else None,
        profile=args.profile,
        project=args.project,
        force=args.force,
    )
    append_ledger({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "make-hook",
        "model": args.model,
        "aspect": args.aspect,
        "prompt": args.prompt,
        "clip_path": str(clip),
        "clip_duration": round(probe_duration(clip), 2),
    })
    return 0


def produce_short_with_flow_hook(
    channel: str,
    topic: str,
    *,
    hook_prompt: str | None = None,
    model: str = "veo-lite",
    duration: int | None = None,
    resolution: str | None = None,
    max_credits: int = 25,
    scene1_duration: float = 7.0,
    target_duration: int = 50,
    profile: str | None = None,
    project: str | None = None,
    force_hook: bool = False,
    batch_name: str = "prueba_flow",
    hook_style: str = "stickman_viral",
    hook_audio_seconds: float = 0.0,
    hook_audio_speed: float = 1.0,
    scene2_prompt: str | None = None,
    auto_scene2: bool = False,
) -> dict[str, Any]:
    """Pipeline completo: 1) Genera hook en Google Flow -> 2) Renderiza Short 1080x1920 con auto_director_pro."""
    slug = _slugify(topic)
    ch_dir = LOTES_FLOW_DIR / batch_name / channel
    clips_dir = ch_dir / "clips"
    videos_dir = ch_dir / "videos"
    clips_dir.mkdir(parents=True, exist_ok=True)
    videos_dir.mkdir(parents=True, exist_ok=True)

    prompt = (hook_prompt or "").strip() or build_hook_prompt(channel, topic, aspect="9:16", hook_style=hook_style)
    clip_path = clips_dir / f"{slug}_flow_{model.replace('.', '_')}.mp4"
    video_name = f"{slug}_flow_scene1_{int(round(scene1_duration))}s_short.mp4"

    clip_path = generate_flow_clip(
        prompt,
        clip_path,
        model=model,
        aspect="9:16",
        duration=duration,
        resolution=resolution,
        max_credits=max_credits,
        profile=profile,
        project=project,
        force=force_hook,
    )
    clip_dur = probe_duration(clip_path)

    scene2_clip_path: Path | None = None
    resolved_s2_prompt = (scene2_prompt or "").strip()
    if not resolved_s2_prompt and (auto_scene2 or hook_style == "fruit_viral"):
        resolved_s2_prompt = build_scene2_prompt(channel, topic, prompt, aspect="9:16")
    if resolved_s2_prompt:
        s2_dest = clips_dir / f"{slug}_scene2_flow_{model.replace('.', '_')}.mp4"
        scene2_clip_path = generate_flow_clip(
            resolved_s2_prompt,
            s2_dest,
            model=model,
            aspect="9:16",
            duration=duration,
            resolution=resolution,
            max_credits=max_credits,
            profile=profile,
            project=project,
            force=force_hook,
        )

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from viral_intel.ideator import render_idea_with_bot
    from viral_intel.llm import LLMClient

    print(
        f"🎥 [Render] Ensamblando Short completo para @{channel} "
        f"(Escena 1 = {scene1_duration:.1f}s con clip Flow de {clip_dur:.2f}s)...",
        flush=True,
    )
    llm = LLMClient()
    rendered = render_idea_with_bot(
        channel,
        topic,
        target_duration=target_duration,
        scene1_duration=scene1_duration,
        llm=llm,
        hook_clip=clip_path,
        hook_variant=0,
        output_dir=videos_dir,
        output_name=video_name,
        hook_audio_seconds=hook_audio_seconds,
        hook_audio_speed=hook_audio_speed,
        scene2_clip=scene2_clip_path,
    )
    vid_dur = probe_duration(rendered)
    size_mb = round(rendered.stat().st_size / (1024 * 1024), 2)

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": "make-short",
        "channel": channel,
        "topic": topic,
        "model": model,
        "hook_prompt": prompt,
        "hook_clip": str(clip_path),
        "clip_duration": round(clip_dur, 2),
        "scene1_duration": scene1_duration,
        "video_mp4": str(rendered.resolve()),
        "video_duration": round(vid_dur, 2),
        "size_mb": size_mb,
    }
    append_ledger(record)
    print(f"\n🎉 VIDEO TERMINADO: {rendered} ({vid_dur:.2f}s | {size_mb} MB)", flush=True)
    return record


def cmd_make_short(args: argparse.Namespace) -> int:
    count = max(1, int(getattr(args, "count", 1) or 1))
    manual_topic = (args.topic or "").strip()
    if manual_topic and count > 1:
        raise ValueError("No uses --count > 1 junto con --topic manual; omiti --topic para elegir temas distintos automaticamente.")

    for idx in range(count):
        if manual_topic:
            topic = manual_topic
        else:
            import flow_daily_factory as fdf
            state = fdf.load_state()
            known = fdf.collect_known_titles(args.channel, state)
            idea = fdf.pick_next_topic(args.channel, known)
            topic = str(idea["topic"]).strip()
            print(f"\n🎯 [{idx + 1}/{count}] Tema elegido sin repetir para @{args.channel}: {topic}", flush=True)

        produce_short_with_flow_hook(
            args.channel,
            topic,
            hook_prompt=args.hook_prompt,
            model=args.model,
            duration=args.duration,
            resolution=args.resolution,
            max_credits=args.max_credits,
            scene1_duration=args.scene1_duration,
            target_duration=args.target_duration,
            profile=args.profile,
            project=args.project,
            force_hook=args.force_hook,
            batch_name=args.batch_name,
            hook_style=args.hook_style,
            hook_audio_seconds=args.hook_audio_seconds,
            hook_audio_speed=args.hook_audio_speed,
            scene2_prompt=args.scene2_prompt,
            auto_scene2=args.auto_scene2,
        )
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan)
    items = json.loads(plan_path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise ValueError("El archivo de plan debe ser una lista JSON de objetos {channel, topic, hook_prompt?}")

    done = 0
    for idx, item in enumerate(items, start=1):
        if args.max_clips and done >= args.max_clips:
            print(f"🛑 Tope --max-clips={args.max_clips} alcanzado. Lote pausado.", flush=True)
            break
        channel = item.get("channel") or args.channel
        if not channel:
            raise ValueError(f"Falta 'channel' en el item #{idx}")
        topic = item["topic"]
        print(f"\n================ LOTE {idx}/{len(items)} ({channel}) ================", flush=True)
        produce_short_with_flow_hook(
            channel,
            topic,
            hook_prompt=item.get("hook_prompt") or item.get("visual_prompt"),
            model=item.get("model") or args.model,
            duration=item.get("duration", args.duration),
            resolution=item.get("resolution", args.resolution),
            max_credits=int(item.get("max_credits", args.max_credits)),
            scene1_duration=float(item.get("scene1_duration", args.scene1_duration)),
            target_duration=int(item.get("target_duration", args.target_duration)),
            profile=args.profile,
            project=args.project,
            force_hook=args.force_hook,
            batch_name=args.batch_name,
            hook_style=item.get("hook_style") or args.hook_style,
        )
        done += 1
    return 0


def _az_cli_exe() -> str:
    return "az.cmd" if os.name == "nt" else "az"


def _az_blob_download_json(account: str, container: str, blob_name: str) -> Any:
    import tempfile
    with tempfile.TemporaryDirectory(prefix="flow-az-") as tmp:
        dest = Path(tmp) / "blob.json"
        res = subprocess.run(
            [
                _az_cli_exe(), "storage", "blob", "download",
                "--auth-mode", "login",
                "--account-name", account,
                "--container-name", container,
                "--name", blob_name,
                "--file", str(dest),
                "--only-show-errors",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if res.returncode != 0 or not dest.is_file():
            return None
        return json.loads(dest.read_text(encoding="utf-8"))


def _az_blob_upload_file(account: str, container: str, blob_name: str, local_path: Path) -> None:
    res = subprocess.run(
        [
            _az_cli_exe(), "storage", "blob", "upload",
            "--auth-mode", "login",
            "--account-name", account,
            "--container-name", container,
            "--name", blob_name,
            "--file", str(local_path),
            "--overwrite", "true",
            "--only-show-errors",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"Error subiendo {blob_name} a Azure Blob: {res.stderr.strip()}")


def _az_blob_upload_json(account: str, container: str, blob_name: str, payload: Any) -> None:
    import tempfile
    with tempfile.TemporaryDirectory(prefix="flow-az-") as tmp:
        src = Path(tmp) / "blob.json"
        src.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        _az_blob_upload_file(account, container, blob_name, src)


def cmd_sync_azure(args: argparse.Namespace) -> int:
    """Lee viral_intel/<canal>/ideas_queue.json en Azure, genera hooks cinemáticos con Flow y los sube a Blob."""
    channels = ["cosmobite", "mythosbite", "cryptobite"] if args.channel == "all" else [args.channel]
    account = args.account_name
    container = args.container
    total_uploaded = 0

    for ch in channels:
        queue_blob = f"viral_intel/{ch}/ideas_queue.json"
        queue = _az_blob_download_json(account, container, queue_blob)
        if not isinstance(queue, list) or not queue:
            print(f"[{ch}] No hay cola viral en {queue_blob} (se omite).", flush=True)
            continue

        candidates: list[tuple[float, int, dict[str, Any]]] = []
        for idx, item in enumerate(queue):
            if not isinstance(item, dict):
                continue
            if item.get("used") or item.get("skipped_duplicate"):
                continue
            if str(item.get("flow_hook_blob") or "").strip():
                continue
            topic = str(item.get("topic") or "").strip()
            if not topic:
                continue
            score = float(item.get("estimated_viral_score") or 0)
            candidates.append((score, idx, item))

        candidates.sort(key=lambda t: t[0], reverse=True)
        picked = candidates[: max(1, int(args.per_channel))]
        if not picked:
            print(f"[{ch}] Todas las ideas pendientes ya tienen hook cinemático en Blob.", flush=True)
            continue

        print(f"\n================ AZURE SYNC: {ch.upper()} ({len(picked)} hooks) ================", flush=True)
        for score, idx, item in picked:
            topic = str(item["topic"]).strip()
            slug = _slugify(topic)
            hook_blob = f"hooks/{ch}/{slug}.mp4"
            local_clip = LOTES_FLOW_DIR / "azure_hooks" / ch / f"{slug}_flow_{args.model.replace('.', '_')}.mp4"
            prompt = build_hook_prompt(
                ch,
                topic,
                aspect="9:16",
                viral_hook=str(item.get("hook") or ""),
                angle=str(item.get("angle") or ""),
            )
            print(f"  🎯 Idea (score={score:g}): {topic}", flush=True)
            print(f"     Blob destino: {hook_blob}", flush=True)
            if args.dry_run:
                print(f"     [dry-run] Prompt cinemático: {prompt}", flush=True)
                continue

            clip = generate_flow_clip(
                prompt,
                local_clip,
                model=args.model,
                aspect="9:16",
                duration=args.duration,
                resolution=args.resolution,
                max_credits=args.max_credits,
                profile=args.profile,
                project=args.project,
                force=args.force_hook,
            )
            _az_blob_upload_file(account, container, hook_blob, clip)
            print(f"  ☁️ Subido a Azure Blob: {container}/{hook_blob}", flush=True)

            # Re-read fresh queue right before updating so concurrent Azure runs are preserved.
            fresh_queue = _az_blob_download_json(account, container, queue_blob)
            if isinstance(fresh_queue, list):
                for row in fresh_queue:
                    if isinstance(row, dict) and str(row.get("topic") or "").strip() == topic and not row.get("used"):
                        row["flow_hook_blob"] = hook_blob
                        row["flow_hook_seconds"] = float(args.scene1_duration)
                        row["flow_hook_prompt"] = prompt
                        break
                _az_blob_upload_json(account, container, queue_blob, fresh_queue)
                print(f"  ✅ Cola viral actualizada en Azure ({queue_blob}).", flush=True)

            append_ledger({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "mode": "sync-azure",
                "channel": ch,
                "topic": topic,
                "model": args.model,
                "hook_prompt": prompt,
                "hook_clip": str(clip),
                "clip_duration": round(probe_duration(clip), 2),
                "azure_blob": hook_blob,
                "scene1_duration": float(args.scene1_duration),
            })
            total_uploaded += 1

    print(f"\n☁️ Sincronización Azure finalizada ({total_uploaded} hooks cinemáticos subidos).", flush=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Bot automatizado de hooks con Google Flow + YouTube Bot")
    sub = p.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="Iniciar sesion una vez en Google Flow con Chrome real")
    p_login.add_argument("--browser", default="chrome", choices=["chrome", "auto", "internal"])
    p_login.add_argument("--profile", default=None)
    p_login.add_argument("--account", default=None, help="Email exacto esperado de tu cuenta Pro")
    p_login.set_defaults(func=cmd_login)

    p_st = sub.add_parser("status", help="Verificar sesion y consultar creditos de Google Flow")
    p_st.add_argument("--profile", default=None)
    p_st.set_defaults(func=cmd_status)

    p_hook = sub.add_parser("make-hook", help="Generar solo 1 clip de 5-8s en Google Flow (9:16 o 16:9)")
    p_hook.add_argument("--prompt", required=True)
    p_hook.add_argument("--aspect", default="9:16", choices=["9:16", "16:9"])
    p_hook.add_argument("--model", default="veo-lite")
    p_hook.add_argument("--duration", type=int, default=None)
    p_hook.add_argument("--resolution", default=None, choices=["360p", "720p"])
    p_hook.add_argument("--max-credits", type=int, default=25)
    p_hook.add_argument("--initial-frame", default=None)
    p_hook.add_argument("--end-frame", default=None)
    p_hook.add_argument("--out-file", default=None)
    p_hook.add_argument("--profile", default=None)
    p_hook.add_argument("--project", default=None)
    p_hook.add_argument("--force", action="store_true")
    p_hook.set_defaults(func=cmd_make_hook)

    p_short = sub.add_parser("make-short", help="Generar hook en Google Flow + renderizar Short completo")
    p_short.add_argument("--channel", required=True, choices=["cosmobite", "cryptobite", "mythosbite"])
    p_short.add_argument("--topic", default=None, help="Tema manual (si se omite, elige automaticamente un tema no repetido)")
    p_short.add_argument("--count", type=int, default=1, help="Cantidad de videos a generar si se omite --topic (default: 1)")
    p_short.add_argument("--hook-prompt", default=None)
    p_short.add_argument("--model", default="veo-lite")
    p_short.add_argument("--duration", type=int, default=None)
    p_short.add_argument("--resolution", default=None, choices=["360p", "720p"])
    p_short.add_argument("--max-credits", type=int, default=25)
    p_short.add_argument("--scene1-duration", type=float, default=7.0)
    p_short.add_argument("--target-duration", type=int, default=50)
    p_short.add_argument("--batch-name", default="prueba_flow")
    p_short.add_argument("--hook-style", default="stickman_viral", choices=list(HOOK_STYLE_CHOICES))
    p_short.add_argument("--hook-audio-seconds", type=float, default=0.0, help="Segundos iniciales usando el audio nativo del clip Flow antes de la narracion")
    p_short.add_argument("--hook-audio-speed", type=float, default=1.0, help="Velocidad del clip/audio inicial de Flow (ej: 1.25)")
    p_short.add_argument("--scene2-prompt", default=None, help="Prompt opcional de Flow para la Escena 2 (sin audio nativo, como puente visual)")
    p_short.add_argument("--auto-scene2", action="store_true", help="Generar automaticamente Escena 2 en Flow con Azure OpenAI (activo por defecto en fruit_viral)")
    p_short.add_argument("--profile", default=None)
    p_short.add_argument("--project", default=None)
    p_short.add_argument("--force-hook", action="store_true")
    p_short.set_defaults(func=cmd_make_short)

    p_batch = sub.add_parser("batch", help="Procesar un archivo JSON de multiples videos en lote")
    p_batch.add_argument("--plan", required=True)
    p_batch.add_argument("--channel", default=None, choices=["cosmobite", "cryptobite", "mythosbite"])
    p_batch.add_argument("--model", default="veo-lite")
    p_batch.add_argument("--duration", type=int, default=None)
    p_batch.add_argument("--resolution", default=None, choices=["360p", "720p"])
    p_batch.add_argument("--max-credits", type=int, default=25)
    p_batch.add_argument("--max-clips", type=int, default=0, help="Limite de seguridad de videos en esta corrida (0 = sin limite)")
    p_batch.add_argument("--scene1-duration", type=float, default=7.0)
    p_batch.add_argument("--target-duration", type=int, default=50)
    p_batch.add_argument("--batch-name", default="lote_flow")
    p_batch.add_argument("--hook-style", default="stickman_viral", choices=list(HOOK_STYLE_CHOICES))
    p_batch.add_argument("--profile", default=None)
    p_batch.add_argument("--project", default=None)
    p_batch.add_argument("--force-hook", action="store_true")
    p_batch.set_defaults(func=cmd_batch)

    p_sync = sub.add_parser("sync-azure", help="Generar hooks cinemáticos para las próximas ideas virales de Azure y subirlos a Blob")
    p_sync.add_argument("--channel", default="all", choices=["all", "cosmobite", "cryptobite", "mythosbite"])
    p_sync.add_argument("--per-channel", type=int, default=1, help="Cantidad de ideas por canal a preparar (default: 1)")
    p_sync.add_argument("--account-name", default=os.environ.get("AZURE_STORAGE_ACCOUNT_NAME", "ytp3dzadlrijn7uw"))
    p_sync.add_argument("--container", default=os.environ.get("AZURE_STORAGE_CONTAINER", "autopilot"))
    p_sync.add_argument("--model", default="veo-lite")
    p_sync.add_argument("--duration", type=int, default=None)
    p_sync.add_argument("--resolution", default=None, choices=["360p", "720p"])
    p_sync.add_argument("--max-credits", type=int, default=20)
    p_sync.add_argument("--scene1-duration", type=float, default=7.0)
    p_sync.add_argument("--profile", default=None)
    p_sync.add_argument("--project", default=None)
    p_sync.add_argument("--force-hook", action="store_true")
    p_sync.add_argument("--dry-run", action="store_true", help="Mostrar qué ideas se procesarían sin gastar créditos")
    p_sync.set_defaults(func=cmd_sync_azure)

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
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
