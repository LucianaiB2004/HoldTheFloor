# HoldTheFloor — IRIS 5 Hackathon Submission Pack (Ready to Submit)

> **Final submission checklist:** An entry at `https://www.sign-speak.com/hackathon#submit` is **FINAL** once submitted.
> 1. **Live API verified:** All Sign-Speak v1 endpoints passed end-to-end on our hackathon account — proof saved at `docs/live_api_verification.json` and `demo/iris5_roundtrip.srt`.
> 2. **Demo video (live):** https://www.youtube.com/watch?v=pl_3smrUGQQ (`1m 46s`, 1080p, **Sign-Speak `/v1/audio/speech` narration**, **real `slg.3.md` signing avatar clip**, burned-in open captions + `demo/HoldTheFloor_demo.srt`).
> 3. **Public repo link (ready):** `https://github.com/LucianaiB2004/HoldTheFloor`
> 4. **Working prototype (zero-install):** `python server.py` (Python 3.10+ stdlib only, no `pip`/`npm` install) at `http://127.0.0.1:8787` — works immediately in Demo Mode and with any Sign-Speak API key via `.env` or Settings. Optional 1-click cloud deploy via `render.yaml` / `Dockerfile`.

---

## Project name
HoldTheFloor

## Short description (1–2 sentences)
HoldTheFloor is a real-time ASL turn-taking and conversation-recovery companion powered by Sign-Speak IRIS 5. It turns fast group conversations into a calm “What did I miss?” briefing with a signing avatar recap, and lets Deaf participants sign hands-free, confirm their own transcript first, and speak to the room only when ready.

## What problem does it solve, and who is it for? (≤ 1000 chars)
Deaf and hard-of-hearing people in meetings, classes, and group dinners face two gaps plain captions miss: recovery cost and turn-taking. In RNID's 2024 survey, 54% reported regular exclusion, often told "it doesn't matter" when asking what they missed after glancing away or feeling listening fatigue (3.5x effort). HoldTheFloor serves Deaf and hard-of-hearing participants in everyday, low-stakes group conversations. Instead of dumping a transcript wall, it flags direct mentions ("For you"), separates parallel threads, preserves exact changed times and rooms, and recaps gaps in Plain English with a Sign-Speak signing avatar. Crucially, the signer stays in control: IRIS 5 produces an editable draft with confidence hedging, and nothing is shown or spoken until approved. Scoped strictly as an everyday aid, not a substitute for certified interpreters in medical or legal settings.

## Which parts are new? (≤ 1000 chars)
Built entirely from scratch for The IRIS 5 Hackathon in December 2026: the zero-dependency Python v1 proxy server (purpose-before-file multipart uploads, WebRTC client-secret minting, conditional Beta headers, SRT/avatar/TTS/feedback/usage endpoints), the WebRTC client with packed RGB+Alpha transparent avatar canvas compositing, the Calm Instrument accessible UI (native `<dialog>`, Atkinson Hyperlegible, light/dark high-contrast theming, centralized aria-live regions, keyboard shortcuts, and haptic alerts), the conversation-recovery JSON pipeline with uncertainty hedging and deterministic fallback, the 4-speaker seminar replay demo, and the reproducible captioned demo pipeline (`demo/make_demo_video.py`).

## Working prototype
Zero-dependency local run (no pip/npm installs, Python 3.10+):
git clone https://github.com/LucianaiB2004/HoldTheFloor && cd HoldTheFloor && python server.py
Open http://127.0.0.1:8787 (Demo Replay Mode includes a real pre-rendered Sign-Speak slg.3.md avatar clip; add SIGN_SPEAK_API_KEY in .env or enter a session key in Settings for live WebRTC, upload translation, avatar generation, TTS, and feedback). One-click deploy files (Dockerfile, render.yaml) are also included.

## Demo video
https://www.youtube.com/watch?v=pl_3smrUGQQ

## How is Sign-Speak’s technology integrated? (≤ 1000 chars)
Server-side Sign-Speak API v1 integration (secret keys never reach the browser):
- POST /v1/realtime/client_secrets + POST /v1/realtime/calls (sign-speak-events): live ASL via selectable iris.5.glance, iris.5.view, or iris.5.gaze with iris.5.glimpse interim.
- Sign-Speak-Beta: slr-continuous and sign-activity-detection for tentative/finalizing/final phrases and gaze-filtered auto-trigger.
- WebRTC asr.1 + slg (background: "transparent") with double-height RGB+Alpha canvas compositing.
- POST /v1/files (purpose before file) + POST /v1/sign/translations (response_format: "srt") clip fallback.
- POST /v1/sign/generations (slg.3.md) batch avatar recaps (4.98s clip rendered in 9.19s).
- POST /v1/audio/speech (tts.1) confirmed-draft voice output & demo narration.
- POST /v1/feedback (good + bad/correction) and GET /v1/usage.

## Technical verification (≤ 1000 chars)
Public repo: https://github.com/LucianaiB2004/HoldTheFloor (11/11 unit tests passing via `python -m unittest discover -s tests -v`). Redacted live API proof in `docs/live_api_verification.json` & `demo/iris5_roundtrip.srt`:
- GET /v1/models, /v1/avatars, /v1/usage -> 200 (14.463s billed before narration)
- POST /v1/realtime/client_secrets -> 201 (cs_0e6d8a1a7f0a43338ac195a6d1d79bfe)
- POST /v1/sign/generations -> 202 completed (slggen_d2dd3fce50604f879de3028d7b7a3de2, 9.19s)
- POST /v1/sign/translations -> 202 completed (slrtx_12f704d9f8424d959fefe407954f4b7e, conf 0.959, 2 SRT segments)
- POST /v1/feedback -> 201 (good on seg 1; bad + "Room 312" correction on seg 2)
- POST /v1/audio/speech -> 200 (all 7 demo video narration tracks)

## Code repository link
https://github.com/LucianaiB2004/HoldTheFloor

## Product feedback (optional)
- **What worked well:** Clean REST v1 contract, Mintlify `llms.txt` markdown docs, fast `slg.3.md` generation (9.19s for 4.98s clip), crisp synchronous `/v1/audio/speech`, and seamless `slr-continuous` + `sign-activity-detection` + transparent `slg` WebRTC design.
- **What should we improve:** 1) Clarify during portal signup that the $100 hackathon credit requires completing the `/hackathon` "Join the Hackathon" modal before first login (retroactive logins show `$0.00` without an obvious claim banner). 2) Output `slg.3.md` MP4 with tighter default compression (`10.6 MB` for 4.98s compressed cleanly to `172 KB` at the same 720x512 resolution with `crf 25`). 3) Return a structured hint on room/number uncertainty — in our round-trip, `Room 312` became `the volunteers` at 0.959 confidence.
