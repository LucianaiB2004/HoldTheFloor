#!/usr/bin/env python3
"""Live end-to-end verification against Sign-Speak /v1 API (redacts all secrets/URLs with signatures).

Executes a low-cost, real-world round-trip:
1. GET /v1/usage (baseline)
2. POST /v1/realtime/client_secrets (iris.5.glance + iris.5.glimpse interim + slr-continuous + sign-activity-detection + asr.1 + transparent slg)
3. POST /v1/sign/generations (slg.3.md -> real ASL signing avatar video -> public/samples/recap_avatar.mp4)
4. POST /v1/files (purpose before file) -> POST /v1/sign/translations (iris.5.glance, response_format=srt)
5. POST /v1/feedback on the first real recognized segment
6. POST /v1/audio/speech (synchronous MP3)
7. GET /v1/usage (post-run quota proof)
Saves redacted proof to docs/live_api_verification.json.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server

AVATAR_TEXT = "Hold on a second. Can we confirm Room 312 for Friday at 2 PM? Thank you."
SAMPLE_VIDEO = ROOT / "public" / "samples" / "recap_avatar.mp4"
SRT_OUT = ROOT / "demo" / "iris5_roundtrip.srt"
TTS_OUT = ROOT / "demo" / "_build" / "tts_check.mp3"
PROOF_OUT = ROOT / "docs" / "live_api_verification.json"


def _download(url: str, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "HoldTheFloor-IRIS5/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    dest.write_bytes(data)
    return len(data)


def main() -> None:
    key = server.CONFIG.sign_speak_key
    if not key:
        raise SystemExit("SIGN_SPEAK_API_KEY is not set in .env")

    proof: dict = {
        "verified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "base_url": server.CONFIG.sign_speak_base,
        "steps": {},
    }

    # 1. Baseline usage
    st, raw, _ = server.sign_speak_request("GET", f"/usage?start_time={int(time.time()) - 30*86400}", key)
    print(f"[1] GET /usage -> HTTP {st}")
    proof["steps"]["usage_before"] = {"http_status": st, "body": json.loads(raw.decode("utf-8")) if st < 400 else raw.decode("utf-8", "ignore")[:240]}

    # 2. Mint WebRTC client secret (with both Beta headers + transparent SLG)
    rt_payload, rt_headers = server.build_realtime_session_payload({
        "model": "iris.5.glance",
        "interim_model": "iris.5.glimpse",
        "continuous": True,
        "sign_activity_detection": True,
        "autotrigger": True,
        "enable_asr": True,
        "enable_slg": True,
        "avatar": "default-female",
        "transparent_avatar": True,
    })
    st, raw, _ = server.sign_speak_request("POST", "/realtime/client_secrets", key, json_body=rt_payload, extra_headers=rt_headers)
    print(f"[2] POST /realtime/client_secrets -> HTTP {st}")
    if st < 400:
        rt_obj = json.loads(raw.decode("utf-8"))
        proof["steps"]["realtime_client_secret"] = {
            "http_status": st,
            "id": rt_obj.get("id"),
            "beta_headers": rt_headers,
            "modalities": rt_obj.get("session", {}).get("modalities"),
            "slr_model": rt_obj.get("session", {}).get("slr", {}).get("model"),
            "interim_model": rt_obj.get("session", {}).get("slr", {}).get("interim", {}).get("model"),
            "slg_background": rt_obj.get("session", {}).get("slg", {}).get("background"),
            "ice_servers_count": len(rt_obj.get("ice_servers") or []),
            "secret_prefix_redacted": (rt_obj.get("client_secret", {}).get("value") or "")[:7] + "...",
        }
        print("    OK id=", rt_obj.get("id"), "ice_servers=", len(rt_obj.get("ice_servers") or []))
    else:
        proof["steps"]["realtime_client_secret"] = {"http_status": st, "error": raw.decode("utf-8", "ignore")[:400]}
        print("    ERR:", raw.decode("utf-8", "ignore")[:400])

    # 3. Generate REAL signing avatar video (slg.3.md, solid #0e1b1e background for crisp video/SLR readability)
    print(f"[3] POST /sign/generations (slg.3.md, text={AVATAR_TEXT!r})")
    t0 = time.time()
    gen_payload = {
        "model": "slg.3.md",
        "input": {"text": AVATAR_TEXT},
        "avatar": "default-female",
        "background": "original",
    }
    st, raw, _ = server.sign_speak_request(
        "POST", "/sign/generations", key, json_body=gen_payload, extra_headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    print(f"    submit -> HTTP {st}")
    if st >= 400:
        raise SystemExit(f"Generation failed HTTP {st}: {raw.decode('utf-8', 'ignore')[:400]}")
    gen_job = json.loads(raw.decode("utf-8"))
    gen_id = gen_job["id"]
    deadline = time.time() + 180
    while gen_job.get("status") in {"queued", "in_progress"} and time.time() < deadline:
        time.sleep(2.0)
        gs, graw, _ = server.sign_speak_request("GET", f"/sign/generations/{gen_id}", key)
        if gs < 400:
            gen_job = json.loads(graw.decode("utf-8"))
            print(f"    poll {gen_id}: {gen_job.get('status')} ({time.time()-t0:.1f}s)")
        else:
            print(f"    poll HTTP {gs}")
            break
    gen_elapsed = round(time.time() - t0, 2)
    out_url = (gen_job.get("output") or {}).get("url")
    if gen_job.get("status") != "completed" or not out_url:
        raise SystemExit(f"Generation did not complete: {json.dumps(gen_job)[:500]}")
    size_bytes = _download(out_url, SAMPLE_VIDEO)
    print(f"    DOWNLOADED {SAMPLE_VIDEO} ({size_bytes} bytes in {gen_elapsed}s)")
    proof["steps"]["sign_generation"] = {
        "http_status": st,
        "id": gen_id,
        "model": gen_job.get("model"),
        "status": gen_job.get("status"),
        "elapsed_s": gen_elapsed,
        "input_text": AVATAR_TEXT,
        "output_bytes": size_bytes,
        "usage": gen_job.get("usage"),
    }

    # 4. Upload real ASL video back to POST /v1/files (purpose BEFORE file!) -> POST /v1/sign/translations (iris.5.glance, SRT)
    print("[4] POST /files (purpose before file) -> POST /sign/translations (iris.5.glance, srt)")
    t1 = time.time()
    mp_body, mp_ct = server.build_multipart_file_payload(SAMPLE_VIDEO.name, "video/mp4", SAMPLE_VIDEO.read_bytes(), "input")
    ust, uraw, _ = server.sign_speak_request("POST", "/files", key, raw_body=mp_body, content_type=mp_ct, timeout=90)
    print(f"    upload -> HTTP {ust}")
    if ust >= 400:
        raise SystemExit(f"Upload failed HTTP {ust}: {uraw.decode('utf-8', 'ignore')[:400]}")
    fobj = json.loads(uraw.decode("utf-8"))
    fid = fobj["id"]
    while fobj.get("status") == "processing":
        time.sleep(1.0)
        fst, fraw, _ = server.sign_speak_request("GET", f"/files/{fid}", key)
        if fst < 400:
            fobj = json.loads(fraw.decode("utf-8"))
            print(f"    file {fid}: {fobj.get('status')}")
        else:
            break

    tst, traw, _ = server.sign_speak_request(
        "POST",
        "/sign/translations",
        key,
        json_body={"model": "iris.5.glance", "input": {"file_id": fid}, "response_format": "srt"},
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    print(f"    translate submit -> HTTP {tst}")
    if tst >= 400:
        raise SystemExit(f"Translation submit failed HTTP {tst}: {traw.decode('utf-8', 'ignore')[:400]}")
    tx_job = json.loads(traw.decode("utf-8"))
    tx_id = tx_job["id"]
    deadline = time.time() + 180
    while tx_job.get("status") in {"queued", "in_progress"} and time.time() < deadline:
        time.sleep(2.0)
        gs, graw, _ = server.sign_speak_request("GET", f"/sign/translations/{tx_id}", key)
        if gs < 400:
            tx_job = json.loads(graw.decode("utf-8"))
            print(f"    poll {tx_id}: {tx_job.get('status')} ({time.time()-t1:.1f}s)")
        else:
            break
    tx_elapsed = round(time.time() - t1, 2)
    print(f"    RESULT ({tx_elapsed}s): text={tx_job.get('text')!r} confidence={tx_job.get('confidence')} segs={len(tx_job.get('segments') or [])}")
    srt_url = (tx_job.get("caption_file") or {}).get("url")
    srt_bytes = 0
    if srt_url:
        srt_bytes = _download(srt_url, SRT_OUT)
        print(f"    SRT saved: {SRT_OUT} ({srt_bytes} bytes)")

    proof["steps"]["file_upload"] = {"http_status": ust, "id": fid, "status": fobj.get("status")}
    proof["steps"]["sign_translation"] = {
        "http_status": tst,
        "id": tx_id,
        "model": tx_job.get("model"),
        "status": tx_job.get("status"),
        "elapsed_s": tx_elapsed,
        "text": tx_job.get("text"),
        "confidence": tx_job.get("confidence"),
        "segments": tx_job.get("segments"),
        "srt_downloaded_bytes": srt_bytes,
        "usage": tx_job.get("usage"),
    }

    # 5. Feedback on first segment
    segs = tx_job.get("segments") or []
    if segs and segs[0].get("id"):
        fb_payload = {
            "segment_id": segs[0]["id"],
            "rating": "good",
            "comment": "HoldTheFloor IRIS 5 live round-trip verification",
        }
        fst, fraw, _ = server.sign_speak_request("POST", "/feedback", key, json_body=fb_payload)
        print(f"[5] POST /feedback -> HTTP {fst}")
        proof["steps"]["feedback"] = {
            "http_status": fst,
            "segment_id": segs[0]["id"],
            "rating": "good",
        }

    # 6. Synchronous TTS
    sst, sraw, sct = server.sign_speak_request(
        "POST", "/audio/speech", key, json_body={"input": AVATAR_TEXT, "voice": "default-female", "language": "en"}, timeout=60
    )
    print(f"[6] POST /audio/speech -> HTTP {sst} bytes={len(sraw)} ct={sct}")
    if sst == 200 and sraw:
        TTS_OUT.parent.mkdir(parents=True, exist_ok=True)
        TTS_OUT.write_bytes(sraw)
    proof["steps"]["tts_speech"] = {"http_status": sst, "bytes": len(sraw), "content_type": sct}

    # 7. Final usage
    ust2, uraw2, _ = server.sign_speak_request("GET", f"/usage?start_time={int(time.time()) - 30*86400}", key)
    print(f"[7] GET /usage (after) -> HTTP {ust2}")
    proof["steps"]["usage_after"] = {"http_status": ust2, "body": json.loads(uraw2.decode("utf-8")) if ust2 < 400 else uraw2.decode("utf-8", "ignore")[:240]}

    PROOF_OUT.parent.mkdir(parents=True, exist_ok=True)
    PROOF_OUT.write_text(json.dumps(proof, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nALL LIVE VERIFICATION DONE -> {PROOF_OUT}")


if __name__ == "__main__":
    main()
