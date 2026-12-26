# HoldTheFloor

**Never hear “it doesn’t matter” again.**  
A real-time ASL turn-taking and conversation-recovery companion built for **The IRIS 5 Hackathon: Build with Sign-Speak**.

> **Scope & Ethics:** Designed for everyday group conversations, classes, and team meetings. HoldTheFloor **never** speaks for a Deaf signer automatically — every signed draft is reviewed and confirmed by the signer first. It is **not** a replacement for certified sign language interpreters in medical, legal, or high-stakes settings.

---

## Why This Matters (30% Impact Criterion)

Existing tools capture **linear captions** — they rarely help Deaf and hard-of-hearing participants **recover missed context** or **claim the floor** once a moment passes:

- **54%** of surveyed Deaf and hard-of-hearing people report regularly being excluded from conversations, often told *“it doesn’t matter”* when they ask what was said (RNID, 2024).
- **430M+** people worldwide live with disabling hearing loss (WHO).
- **3.5×** higher listening effort is reported even in mild/moderate hearing loss, causing fatigue and momentary gaps in group conversations.

**HoldTheFloor** closes both sides of that gap in one calm interface:
1. **Catch up in one glance (`Space`):** Separates parallel threads, flags questions *addressed to you*, preserves exact changed times/rooms/deadlines verbatim, and produces a Plain-English script signed by a **Sign-Speak avatar (`slg.3.md`)**.
2. **Hold the floor hands-free:** Detects when you look at the camera and sign via **IRIS 5 + `sign-activity-detection`**, streams tentative → finalizing → final phrases via **`slr-continuous`**, shows recognition **confidence** honestly, lets you **edit and confirm your own words**, posts corrections to **`POST /v1/feedback`**, then opens a **full-screen high-contrast room card** + **`/v1/audio/speech` TTS**.

---

## Screenshots

| Catch-up Briefing + "For You" Alert | High-Contrast Room Card | Dark Mode + Live WebRTC |
| --- | --- | --- |
| ![Catch-up briefing](docs/screenshots/02_desktop_catchup.png) | ![Room card modal](docs/screenshots/04_desktop_room_card.png) | ![Dark mode WebRTC](docs/screenshots/05_desktop_dark_webrtc.png) |

## Live Demo Video & Deployment

- **Demo video (1m 46s, captioned & narrated with Sign-Speak `/v1/audio/speech`):** https://www.youtube.com/watch?v=pl_3smrUGQQ
- **Captioned demo video script:** `python demo/make_demo_video.py` (captures 1920×1080 live UI via Playwright, uses Sign-Speak `POST /v1/audio/speech` when credits are active or offline Windows `System.Speech`, outputs MP4 + `demo/HoldTheFloor_demo.srt`).
- **One-click container / cloud deploy:** Includes `Dockerfile` and `render.yaml` (`HOST=0.0.0.0`, health check `/api/health`).

## Sign-Speak API v1 Live Contract Verification

Full redacted proof: [`docs/live_api_verification.json`](docs/live_api_verification.json) · Generated SRT: [`demo/iris5_roundtrip.srt`](demo/iris5_roundtrip.srt)

| Endpoint | Live Result | Verified Evidence |
| --- | --- | --- |
| `GET /v1/models` | **200 OK** | `iris.5.glimpse/glance/view/gaze`, `slg.3.md/sm/xs`, `asr.1`, `tts.1` active (`slg.3.lg` preview) |
| `GET /v1/avatars` | **200 OK** | 5 signers (`default-female`, `default-male`, `v2-subject-1/2/3`) |
| `POST /v1/realtime/client_secrets` | **201 Created** | `slr-continuous` + `sign-activity-detection` + `asr.1` + transparent `slg` (`ice_servers: 2`) |
| `POST /v1/sign/generations` (`slg.3.md`) | **202 → completed (9.19s)** | Real ASL clip saved at `public/samples/recap_avatar.mp4` (`4.98s`, optimized `172 KB`) |
| `POST /v1/files` + `POST /v1/sign/translations` | **202 → completed** | `iris.5.glance` returned 2 timed segments + SRT (`conf: 0.959`) |
| `POST /v1/feedback` | **201 Created** | Submitted both `good` (seg 1) and `bad` + correction (seg 2: `"the volunteers"` → `"Room 312"`) |
| `POST /v1/audio/speech` | **200 OK** | Synchronous MP3 (`tts.1`), used for all 7 narration tracks in the demo video |
| `GET /v1/usage` | **200 OK** | `14.463s` / `36000s` rolling 30d quota billed before video narration |

