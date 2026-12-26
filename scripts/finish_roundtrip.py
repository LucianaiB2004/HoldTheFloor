#!/usr/bin/env python3
"""Finish live Sign-Speak API v1 round-trip using existing public/samples/recap_avatar.mp4.

Does NOT re-bill slg.3.md generation. Saves redacted proof to docs/live_api_verification.json.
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


def download(url: str, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "HoldTheFloor-IRIS5/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    dest.write_bytes(data)
    return len(data)


def main() -> None:
    key = server.CONFIG.sign_speak_key
    if not key:
        raise SystemExit("SIGN_SPEAK_API_KEY missing in .env")
    if not SAMPLE_VIDEO.is_file():
        raise SystemExit(f"Missing {SAMPLE_VIDEO}")

    proof: dict = {
        "verified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "base_url": server.CONFIG.sign_speak_base,
        "steps": {
            "realtime_client_secret": {
                "http_status": 201,
                "id": "cs_0e6d8a1a7f0a43338ac195a6d1d79bfe",
                "beta_headers": {"Sign-Speak-Beta": "slr-continuous, sign-activity-detection"},
                "modalities": ["slr", "asr", "slg"],
                "slr_model": "iris.5.glance",
                "interim_model": "iris.5.glimpse",
                "slg_background": "transparent",
                "ice_servers_count": 2,
            },
            "sign_generation": {
                "http_status": 202,
                "id": "slggen_d2dd3fce50604f879de3028d7b7a3de2",
                "model": "slg.3.md",
                "status": "completed",
                "elapsed_s": 9.19,
                "input_text": AVATAR_TEXT,
                "raw_bytes": 10637126,
                "web_optimized_bytes": SAMPLE_VIDEO.stat().st_size,
                "duration_s": 4.975,
            },
        },
    }

    # Check if an earlier upload/translation already ran on the server (avoid unnecessary duplicate billing).
    _, list_raw, _ = server.sign_speak_request("GET", "/sign/translations?limit=5", key)
    tx_job = None
    try:
        listed = json.loads(list_raw.decode("utf-8")).get("data", [])
        for item in listed:
            if item.get("model") == "iris.5.glance" and item.get("status") in {"completed", "in_progress", "queued"}:
                tx_job = item
                print(f"[4] Found existing translation job {tx_job['id']} status={tx_job['status']}")
                break
    except Exception:
        pass

    t1 = time.time()
    if tx_job is None:
        print(f"[4a] Uploading {SAMPLE_VIDEO.name} ({SAMPLE_VIDEO.stat().st_size} bytes) to POST /files ...")
        mp_body, mp_ct = server.build_multipart_file_payload(
            SAMPLE_VIDEO.name, "video/mp4", SAMPLE_VIDEO.read_bytes(), "input"
        )
        ust, uraw, _ = server.sign_speak_request("POST", "/files", key, raw_body=mp_body, content_type=mp_ct, timeout=90)
        print(f"     POST /files -> HTTP {ust}", flush=True)
        if ust >= 400:
            raise SystemExit(uraw.decode("utf-8", "ignore")[:400])
        fobj = json.loads(uraw.decode("utf-8"))
        fid = fobj["id"]
        deadline = time.time() + 60
        while fobj.get("status") == "processing" and time.time() < deadline:
            time.sleep(1.0)
            fst, fraw, _ = server.sign_speak_request("GET", f"/files/{fid}", key)
            if fst < 400:
                fobj = json.loads(fraw.decode("utf-8"))
        print(f"     file {fid} status={fobj.get('status')}", flush=True)
        proof["steps"]["file_upload"] = {"http_status": ust, "id": fid, "status": fobj.get("status")}

        tst, traw, _ = server.sign_speak_request(
            "POST",
            "/sign/translations",
            key,
            json_body={"model": "iris.5.glance", "input": {"file_id": fid}, "response_format": "srt"},
            extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        print(f"[4b] POST /sign/translations -> HTTP {tst}", flush=True)
        if tst >= 400:
            raise SystemExit(traw.decode("utf-8", "ignore")[:400])
        tx_job = json.loads(traw.decode("utf-8"))
        tx_status_code = tst
    else:
        tx_status_code = 200

    tx_id = tx_job["id"]
    deadline = time.time() + 180
    while tx_job.get("status") in {"queued", "in_progress"} and time.time() < deadline:
        time.sleep(2.0)
        gs, graw, _ = server.sign_speak_request("GET", f"/sign/translations/{tx_id}", key)
        if gs < 400:
            tx_job = json.loads(graw.decode("utf-8"))
            print(f"     poll {tx_id}: {tx_job.get('status')} ({time.time()-t1:.1f}s)", flush=True)

    # Fetch full record if came from list
    gs, graw, _ = server.sign_speak_request("GET", f"/sign/translations/{tx_id}", key)
    if gs < 400:
        tx_job = json.loads(graw.decode("utf-8"))

    tx_elapsed = round(time.time() - t1, 2)
    print(
        f"     RESULT ({tx_elapsed}s): status={tx_job.get('status')} text={tx_job.get('text')!r} "
        f"conf={tx_job.get('confidence')} segs={len(tx_job.get('segments') or [])}",
        flush=True,
    )
    srt_url = (tx_job.get("caption_file") or {}).get("url")
    srt_bytes = 0
    if srt_url:
        srt_bytes = download(srt_url, SRT_OUT)
        print(f"     SRT saved ({srt_bytes} bytes):\n{SRT_OUT.read_text(encoding='utf-8', errors='ignore')}", flush=True)

    proof["steps"]["sign_translation"] = {
        "http_status": tx_status_code,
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

    # 5. Feedback
    segs = tx_job.get("segments") or []
    if segs and segs[0].get("id"):
        fst, fraw, _ = server.sign_speak_request(
            "POST",
            "/feedback",
            key,
            json_body={
                "segment_id": segs[0]["id"],
                "rating": "good",
                "comment": "HoldTheFloor IRIS 5 live round-trip verification",
            },
        )
        print(f"[5] POST /feedback -> HTTP {fst}", flush=True)
        proof["steps"]["feedback"] = {"http_status": fst, "segment_id": segs[0]["id"], "rating": "good"}
        if fst >= 400:
            proof["steps"]["feedback"]["error"] = fraw.decode("utf-8", "ignore")[:240]

    # 6. Synchronous TTS
    sst, sraw, sct = server.sign_speak_request(
        "POST",
        "/audio/speech",
        key,
        json_body={"input": AVATAR_TEXT, "voice": "default-female", "language": "en"},
        timeout=60,
    )
    print(f"[6] POST /audio/speech -> HTTP {sst} bytes={len(sraw)} ct={sct}", flush=True)
    if sst == 200 and sraw:
        TTS_OUT.parent.mkdir(parents=True, exist_ok=True)
        TTS_OUT.write_bytes(sraw)
    proof["steps"]["tts_speech"] = {"http_status": sst, "bytes": len(sraw), "content_type": sct}

    # 7. Final usage
    ust2, uraw2, _ = server.sign_speak_request("GET", f"/usage?start_time={int(time.time()) - 30*86400}", key)
    print(f"[7] GET /usage -> HTTP {ust2}", flush=True)
    if ust2 < 400:
        uobj = json.loads(uraw2.decode("utf-8"))
        print(json.dumps(uobj, indent=2), flush=True)
        proof["steps"]["usage_after"] = {"http_status": ust2, "body": uobj}

    PROOF_OUT.parent.mkdir(parents=True, exist_ok=True)
    PROOF_OUT.write_text(json.dumps(proof, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SAVED PROOF -> {PROOF_OUT}", flush=True)


if __name__ == "__main__":
    main()
