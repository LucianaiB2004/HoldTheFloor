#!/usr/bin/env python3
"""Generate a crisp 1080p captioned & narrated demo video for HoldTheFloor (The IRIS 5 Hackathon).

Pipeline:
1. Capture real 1920x1080 screenshots of the live running app (http://127.0.0.1:8787) via Playwright.
2. Render clean 1920x1080 editorial title/architecture/closing cards via Pillow (Atkinson-style clean typography).
3. Synthesize natural English narration per scene via edge-tts (or optional Sign-Speak /v1/audio/speech MP3).
4. Write synchronized SRT captions (`demo/HoldTheFloor_demo.srt`) AND burn high-contrast open captions into
   `demo/HoldTheFloor_demo.mp4` (H.264 + AAC, YouTube/Vimeo ready, <= 2m15s).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / "demo"
SHOTS_DIR = ROOT / "docs" / "screenshots"
WORK_DIR = DEMO_DIR / "_build"
APP_URL = "http://127.0.0.1:8787"
W, H = 1920, 1080
VOICE = "en-US-AriaNeural"

SCENES = [
    {
        "id": "01_hook",
        "type": "card",
        "kicker": "THE IRIS 5 HACKATHON  ·  BUILD WITH SIGN-SPEAK",
        "title": "HoldTheFloor",
        "subtitle": "Never hear \"it doesn't matter\" again.",
        "bullets": [
            "54% of Deaf & hard-of-hearing respondents report regular exclusion (RNID, 2024)",
            "430M+ people live with disabling hearing loss (WHO)",
            "3.5x higher listening effort causes fatigue and missed moments",
            "Captions capture words — HoldTheFloor recovers meaning and turn-taking",
        ],
        "narration": (
            "In a fast meeting, live captions scroll away in seconds. "
            "Fifty-four percent of Deaf and hard-of-hearing people report being told it doesn't matter when asking what they missed. "
            "HoldTheFloor solves both missed context and turn-taking using Sign-Speak IRIS 5."
        ),
    },
    {
        "id": "02_initial",
        "type": "shot",
        "shot": "01_desktop_initial.png",
        "label": "CALM INSTRUMENT UI  ·  ZERO-FRICTION ACCESS",
        "narration": (
            "Designed as a calm, high-contrast instrument with Atkinson Hyperlegible type, "
            "HoldTheFloor keeps Deaf autonomy first. It supports everyday meetings, not medical or legal interpreting. "
            "Judges can test immediately in demo mode or connect live API keys."
        ),
    },
    {
        "id": "03_catchup",
        "type": "shot",
        "shot": "02_desktop_catchup.png",
        "label": "WHAT DID I MISS?  ·  FOR YOU ALERT + PARALLEL THREADS",
        "narration": (
            "Here is a four-speaker sync with two parallel threads. "
            "When Maya asks Alex a question after the room changes to 312 and deadline moves to Friday 2 PM, a For You banner pulses. "
            "Pressing Space returns a one-glance briefing, exact facts, and a Plain-English avatar script."
        ),
    },
    {
        "id": "04_autonomy",
        "type": "shot",
        "shot": "03_desktop_draft_lowconf.png",
        "label": "DEAF AUTONOMY GATE  ·  CONFIDENCE HEDGING + /V1/FEEDBACK",
        "narration": (
            "Hold the Floor never speaks for a signer unchecked. "
            "When confidence is modest like zero point five six, the badge prompts careful review. "
            "Per-segment Accurate and Fix Error buttons send corrections straight to Sign-Speak's feedback endpoint."
        ),
    },
    {
        "id": "05_roomcard",
        "type": "shot",
        "shot": "04_desktop_room_card.png",
        "label": "HOLD THE FLOOR  ·  ROOM CARD + /V1/AUDIO/SPEECH",
        "narration": (
            "Only after you approve your draft does HoldTheFloor open a full-screen, high-contrast room card "
            "and optionally speak your words with Sign-Speak text-to-speech, or stay silent anytime."
        ),
    },
    {
        "id": "06_live_roundtrip",
        "type": "roundtrip",
        "kicker": "REAL LIVE SIGN-SPEAK API V1 ROUND-TRIP  ·  VERIFIED ON OUR ACCOUNT",
        "title": "Why Human Review Matters Even at 0.96 Confidence",
        "video_path": "public/samples/recap_avatar.mp4",
        "narration": (
            "Here is our live Sign-Speak round-trip playing a real s-l-g 3 avatar clip. "
            "We generated Room 312 for Friday at 2 PM, then fed it back into IRIS 5 Glance. "
            "At zero point nine six confidence, it returned the volunteers instead of Room 312 — proving why HoldTheFloor always asks you to confirm and submit a real feedback correction first."
        ),
    },
    {
        "id": "07_dark_webrtc",
        "type": "shot",
        "shot": "05_desktop_dark_webrtc.png",
        "label": "DARK HIGH-CONTRAST  ·  WEBRTC + SLG + UPLOAD FALLBACK",
        "narration": (
            "The server proxies the full v1 API securely: WebRTC with continuous captions, gaze-filtered Sign Activity Detection, "
            "transparent RGB-plus-alpha avatar compositing, REST clip uploads with SRT export, and eleven passing unit tests. "
            "Thank you for watching — hold the floor."
        ),
    },
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/calibrib.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf"]
    )
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def render_roundtrip_bg_png(scene: dict, out_path: Path) -> None:
    """Background layout with a crisp left slot reserved for the real Sign-Speak slg.3.md video."""
    img = Image.new("RGB", (W, H), "#0e1b1e")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, W, 12], fill="#4ed8ce")

    f_kicker = _load_font(24, bold=True)
    f_title = _load_font(48, bold=True)
    f_lbl = _load_font(22, bold=True)
    f_val = _load_font(29, bold=False)

    draw.text((64, 48), scene["kicker"], fill="#4ed8ce", font=f_kicker)
    draw.text((64, 88), scene["title"], fill="#f2f6f5", font=f_title)

    # Left video frame placeholder (video overlaid at x=64, y=188, w=760, h=540)
    draw.rounded_rectangle([58, 182, 830, 734], radius=20, fill="#14262a", outline="#4ed8ce", width=4)
    draw.text((68, 748), "Live output: POST /v1/sign/generations (slg.3.md · default-female · 4.98s)", fill="#a8c2c7", font=f_lbl)

    # Right live verification evidence card
    draw.rounded_rectangle([876, 182, W - 64, 734], radius=20, fill="#14262a", outline="#2d4c52", width=3)
    y = 216
    rows = [
        ("1. INPUT SIGNED BY SLG.3.MD", "#4ed8ce", "Hold on a second. Can we confirm Room 312 for Friday at 2 PM? Thank you."),
        ("2. IRIS 5 GLANCE OUTPUT  (CONF: 0.959 · SRT)", "#fbbf24", "Hold on a second. Can we confirm the volunteers for Friday at 2 PM?"),
        ("3. CAUGHT & CORRECTED  →  POST /V1/FEEDBACK (201)", "#6ee7b7", "\"Room 312\" replaced \"the volunteers\" — never spoken unchecked!"),
        ("4. VERIFIED ENDPOINTS  (GET /V1/USAGE · 14.46s)", "#4ed8ce", "client_secrets 201 · generations 202 · files 201 · translations 202 · feedback 201 · speech 200"),
    ]
    for label, color, val in rows:
        draw.text((916, y), label, fill=color, font=f_lbl)
        y += 32
        wrapped = textwrap.wrap(val, width=48)
        for line in wrapped:
            draw.text((916, y), line, fill="#eef4f5", font=f_val)
            y += 38
        y += 18

    img.save(out_path, "PNG")


def render_card_png(scene: dict, out_path: Path) -> None:
    img = Image.new("RGB", (W, H), "#0e1b1e")
    draw = ImageDraw.Draw(img)

    # Subtle architectural accent bar + quiet frame
    draw.rectangle([0, 0, W, 12], fill="#4ed8ce")
    draw.rounded_rectangle([96, 86, W - 96, H - 150], radius=28, fill="#14262a", outline="#2d4c52", width=3)

    f_kicker = _load_font(28, bold=True)
    f_title = _load_font(92, bold=True)
    f_sub = _load_font(42, bold=False)
    f_bullet = _load_font(33, bold=False)

    draw.text((160, 148), scene["kicker"], fill="#4ed8ce", font=f_kicker)
    draw.text((160, 212), scene["title"], fill="#f2f6f5", font=f_title)
    draw.text((160, 342), scene["subtitle"], fill="#fbbf24", font=f_sub)

    y = 446
    for b in scene["bullets"]:
        wrapped = textwrap.wrap(b, width=68)
        draw.ellipse([166, y + 14, 184, y + 32], fill="#4ed8ce")
        for idx, line in enumerate(wrapped):
            draw.text((208, y + idx * 46), line, fill="#dce6e8", font=f_bullet)
        y += max(1, len(wrapped)) * 46 + 22

    img.save(out_path, "PNG")


def capture_live_screenshots() -> None:
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=1.2)
        page = context.new_page()
        page.goto(APP_URL, wait_until="networkidle")
        page.wait_for_timeout(800)

        # 01: Initial calm workspace
        page.screenshot(path=str(SHOTS_DIR / "01_desktop_initial.png"))

        # 02: Load 4-speaker demo & real AI catch-up briefing
        page.get_by_role("button", name="Load meeting demo & catch up").click()
        page.wait_for_selector("#recovery-content:not([hidden])", timeout=40000)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(SHOTS_DIR / "02_desktop_catchup.png"))

        # 03: Select low-confidence draft + log segment feedback
        page.get_by_role("button", name="2. Ask to repeat slowly (low confidence)").click()
        page.wait_for_timeout(300)
        fix_btns = page.get_by_role("button", name="Report error for segment:")
        if fix_btns.count() > 0:
            fix_btns.first.click()
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS_DIR / "03_desktop_draft_lowconf.png"))

        # 04: High-contrast room card modal
        page.get_by_role("button", name="Show big card (silent)").click()
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS_DIR / "04_desktop_room_card.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(350)

        # 05: Dark high-contrast mode + Live WebRTC tab
        page.get_by_role("tab", name="Live WebRTC").click()
        page.get_by_role("button", name="Open settings and API diagnostics").click()
        page.wait_for_timeout(300)
        page.select_option("#theme-select", "dark")
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS_DIR / "05_desktop_dark_webrtc.png"))

        # Also save a crisp mobile shot for README docs
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="Open settings and API diagnostics").click()
        page.select_option("#theme-select", "system")
        page.keyboard.press("Escape")
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS_DIR / "06_mobile_overview.png"))

        browser.close()


def compose_screenshot_frame(shot_path: Path, label: str, out_path: Path) -> None:
    canvas = Image.new("RGB", (W, H), "#0e1518")
    draw = ImageDraw.Draw(canvas)

    # Top sleek context bar
    draw.rectangle([0, 0, W, 56], fill="#0e1b1e")
    f_label = _load_font(23, bold=True)
    draw.rectangle([0, 52, W, 56], fill="#4ed8ce")
    draw.text((40, 14), f"HoldTheFloor   |   {label}", fill="#f0f5f4", font=f_label)

    # Fit screenshot cleanly between top bar and caption safe zone (bottom 118px)
    shot = Image.open(shot_path).convert("RGB")
    avail_w = W - 64
    avail_h = H - 56 - 122
    scale = min(avail_w / shot.width, avail_h / shot.height)
    nw, nh = int(shot.width * scale), int(shot.height * scale)
    resized = shot.resize((nw, nh), Image.Resampling.LANCZOS)
    ox = (W - nw) // 2
    oy = 56 + (avail_h - nh) // 2
    canvas.paste(resized, (ox, oy))
    canvas.save(out_path, "PNG")


def overlay_caption_png(base_png: Path, caption_text: str, out_png: Path) -> None:
    img = Image.open(base_png).convert("RGBA")
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    f_cap = _load_font(30, bold=True)

    lines = textwrap.wrap(caption_text, width=78)
    line_h = 40
    box_h = len(lines) * line_h + 24
    y0 = H - box_h - 14
    draw.rounded_rectangle([90, y0, W - 90, H - 14], radius=14, fill=(10, 18, 22, 232), outline=(78, 216, 206, 180), width=2)
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=f_cap)
        lw = bbox[2] - bbox[0]
        draw.text(((W - lw) // 2, y0 + 12 + idx * line_h), line, fill=(248, 250, 250, 255), font=f_cap)

    combined = Image.alpha_composite(img, overlay).convert("RGB")
    combined.save(out_png, "PNG")


async def synth_audio(text: str, out_audio: Path) -> Path:
    """Priority: 1) Sign-Speak /v1/audio/speech (when credits active), 2) Windows offline System.Speech."""
    sys.path.insert(0, str(ROOT))
    try:
        import server as htf_server

        key = htf_server.CONFIG.sign_speak_key
        if key:
            st, raw, _ = htf_server.sign_speak_request(
                "POST",
                "/audio/speech",
                key,
                json_body={"input": text, "voice": "default-female", "language": "en"},
                timeout=60,
            )
            if st == 200 and raw:
                out_audio.write_bytes(raw)
                print("      audio source: Sign-Speak /v1/audio/speech")
                return out_audio
    except Exception:
        pass

    # Reliable offline fallback via Windows System.Speech (Microsoft Zira Desktop, en-US)
    wav_path = out_audio.with_suffix(".wav")
    safe_text = text.replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { $s.SelectVoice('Microsoft Zira Desktop') } catch {}; "
        "$s.Rate = 0; "
        f"$s.SetOutputToWaveFile('{str(wav_path)}'); "
        f"$s.Speak('{safe_text}'); "
        "$s.Dispose()"
    )
    subprocess.check_call(["powershell", "-NoProfile", "-Command", ps_script])
    print("      audio source: Windows System.Speech (offline)")
    return wav_path


def get_duration(media_path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(media_path),
        ],
        text=True,
    ).strip()
    return float(out)


def fmt_srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_caption_chunks(text: str, max_chars: int = 128) -> list[str]:
    sentences = [s.strip() for s in text.replace("—", ", ").split(". ") if s.strip()]
    chunks: list[str] = []
    cur = ""
    for sent in sentences:
        piece = sent if sent.endswith((".", "!", "?")) else sent + "."
        if not cur:
            cur = piece
        elif len(cur) + 1 + len(piece) <= max_chars:
            cur += " " + piece
        else:
            chunks.append(cur)
            cur = piece
    if cur:
        chunks.append(cur)
    return chunks


def build_video() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    skip_shots = "--skip-shots" in sys.argv
    if not skip_shots:
        print("1/4 Capturing real 1080p screenshots from", APP_URL)
        capture_live_screenshots()
    else:
        print("1/4 Reusing existing screenshots in", SHOTS_DIR)

    print("2/4 Synthesizing English narration and rendering frames")
    srt_entries: list[str] = []
    srt_idx = 1
    cursor = 0.0
    segment_mp4s: list[Path] = []

    for scene in SCENES:
        sid = scene["id"]
        audio_path = asyncio.run(synth_audio(scene["narration"], WORK_DIR / f"{sid}.mp3"))
        dur = get_duration(audio_path) + 0.45

        base_png = WORK_DIR / f"{sid}_base.png"
        if scene["type"] == "card":
            render_card_png(scene, base_png)
        elif scene["type"] == "roundtrip":
            render_roundtrip_bg_png(scene, base_png)
        else:
            compose_screenshot_frame(SHOTS_DIR / scene["shot"], scene["label"], base_png)

        chunks = split_caption_chunks(scene["narration"])
        chunk_total_chars = sum(len(c) for c in chunks) or 1
        chunk_clips: list[Path] = []
        local_t = 0.0
        for ci, chunk in enumerate(chunks):
            c_dur = dur * (len(chunk) / chunk_total_chars)
            frame_png = WORK_DIR / f"{sid}_c{ci}.png"
            overlay_caption_png(base_png, chunk, frame_png)
            srt_entries.append(
                f"{srt_idx}\n{fmt_srt_time(cursor + local_t)} --> {fmt_srt_time(cursor + local_t + c_dur)}\n{chunk}\n"
            )
            srt_idx += 1
            clip_mp4 = WORK_DIR / f"{sid}_c{ci}.mp4"
            if scene["type"] == "roundtrip":
                rt_video = ROOT / scene["video_path"]
                subprocess.check_call(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-loop", "1", "-t", f"{c_dur:.3f}", "-i", str(frame_png),
                        "-stream_loop", "-1", "-i", str(rt_video),
                        "-filter_complex",
                        "[1:v]scale=760:540:force_original_aspect_ratio=decrease,pad=760:540:(ow-iw)/2:(oh-ih)/2:color=#f8f9f7[av];"
                        "[0:v][av]overlay=64:188:shortest=1,fps=24,format=yuv420p[v]",
                        "-map", "[v]", "-t", f"{c_dur:.3f}",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "22",
                        str(clip_mp4),
                    ]
                )
            else:
                subprocess.check_call(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-loop", "1", "-t", f"{c_dur:.3f}", "-i", str(frame_png),
                        "-vf", "fps=24,format=yuv420p",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "22",
                        str(clip_mp4),
                    ]
                )
            chunk_clips.append(clip_mp4)
            local_t += c_dur

        concat_txt = WORK_DIR / f"{sid}_chunks.txt"
        concat_txt.write_text("\n".join(f"file '{c.as_posix()}'" for c in chunk_clips), encoding="utf-8")
        vid_only = WORK_DIR / f"{sid}_vid.mp4"
        subprocess.check_call(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(vid_only)]
        )

        seg_mp4 = WORK_DIR / f"{sid}_final.mp4"
        subprocess.check_call(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", str(vid_only), "-i", str(audio_path),
                "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
                "-shortest", "-af", "apad", "-t", f"{dur:.3f}",
                str(seg_mp4),
            ]
        )
        segment_mp4s.append(seg_mp4)
        cursor += dur
        print(f"   Scene {sid}: {dur:.2f}s ({len(chunks)} caption chunks)")

    print("3/4 Concatenating final video + writing SRT captions")
    all_txt = WORK_DIR / "all_segments.txt"
    all_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in segment_mp4s), encoding="utf-8")
    out_mp4 = DEMO_DIR / "HoldTheFloor_demo.mp4"
    subprocess.check_call(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(all_txt),
            "-c", "copy", "-movflags", "+faststart",
            str(out_mp4),
        ]
    )

    out_srt = DEMO_DIR / "HoldTheFloor_demo.srt"
    out_srt.write_text("\n".join(srt_entries), encoding="utf-8")

    total = get_duration(out_mp4)
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    meta = {"video": str(out_mp4), "srt": str(out_srt), "duration_s": round(total, 2), "size_mb": round(size_mb, 2)}
    print("4/4 DONE:", json.dumps(meta, indent=2))
    if total > 180:
        print("WARNING: Video exceeded 180s hackathon limit!", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    build_video()
