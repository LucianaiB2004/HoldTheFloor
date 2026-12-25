# HoldTheFloor — IRIS 5 Hackathon Submission Pack (Draft)

> **Final submission checklist:** An entry at `https://www.sign-speak.com/hackathon#submit` is **FINAL** once submitted.
> 1. **Activate `$100` credit first:** Complete the `"Join the Hackathon"` registration dialog on `https://www.sign-speak.com/hackathon` using the **same email** as `client.sign-speak.com` (`lucianaib0318@gmail.com`), then sign out/back in (or email `management@sign-speak.com` if retroactive credit doesn't apply automatically).
> 2. **Upload demo video:** Upload `demo/HoldTheFloor_demo.mp4` (`2m 42s`, `5.75 MB`, 1080p, burned-in open captions + `demo/HoldTheFloor_demo.srt`) to YouTube (Public or Unlisted) or Vimeo and paste the link into the form. *(Optional upgrade: once credits are active, re-run `python demo/make_demo_video.py` to replace the narration with Sign-Speak `/v1/audio/speech` and include a live `iris.5.glance` + `slg.3.md` clip!)*
> 3. **Public repo link (ready):** `https://github.com/LucianaiB2004/HoldTheFloor`
> 4. **Optional live URL:** Deploy via `render.yaml` / `Dockerfile` (Render Free Web Service) and add `SIGN_SPEAK_API_KEY` + `ARK_API_KEY` in the platform's secret env settings, available through **January 5, 2027**.

---

## Short description (1–2 sentences)
HoldTheFloor is a real-time ASL turn-taking and conversation-recovery companion powered by Sign-Speak IRIS 5. It turns fast group conversations into a calm “What did I miss?” briefing with a signing avatar recap, and lets Deaf participants sign hands-free, confirm their own transcript first, and speak to the room only when ready.

## What problem does it solve, and who is it for? (≤ 1000 chars)
Deaf and hard-of-hearing people in meetings, classes, and group dinners face two gaps that plain live captions do not fix: recovery cost and turn-taking. In RNID’s 2024 survey, 54% of respondents reported regular exclusion, often told “it doesn’t matter” when asking what they missed after glancing away or feeling listening fatigue (3.5× effort). HoldTheFloor serves Deaf and hard-of-hearing participants in everyday, low-stakes group conversations. Instead of dumping a linear transcript wall, it flags direct mentions (“For you”), separates parallel topic threads, preserves exact changed times and room numbers, and summarizes gaps in Plain English with an optional Sign-Speak signing avatar. Crucially, the signer stays in control: IRIS 5 produces an editable draft with confidence hedging, and nothing is shown or spoken until approved. It is explicitly scoped as an everyday aid, not a substitute for certified interpreters in medical or legal settings.

## Which parts are new? (≤ 1000 chars)
The entire HoldTheFloor application was built from scratch for The IRIS 5 Hackathon in December 2026: the zero-dependency Python v1 proxy server (strict multipart `purpose`-before-`file` ordering, WebRTC client-secret minting, conditional Beta headers, and feedback/usage endpoints), the WebRTC client with RGB+Alpha transparent avatar canvas compositing, the Calm Instrument accessible UI (native `<dialog>`, Atkinson Hyperlegible, light/dark high-contrast theming, centralized aria-live regions, keyboard shortcuts, and haptic alerts), the conversation-recovery JSON pipeline with honest confidence hedging and rule-based fallback, and the interactive 4-speaker seminar replay demo for zero-camera evaluation.

## How is Sign-Speak’s technology integrated? (≤ 1000 chars)
HoldTheFloor integrates Sign-Speak API v1 server-side (keys never reach the browser):
- `POST /v1/realtime/client_secrets` + `POST /v1/realtime/calls` (`sign-speak-events` data channel): live camera ASL recognition using selectable `iris.5.glance` (default), `iris.5.view`, or `iris.5.gaze`, with `iris.5.glimpse` as the faster interim model.
- `Sign-Speak-Beta: slr-continuous` and `sign-activity-detection`: streams tentative/finalizing/final phrases with gaze-filtered auto-trigger.
- WebRTC `asr.1` + `slg` (`background: "transparent"`): captures room speech and composites the signing avatar onto our canvas via double-height RGB+Alpha decoding.
- `POST /v1/files` + `POST /v1/sign/translations` (`response_format: "srt"`): clip-upload fallback with downloadable SRT.
- `POST /v1/sign/generations` (`slg.3.md`): batch avatar recaps.
- `POST /v1/audio/speech`: confirmed-draft TTS output.
- `POST /v1/feedback` and `GET /v1/usage`: inline segment correction loop and quota telemetry.

---

## Demo Video Script (Target: 2m 30s — Max 3m 00s)

- **0:00 – 0:25 | The Hook (Real Need):** Explain the RNID 54% *“it doesn’t matter”* finding and why scrolling captions break down when someone glances away for 60 seconds in a group meeting.
- **0:25 – 0:55 | Live Demo Replay & “For You” Alert:** Play the 4-speaker sync; show two parallel threads (`Release Timeline` vs `Room & Budget`), Room 204 → Room 312, Thursday → Friday 2 PM, and the amber **For you** alert when Maya addresses Alex.
- **0:55 – 1:30 | One-Tap “What Did I Miss?” + Avatar Recap:** Press `Space` → show structured recovery card (1-line headline, addressed question, parallel threads, exact changed facts, Plain-English script, and real `slg.3.md` transparent avatar recap).
- **1:30 – 2:15 | Live IRIS 5 Hold the Floor + Autonomy Gate:** Switch to **Live WebRTC** (show real IRIS 5 signing with `slr-continuous` tentative/finalizing/final phrases and `sign-activity-detection` gaze badge), show confidence meter, edit a word, submit segment 👍/👎 feedback (`POST /v1/feedback`), then click **Speak & show room card** (high-contrast card + `/v1/audio/speech`).
- **2:15 – 2:30 | Scope & Close:** Briefly show `GET /v1/usage` proof + zero-camera judge demo instructions + ethical boundary note.