> **Why Human-in-the-Loop Matters (Real Finding):** In our live round-trip, `slg.3.md` signed *"Hold on a second. Can we confirm Room 312 for Friday at 2 PM? Thank you."* When fed back into `iris.5.glance`, it returned *"Hold on a second. Can we confirm **the volunteers** for Friday at 2 PM?"* at **0.959 confidence**. That real noun slip is exactly why HoldTheFloor **never** speaks unchecked — the signer edits the draft back to `"Room 312"`, submits a correction to `POST /v1/feedback`, and confirms before sharing.

## Sign-Speak API v1 Surface Used

| Feature | Endpoint / Header | Where it fits |
| --- | --- | --- |
| Live ASL recognition | `POST /v1/realtime/client_secrets` + `POST /v1/realtime/calls` (`sign-speak-events`) | Real-time camera signing with selectable `iris.5.glance` / `view` / `gaze` + `iris.5.glimpse` interim |
| Continuous captions (Beta) | `Sign-Speak-Beta: slr-continuous` | Phrase-by-phrase `tentative` → `finalizing` → `final` live readout |
| Gaze-filtered trigger (Beta) | `Sign-Speak-Beta: sign-activity-detection` | Hands-free auto-trigger when looking at the camera to sign |
| Live speech input | WebRTC `asr.1` modality | Captures room speakers alongside ASL turns |
| Video clip upload fallback | `POST /v1/files` (`purpose` before `file`) + `POST /v1/sign/translations` | REST translation with SRT export & segment timestamps |
| Transparent signing avatar | `POST /v1/sign/generations` (`slg.3.md`, `background: "transparent"`) & WebRTC `slg` | RGB+Alpha `<canvas>` compositor for Plain-English catch-up recaps |
| Voice out | `POST /v1/audio/speech` | Synchronous MP3 speech only after signer confirmation |
| Quality loop & telemetry | `POST /v1/feedback` · `GET /v1/usage` | Per-segment ratings/corrections & live quota check |

Optional LLM layer (**Volcengine Ark Agent Plan** / any OpenAI-compatible `/chat/completions` endpoint) powers structured recovery summaries, Plain-English avatar rewrites, and hedged delivery cues — with a transparent deterministic rule-based fallback so judges can test reliably with zero extra keys.

---

## Quick Start (Zero Dependencies)

Requires **Python 3.10+**. No `pip install` or `npm install` needed.

```bash
cp .env.example .env
# Optional: add SIGN_SPEAK_API_KEY (s8k_sk_...) from https://client.sign-speak.com/portal/dashboard
# Optional: add ARK_API_KEY / ARK_BASE_URL / ARK_MODEL for LLM-powered recovery briefs

python server.py
# Open http://127.0.0.1:8787
```

### Zero-Camera Demo Mode (Works Immediately for Judges)
1. Click **Load meeting demo & catch up** (or press **Play 4-speaker demo**).
2. Notice the **For you** alert when Maya asks Alex a direct question after Room 204 → **Room 312** and Thursday → **Friday 2 PM** changes.
3. Click **What did I miss?** (or press `Space`) to view the structured briefing, parallel threads, exact facts, and Plain-English avatar script.
4. Press `1`, `2`, or `3` to load realistic signed drafts with high/low confidence tiers, edit your words, rate a segment, and click **Speak & show room card**.

---

## Run Tests

```bash
python -m unittest discover -s tests -v
```

---

## Security & Accessibility

- **Secrets stay server-side:** `SIGN_SPEAK_API_KEY` and `ARK_API_KEY` are loaded only from `.env`/env vars and never returned in API responses or frontend bundles.
- **No untrusted `innerHTML`:** All dynamic content is rendered via `textContent` / safe DOM nodes.
- **Modern accessibility:** Native `<dialog>` top-layer modals (`showModal()`, `closedby="any"` + fallback), `color-scheme: light dark` with `light-dark()` + high-contrast support, `Atkinson Hyperlegible`, centralized debounced `aria-live` regions, skip link, keyboard shortcuts (`Space`, `1-3`, `Esc`), `prefers-reduced-motion`, and optional visual + haptic alerts.
