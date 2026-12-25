#!/usr/bin/env python3
"""HoldTheFloor — Zero-dependency backend proxy & static server for The IRIS 5 Hackathon.

Responsibilities:
1. Keep SIGN_SPEAK_API_KEY and ARK_API_KEY strictly server-side (loaded from .env / env vars).
2. Proxy Sign-Speak /v1 REST endpoints with correct multipart ordering (`purpose` before `file`),
   Idempotency-Key support, beta feature headers (`slr-continuous`, `sign-activity-detection`),
   and safe error forwarding.
3. Run Volcengine Ark Agent Plan (or any OpenAI-compatible LLM) for conversation recovery,
   Plain-English avatar simplification, and hedged delivery cues — with transparent deterministic
   fallback so judges can test reliably even without extra keys.
4. Serve the accessible frontend from ./public with path-traversal protection and clean security headers.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from recovery_engine import generate_recovery, generate_simplified, generate_tone_note
from sample_data import SAMPLE_SCENARIO, SIGN_SPEAK_AVATARS, SIGN_SPEAK_MODELS

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
MAX_JSON_BYTES = 2 * 1024 * 1024       # 2 MB
MAX_UPLOAD_BYTES = 60 * 1024 * 1024    # 60 MB
ALLOWED_MODELS = {m["id"] for m in SIGN_SPEAK_MODELS}
ALLOWED_AVATARS = {a["id"] for a in SIGN_SPEAK_AVATARS}
SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,128}$")


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (does not overwrite existing environment variables)."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


load_dotenv(ROOT_DIR / ".env")


class Config:
    @property
    def sign_speak_key(self) -> str:
        return os.environ.get("SIGN_SPEAK_API_KEY", "").strip()

    @property
    def sign_speak_base(self) -> str:
        return os.environ.get("SIGN_SPEAK_BASE_URL", "https://api.sign-speak.com/v1").strip().rstrip("/")

    @property
    def default_model(self) -> str:
        m = os.environ.get("SIGN_SPEAK_DEFAULT_MODEL", "iris.5.glance").strip()
        return m if m in ALLOWED_MODELS else "iris.5.glance"

    @property
    def default_avatar(self) -> str:
        a = os.environ.get("SIGN_SPEAK_DEFAULT_AVATAR", "default-female").strip()
        return a if a in ALLOWED_AVATARS else "default-female"

    @property
    def ark_key(self) -> str:
        return os.environ.get("ARK_API_KEY", "").strip()

    @property
    def ark_base(self) -> str:
        return os.environ.get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/plan/v3").strip().rstrip("/")

    @property
    def ark_model(self) -> str:
        return os.environ.get("ARK_MODEL", "doubao-seed-2.1-pro").strip()


CONFIG = Config()


def build_multipart_file_payload(filename: str, content_type: str, file_bytes: bytes, purpose: str = "input") -> tuple[bytes, str]:
    """Build multipart/form-data strictly placing `purpose` BEFORE `file` per Sign-Speak /v1 spec."""
    boundary = f"----HoldTheFloor{uuid.uuid4().hex}"
    safe_name = re.sub(r'[^a-zA-Z0-9._-]', '_', Path(filename or "clip.mp4").name)[:80] or "clip.mp4"
    safe_ct = (content_type or "video/mp4").split(";", 1)[0].strip() or "video/mp4"

    parts = [
        f"--{boundary}\r\n".encode("utf-8"),
        b'Content-Disposition: form-data; name="purpose"\r\n\r\n',
        purpose.encode("utf-8"),
        b"\r\n",
        f"--{boundary}\r\n".encode("utf-8"),
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'.encode("utf-8"),
        f"Content-Type: {safe_ct}\r\n\r\n".encode("utf-8"),
        file_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def sign_speak_request(
    method: str,
    path: str,
    api_key: str,
    *,
    json_body: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, bytes, str]:
    url = CONFIG.sign_speak_base + path
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "HoldTheFloor-IRIS5/1.0",
    }
    data = raw_body
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif content_type:
        headers["Content-Type"] = content_type
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers.get("Content-Type", "application/json")


def _extract_sign_speak_error(raw: bytes, status: int) -> str:
    text = raw.decode("utf-8", "ignore").strip()
    try:
        parsed = json.loads(text)
        err = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(err, dict) and err.get("message"):
            code = err.get("code") or f"http_{status}"
            return f"{code}: {err['message']}"
        if isinstance(parsed, dict) and parsed.get("message"):
            return str(parsed["message"])
    except json.JSONDecodeError:
        pass
    return text[:260] or f"Upstream HTTP {status}"


def parse_uploaded_file_from_multipart(content_type: str, body: bytes) -> tuple[str, str, bytes]:
    """Minimal safe parser for single file upload sent by the browser FormData."""
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type, re.IGNORECASE)
    if not m:
        raise ValueError("Missing multipart boundary.")
    boundary = (m.group(1) or m.group(2)).encode("latin-1")
    delimiter = b"--" + boundary
    chunks = body.split(delimiter)
    for chunk in chunks[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        sep = chunk.find(b"\r\n\r\n")
        if sep == -1:
            continue
        header_blob = chunk[:sep].decode("utf-8", "ignore")
        payload = chunk[sep + 4 :]
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        if 'name="file"' not in header_blob and "filename=" not in header_blob:
            continue
        fn_match = re.search(r'filename="([^"]*)"', header_blob)
        ct_match = re.search(r"Content-Type:\s*([^\r\n]+)", header_blob, re.IGNORECASE)
        filename = fn_match.group(1) if fn_match else "recording.webm"
        mime = ct_match.group(1).strip() if ct_match else "video/webm"
        if not payload:
            raise ValueError("Uploaded file is empty.")
        return filename, mime, payload
    raise ValueError("No `file` field found in multipart upload.")


def build_realtime_session_payload(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Build Sign-Speak POST /realtime/client_secrets payload + conditional Beta headers."""
    model = str(body.get("model") or CONFIG.default_model).strip()
    if model not in ALLOWED_MODELS:
        model = CONFIG.default_model

    interim_model = str(body.get("interim_model") or "").strip()
    if interim_model and interim_model not in ALLOWED_MODELS:
        interim_model = ""

    continuous = bool(body.get("continuous", True))
    sad_enabled = bool(body.get("sign_activity_detection", True))
    sad_autotrigger = bool(body.get("autotrigger", True))
    enable_asr = bool(body.get("enable_asr", True))
    enable_slg = bool(body.get("enable_slg", True))
    avatar = str(body.get("avatar") or CONFIG.default_avatar).strip()
    if avatar not in ALLOWED_AVATARS:
        avatar = CONFIG.default_avatar
    transparent_avatar = bool(body.get("transparent_avatar", True))
    eagerness = str(body.get("eagerness") or "balanced").strip().lower()
    if eagerness not in {"eager", "balanced", "patient"}:
        eagerness = "balanced"

    # Docs constraint: continuous & Sign Activity Detection require iris.5.glance or higher.
    beta_features: list[str] = []
    slr_cfg: dict[str, Any] = {"model": model, "fps": 15}
    if interim_model and interim_model != model:
        slr_cfg["interim"] = {"model": interim_model, "rate_hz": 2}

    if model == "iris.5.glimpse":
        continuous = False
        sad_enabled = False

    if continuous:
        slr_cfg["continuous"] = True
        slr_cfg["eagerness"] = eagerness
        beta_features.append("slr-continuous")
    if sad_enabled:
        slr_cfg["sign_activity_detection"] = {"enabled": True, "autotrigger": sad_autotrigger}
        beta_features.append("sign-activity-detection")

    modalities = ["slr"]
    session: dict[str, Any] = {"modalities": modalities, "slr": slr_cfg}

    if enable_asr:
        modalities.append("asr")
        session["asr"] = {"model": "asr.1"}
    if enable_slg:
        modalities.append("slg")
        session["slg"] = {
            "avatar": avatar,
            "background": "transparent" if transparent_avatar else "original",
            "discourse_management": True,
            "fps": 20,
        }

    extra_headers: dict[str, str] = {}
    if beta_features:
        extra_headers["Sign-Speak-Beta"] = ", ".join(beta_features)

    return {"session": session, "expires_after_seconds": 120}, extra_headers


class HoldTheFloorHandler(BaseHTTPRequestHandler):
    server_version = "HoldTheFloor/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Never log Authorization headers or API keys; keep access logs concise.
        print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} {fmt % args}")

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store" if self.path.startswith("/api/") else "public, max-age=60")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > MAX_JSON_BYTES:
            raise ValueError("JSON body exceeds 2 MB limit.")
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Expected JSON object body.")
        return parsed

    def _resolve_sign_speak_key(self) -> str:
        # Optional memory-only key sent per request from a judge testing a hosted build.
        override = (self.headers.get("X-Session-Sign-Speak-Key") or "").strip()
        if override:
            return override
        return CONFIG.sign_speak_key

    def _require_sign_speak_key(self) -> str | None:
        key = self._resolve_sign_speak_key()
        if not key:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "error": "sign_speak_not_configured",
                    "message": "Sign-Speak API key not configured. Add SIGN_SPEAK_API_KEY to .env or enter a session key in Settings. Demo Replay Mode works without a key.",
                },
            )
            return None
        return key

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            return self._send_json(200, {"ok": True, "service": "HoldTheFloor"})

        if path == "/api/config":
            return self._send_json(
                200,
                {
                    "signSpeakConfigured": bool(CONFIG.sign_speak_key),
                    "signSpeakBaseUrl": CONFIG.sign_speak_base,
                    "defaultModel": CONFIG.default_model,
                    "defaultAvatar": CONFIG.default_avatar,
                    "llmConfigured": bool(CONFIG.ark_key and CONFIG.ark_model),
                    "llmModel": CONFIG.ark_model if CONFIG.ark_key else None,
                    "llmProvider": "Volcengine Ark Agent Plan" if "volces.com" in CONFIG.ark_base else ("OpenAI-Compatible" if CONFIG.ark_key else None),
                    "models": SIGN_SPEAK_MODELS,
                    "avatars": SIGN_SPEAK_AVATARS,
                },
            )

        if path == "/api/sample-scenario":
            return self._send_json(200, SAMPLE_SCENARIO)

        if path == "/api/usage":
            key = self._require_sign_speak_key()
            if not key:
                return
            qs = urllib.parse.parse_qs(parsed.query)
            start_time = int(qs.get("start_time", [str(int(time.time()) - 30 * 86400)])[0])
            status, raw, _ = sign_speak_request("GET", f"/usage?start_time={start_time}", key)
            if status >= 400:
                return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
            return self._send_json(200, json.loads(raw.decode("utf-8")))

        m = re.fullmatch(r"/api/sign/translations/([a-zA-Z0-9._:-]+)", path)
        if m:
            key = self._require_sign_speak_key()
            if not key:
                return
            tx_id = m.group(1)
            status, raw, _ = sign_speak_request("GET", f"/sign/translations/{tx_id}", key)
            if status >= 400:
                return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
            return self._send_json(200, json.loads(raw.decode("utf-8")))

        m = re.fullmatch(r"/api/sign/generations/([a-zA-Z0-9._:-]+)", path)
        if m:
            key = self._require_sign_speak_key()
            if not key:
                return
            gen_id = m.group(1)
            status, raw, _ = sign_speak_request("GET", f"/sign/generations/{gen_id}", key)
            if status >= 400:
                return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
            return self._send_json(200, json.loads(raw.decode("utf-8")))

        if path.startswith("/api/"):
            return self._send_json(404, {"error": "not_found", "message": f"Unknown API endpoint: {path}"})

        return self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/recovery":
                body = self._read_json()
                turns = body.get("turns") if isinstance(body.get("turns"), list) else []
                user_name = str(body.get("user_name") or "Alex")[:60]
                watchwords = [str(w)[:40] for w in (body.get("watchwords") or [])][:15]
                gap_seconds = max(10, min(3600, int(body.get("gap_seconds") or 60)))
                result = generate_recovery(
                    turns=turns,
                    user_name=user_name,
                    watchwords=watchwords,
                    gap_seconds=gap_seconds,
                    ark_api_key=CONFIG.ark_key,
                    ark_base_url=CONFIG.ark_base,
                    ark_model=CONFIG.ark_model,
                )
                return self._send_json(200, result)

            if path == "/api/simplify":
                body = self._read_json()
                text = str(body.get("text") or "")[:4000]
                result = generate_simplified(
                    text=text,
                    ark_api_key=CONFIG.ark_key,
                    ark_base_url=CONFIG.ark_base,
                    ark_model=CONFIG.ark_model,
                )
                return self._send_json(200, result)

            if path == "/api/tone":
                body = self._read_json()
                text = str(body.get("text") or "")[:2000]
                signals = body.get("signals") if isinstance(body.get("signals"), dict) else {}
                result = generate_tone_note(
                    text=text,
                    signals=signals,
                    ark_api_key=CONFIG.ark_key,
                    ark_base_url=CONFIG.ark_base,
                    ark_model=CONFIG.ark_model,
                )
                return self._send_json(200, result)

            if path == "/api/realtime/session":
                key = self._require_sign_speak_key()
                if not key:
                    return
                body = self._read_json()
                payload, extra_headers = build_realtime_session_payload(body)
                status, raw, _ = sign_speak_request(
                    "POST",
                    "/realtime/client_secrets",
                    key,
                    json_body=payload,
                    extra_headers=extra_headers,
                )
                if status >= 400:
                    return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
                return self._send_json(200, json.loads(raw.decode("utf-8")))

            if path == "/api/sign/upload-and-translate":
                key = self._require_sign_speak_key()
                if not key:
                    return
                return self._handle_upload_and_translate(key, parsed.query)

            if path == "/api/sign/generations":
                key = self._require_sign_speak_key()
                if not key:
                    return
                body = self._read_json()
                text = str(body.get("text") or "").strip()[:4000]
                if not text:
                    return self._send_json(400, {"error": "invalid_request", "message": "text is required."})
                avatar = str(body.get("avatar") or CONFIG.default_avatar).strip()
                if avatar not in ALLOWED_AVATARS:
                    avatar = CONFIG.default_avatar
                background = str(body.get("background") or "transparent").strip()
                if background not in {"original", "solid", "transparent"}:
                    background = "transparent"
                payload: dict[str, Any] = {
                    "model": "slg.3.md",
                    "input": {"text": text},
                    "avatar": avatar,
                    "background": background,
                }
                if background == "solid":
                    payload["background_color"] = str(body.get("background_color") or "#F6F7F5")
                status, raw, _ = sign_speak_request(
                    "POST",
                    "/sign/generations",
                    key,
                    json_body=payload,
                    extra_headers={"Idempotency-Key": str(uuid.uuid4())},
                )
                if status >= 400:
                    return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
                return self._send_json(202, json.loads(raw.decode("utf-8")))

            if path == "/api/audio/speech":
                key = self._require_sign_speak_key()
                if not key:
                    return
                body = self._read_json()
                text = str(body.get("input") or body.get("text") or "").strip()[:4096]
                if not text:
                    return self._send_json(400, {"error": "invalid_request", "message": "input text is required."})
                voice = str(body.get("voice") or "default-female")
                if voice not in {"default-female", "default-male"}:
                    voice = "default-female"
                status, raw, ct = sign_speak_request(
                    "POST",
                    "/audio/speech",
                    key,
                    json_body={"input": text, "voice": voice, "language": "en"},
                    timeout=60,
                )
                if status >= 400:
                    return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
                self.send_response(200)
                self.send_header("Content-Type", ct or "audio/mpeg")
                self.send_header("Content-Length", str(len(raw)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/feedback":
                key = self._require_sign_speak_key()
                if not key:
                    return
                body = self._read_json()
                segment_id = str(body.get("segment_id") or "").strip()
                rating = str(body.get("rating") or "").strip().lower()
                if not SAFE_ID_RE.match(segment_id):
                    return self._send_json(400, {"error": "invalid_request", "message": "Valid segment_id is required."})
                if rating not in {"good", "bad"}:
                    return self._send_json(400, {"error": "invalid_request", "message": "rating must be 'good' or 'bad'."})
                payload: dict[str, Any] = {"segment_id": segment_id, "rating": rating}
                if body.get("correction"):
                    payload["correction"] = str(body["correction"]).strip()[:2000]
                if body.get("comment"):
                    payload["comment"] = str(body["comment"]).strip()[:1000]
                status, raw, _ = sign_speak_request("POST", "/feedback", key, json_body=payload)
                if status >= 400:
                    return self._send_json(status, {"error": "upstream_error", "message": _extract_sign_speak_error(raw, status)})
                return self._send_json(201, json.loads(raw.decode("utf-8")))

            return self._send_json(404, {"error": "not_found", "message": f"Unknown API endpoint: {path}"})
        except ValueError as exc:
            return self._send_json(400, {"error": "invalid_request", "message": str(exc)})
        except json.JSONDecodeError:
            return self._send_json(400, {"error": "invalid_json", "message": "Request body must be valid JSON."})
        except urllib.error.URLError as exc:
            return self._send_json(502, {"error": "network_error", "message": f"Failed to reach upstream API: {exc.reason}"})
        except Exception as exc:
            return self._send_json(500, {"error": "server_error", "message": str(exc)[:200]})

    def _handle_upload_and_translate(self, key: str, query_str: str) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            return self._send_json(400, {"error": "invalid_upload", "message": "Upload must be between 1 byte and 60 MB."})
        qs = urllib.parse.parse_qs(query_str)
        model = str(qs.get("model", [CONFIG.default_model])[0]).strip()
        if model not in ALLOWED_MODELS:
            model = CONFIG.default_model

        ct_header = self.headers.get("Content-Type") or ""
        raw = self.rfile.read(length)
        filename, mime, file_bytes = parse_uploaded_file_from_multipart(ct_header, raw)

        # Sign-Speak requires `purpose` field strictly BEFORE `file` field.
        mp_body, mp_ct = build_multipart_file_payload(filename, mime, file_bytes, purpose="input")
        up_status, up_raw, _ = sign_speak_request(
            "POST",
            "/files",
            key,
            raw_body=mp_body,
            content_type=mp_ct,
            timeout=90,
        )
        if up_status >= 400:
            return self._send_json(up_status, {"error": "upload_failed", "message": _extract_sign_speak_error(up_raw, up_status)})

        file_obj = json.loads(up_raw.decode("utf-8"))
        file_id = file_obj.get("id")
        if not file_id:
            return self._send_json(502, {"error": "upload_failed", "message": "Missing file_id from Sign-Speak /files."})

        # Poll briefly until uploaded media becomes ready (Sign-Speak inspects media async).
        deadline = time.time() + 30
        while file_obj.get("status") == "processing" and time.time() < deadline:
            time.sleep(0.8)
            f_status, f_raw, _ = sign_speak_request("GET", f"/files/{file_id}", key)
            if f_status < 400:
                file_obj = json.loads(f_raw.decode("utf-8"))
            else:
                break
        if file_obj.get("status") == "rejected":
            return self._send_json(400, {"error": "file_rejected", "message": f"Media rejected: {file_obj.get('rejection_reason', 'invalid media')}"})

        tx_status, tx_raw, _ = sign_speak_request(
            "POST",
            "/sign/translations",
            key,
            json_body={
                "model": model,
                "input": {"file_id": file_id},
                "response_format": "srt",
            },
            extra_headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        if tx_status >= 400:
            return self._send_json(tx_status, {"error": "translation_failed", "message": _extract_sign_speak_error(tx_raw, tx_status)})

        tx_obj = json.loads(tx_raw.decode("utf-8"))
        tx_obj["uploaded_file_id"] = file_id
        return self._send_json(202, tx_obj)

    def _serve_static(self, req_path: str) -> None:
        decoded = urllib.parse.unquote(req_path).replace("\\", "/")
        if "\x00" in decoded or ".." in decoded.split("/") or any(part.startswith(".") for part in decoded.split("/") if part):
            return self._send_json(403, {"error": "forbidden", "message": "Forbidden path."})
        clean = "/index.html" if decoded in {"", "/"} else decoded
        rel = clean.lstrip("/")
        candidate = (PUBLIC_DIR / rel).resolve()
        try:
            candidate.relative_to(PUBLIC_DIR.resolve())
        except ValueError:
            return self._send_json(403, {"error": "forbidden", "message": "Forbidden path."})
        if not candidate.is_file():
            if "." in Path(rel).name:
                return self._send_json(404, {"error": "not_found", "message": "Asset not found."})
            candidate = PUBLIC_DIR / "index.html"
        if not candidate.is_file():
            return self._send_json(404, {"error": "not_found", "message": "Static assets missing."})
        data = candidate.read_bytes()
        mime, _ = mimetypes.guess_type(str(candidate))
        if candidate.suffix == ".js":
            mime = "text/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif candidate.suffix == ".html":
            mime = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8787"))
    httpd = ThreadingHTTPServer((host, port), HoldTheFloorHandler)
    print(f"HoldTheFloor server running at http://{host}:{port}")
    print(f"  Sign-Speak API key: {'CONFIGURED' if CONFIG.sign_speak_key else 'NOT SET (Demo Replay Mode ready)'}")
    print(f"  Volcengine Ark LLM: {'CONFIGURED (' + CONFIG.ark_model + ')' if CONFIG.ark_key else 'NOT SET (local rules fallback)'}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down HoldTheFloor server.")
        httpd.server_close()


if __name__ == "__main__":
    main()
