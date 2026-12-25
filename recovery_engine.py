"""Conversation recovery, Plain-English simplification, and hedged tone engine.

Uses Volcengine Ark Agent Plan (or any OpenAI-compatible endpoint) when configured,
and transparently falls back to a deterministic rule-based engine when offline or
when no LLM key is provided. Never fabricates LLM attribution.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from prompts import RECOVERY_SYSTEM_PROMPT, SIMPLIFY_SYSTEM_PROMPT, TONE_SYSTEM_PROMPT

FILLER_PATTERN = re.compile(
    r"\b(just|kind of|sort of|basically|actually|you know|like|um|uh|really|literally)\b\s*",
    re.IGNORECASE,
)
CHANGE_PATTERN = re.compile(
    r"\b(moved|move|changed|change|new deadline|deadline|lock|reschedul\w*|room\s+\d+|"
    r"\d{1,2}:\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm)|monday|tuesday|wednesday|thursday|friday)\b",
    re.IGNORECASE,
)
IDIOM_REPLACEMENTS = [
    (re.compile(r"\bpush(?:ed|ing)?\s+it\s+back\b", re.IGNORECASE), "move it later"),
    (re.compile(r"\btouch base\b", re.IGNORECASE), "check in"),
    (re.compile(r"\bon the same page\b", re.IGNORECASE), "agreed"),
    (re.compile(r"\bheads up\b", re.IGNORECASE), "quick notice"),
    (re.compile(r"\bcircle back\b", re.IGNORECASE), "talk again later"),
    (re.compile(r"\bside note\s*(?:on\s+)?", re.IGNORECASE), "Also about "),
]


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def call_openai_compatible(
    *,
    api_key: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 900,
    temperature: float = 0.2,
    timeout: int = 25,
) -> str:
    """Call an OpenAI-compatible /chat/completions endpoint using stdlib urllib."""
    endpoint = base_url.rstrip("/") + "/chat/completions"
    body_dict: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if "volces.com" in base_url:
        # Disable unnecessary hidden reasoning tokens for low-latency live meeting recovery.
        body_dict["thinking"] = {"type": "disabled"}
    payload = json.dumps(body_dict).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "HoldTheFloor-IRIS5/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("LLM returned no choices")
    msg = choices[0].get("message") or {}
    content = (msg.get("content") or "").strip()
    if not content:
        raise RuntimeError("LLM returned empty content")
    return content


def _clean_str(val: Any, fallback: str = "") -> str:
    if isinstance(val, str):
        return val.strip()
    return fallback


def sanitize_recovery_payload(raw_obj: dict[str, Any], turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate and normalize LLM JSON output so the UI never breaks."""
    addressed_raw = raw_obj.get("addressed_to_you") if isinstance(raw_obj.get("addressed_to_you"), dict) else {}
    urgency = _clean_str(addressed_raw.get("urgency"), "low").lower()
    if urgency not in {"high", "normal", "low"}:
        urgency = "normal"

    threads_out = []
    for item in (raw_obj.get("threads") or [])[:5]:
        if not isinstance(item, dict):
            continue
        status = _clean_str(item.get("status"), "open").lower()
        if status not in {"needs_action", "open", "resolved"}:
            status = "open"
        speakers = [str(s).strip() for s in (item.get("speakers") or []) if str(s).strip()][:5]
        topic = _clean_str(item.get("topic"), "Discussion")
        summary = _clean_str(item.get("summary"))
        if summary:
            threads_out.append({"topic": topic, "speakers": speakers, "summary": summary, "status": status})

    changes = [str(c).strip() for c in (raw_obj.get("changes") or []) if str(c).strip()][:6]

    replies_out = []
    for item in (raw_obj.get("suggested_replies") or [])[:4]:
        if isinstance(item, dict):
            txt = _clean_str(item.get("text"))
            if txt:
                replies_out.append({"label": _clean_str(item.get("label"), "Reply"), "text": txt})
        elif isinstance(item, str) and item.strip():
            replies_out.append({"label": "Reply", "text": item.strip()})

    headline = _clean_str(raw_obj.get("headline"))
    if not headline and turns:
        headline = f"{len(turns)} recent updates captured — review below."

    avatar_script = _clean_str(raw_obj.get("plain_language_avatar_script"))
    if not avatar_script:
        avatar_script = simplify_rules(headline)

    return {
        "headline": headline,
        "addressed_to_you": {
            "detected": bool(addressed_raw.get("detected")),
            "speaker": _clean_str(addressed_raw.get("speaker")) or None,
            "turn_id": _clean_str(addressed_raw.get("turn_id")) or None,
            "summary": _clean_str(addressed_raw.get("summary")) or None,
            "urgency": urgency,
        },
        "threads": threads_out,
        "changes": changes,
        "tone_note": _clean_str(raw_obj.get("tone_note")) or "Delivery cues are unclear from text alone; verify if unsure.",
        "suggested_replies": replies_out,
        "plain_language_avatar_script": avatar_script,
    }


def simplify_rules(text: str) -> str:
    """Deterministic Plain English simplification fallback."""
    cleaned = text.strip()
    for pat, repl in IDIOM_REPLACEMENTS:
        cleaned = pat.sub(repl, cleaned)
    cleaned = FILLER_PATTERN.sub("", cleaned)
    cleaned = re.sub(r"\s*[—–-]{1,2}\s*", ". ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.?!])", r"\1", cleaned)
    cleaned = re.sub(r"\.{2,}", ".", cleaned).strip()
    if cleaned and cleaned[-1] not in ".?!":
        cleaned += "."
    return cleaned


def tone_rules(text: str, signals: dict[str, Any] | None = None) -> str:
    """Deterministic Audire-inspired hedged delivery cue note."""
    sig = signals or {}
    notes: list[str] = []
    if sig.get("question") or text.strip().endswith("?") or (isinstance(sig.get("end_rise_st"), (int, float)) and sig["end_rise_st"] >= 2.5):
        notes.append("Sounds like a question waiting for a reply")
    pause_before = sig.get("pause_before_s")
    if isinstance(pause_before, (int, float)) and pause_before >= 1.0:
        notes.append("there was a noticeable pause beforehand")
    rate = sig.get("rate_sps")
    if isinstance(rate, (int, float)) and rate >= 4.7:
        notes.append("delivered fairly quickly")
    elif isinstance(rate, (int, float)) and 0 < rate <= 3.3:
        notes.append("delivered at a slower pace")
    conf = sig.get("confidence")
    if isinstance(conf, (int, float)) and conf < 0.7:
        notes.append(f"recognition confidence is modest ({conf:.2f}), so double-check the words")
    if not notes:
        return "Delivery cues are unclear from text alone; rely on the words or ask to confirm."
    msg = ", and ".join(notes) + "."
    return msg[0].upper() + msg[1:]


def recover_rules(
    turns: list[dict[str, Any]],
    user_name: str = "Alex",
    watchwords: list[str] | None = None,
    gap_seconds: int = 60,
) -> dict[str, Any]:
    """Deterministic conversation recovery fallback (honest, zero fabrication)."""
    if not turns:
        return {
            "headline": "No conversation turns yet in this window.",
            "addressed_to_you": {
                "detected": False,
                "speaker": None,
                "turn_id": None,
                "summary": None,
                "urgency": "low",
            },
            "threads": [],
            "changes": [],
            "tone_note": "No recent speech or signing captured yet.",
            "suggested_replies": [
                {"label": "Check in", "text": "Ready when you are — I am following live captions."}
            ],
            "plain_language_avatar_script": "Nothing happened in the last minute.",
        }

    name_re = re.compile(rf"\b{re.escape(user_name.strip())}\b", re.IGNORECASE) if user_name.strip() else None
    addressed_turn = None
    for t in reversed(turns):
        txt = t.get("text", "")
        if name_re and name_re.search(txt):
            addressed_turn = t
            break
    if addressed_turn is None:
        for t in reversed(turns):
            if t.get("text", "").strip().endswith("?") or (t.get("signals") or {}).get("question"):
                addressed_turn = t
                break

    by_thread: dict[str, list[dict[str, Any]]] = {}
    for t in turns:
        label = (t.get("thread") or "General").strip()
        by_thread.setdefault(label, []).append(t)

    threads_out = []
    for label, group in list(by_thread.items())[:5]:
        speakers = []
        for t in group:
            sp = (t.get("speaker") or "Speaker").strip()
            if sp not in speakers:
                speakers.append(sp)
        latest = group[-1]
        has_action = addressed_turn in group or any(CHANGE_PATTERN.search(x.get("text", "")) for x in group)
        status = "needs_action" if (addressed_turn in group) else ("open" if has_action else "resolved")
        summary_text = latest.get("text", "").strip()
        if len(summary_text) > 130:
            summary_text = summary_text[:127].rstrip() + "..."
        threads_out.append(
            {
                "topic": label,
                "speakers": speakers,
                "summary": summary_text,
                "status": status,
            }
        )

    changes: list[str] = []
    for t in turns:
        txt = t.get("text", "").strip()
        if CHANGE_PATTERN.search(txt):
            short = txt if len(txt) <= 120 else txt[:117].rstrip() + "..."
            speaker = t.get("speaker") or "Speaker"
            changes.append(f"{speaker}: {short}")
    changes = changes[:4]

    if addressed_turn:
        sp = addressed_turn.get("speaker") or "Someone"
        headline = f"{sp} addressed you directly — check the highlighted prompt."
        tone_note = tone_rules(addressed_turn.get("text", ""), addressed_turn.get("signals"))
        avatar_script = simplify_rules(
            f"{sp} asked you a question. " + (changes[-1].split(": ", 1)[-1] if changes else addressed_turn.get("text", ""))
        )
        if len(avatar_script.split()) > 28:
            avatar_script = " ".join(avatar_script.split()[:28]).rstrip(",;") + "."
    else:
        headline = f"{len(turns)} turns across {len(threads_out)} threads in the last {gap_seconds}s."
        tone_note = "No direct mention detected; review changed details below."
        avatar_script = simplify_rules(changes[-1] if changes else turns[-1].get("text", ""))

    suggested = [
        {"label": "Hold the floor", "text": "Hold on a second — I want to respond to that point."},
        {"label": "Confirm change", "text": "Just to confirm the new time and room — can you put both in chat?"},
        {"label": "Acknowledge", "text": "Got it, thank you. I will check and reply shortly."},
    ]

    return {
        "headline": headline,
        "addressed_to_you": {
            "detected": addressed_turn is not None,
            "speaker": (addressed_turn.get("speaker") if addressed_turn else None),
            "turn_id": (addressed_turn.get("id") if addressed_turn else None),
            "summary": (addressed_turn.get("text") if addressed_turn else None),
            "urgency": "high" if addressed_turn else "normal",
        },
        "threads": threads_out,
        "changes": changes,
        "tone_note": tone_note,
        "suggested_replies": suggested,
        "plain_language_avatar_script": avatar_script,
    }


def generate_recovery(
    *,
    turns: list[dict[str, Any]],
    user_name: str,
    watchwords: list[str],
    gap_seconds: int,
    ark_api_key: str,
    ark_base_url: str,
    ark_model: str,
) -> dict[str, Any]:
    """Generate recovery briefing via Ark LLM if configured, else deterministic rules."""
    if ark_api_key and ark_model and turns:
        user_payload = json.dumps(
            {
                "gap_seconds": gap_seconds,
                "user_name": user_name,
                "watchwords": watchwords,
                "turns": [
                    {
                        "id": t.get("id"),
                        "timestamp": t.get("timestamp_label") or t.get("offset_s"),
                        "speaker": t.get("speaker"),
                        "channel": t.get("channel", "asr"),
                        "thread": t.get("thread"),
                        "text": t.get("text"),
                        "signals": t.get("signals", {}),
                    }
                    for t in turns[-24:]
                ],
            },
            ensure_ascii=False,
        )
        try:
            raw_reply = call_openai_compatible(
                api_key=ark_api_key,
                base_url=ark_base_url,
                model=ark_model,
                system_prompt=RECOVERY_SYSTEM_PROMPT,
                user_content=user_payload,
                max_tokens=900,
                temperature=0.2,
                timeout=35,
            )
            parsed = json.loads(_strip_json_fences(raw_reply))
            if isinstance(parsed, dict):
                result = sanitize_recovery_payload(parsed, turns)
                result["engine"] = "ark-llm"
                result["model"] = ark_model
                return result
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError, ValueError) as exc:
            fallback = recover_rules(turns, user_name, watchwords, gap_seconds)
            fallback["engine"] = "local-rules-fallback"
            fallback["fallback_reason"] = str(exc)[:180]
            return fallback

    fallback = recover_rules(turns, user_name, watchwords, gap_seconds)
    fallback["engine"] = "local-rules"
    return fallback


def generate_simplified(
    *,
    text: str,
    ark_api_key: str,
    ark_base_url: str,
    ark_model: str,
) -> dict[str, Any]:
    if not text.strip():
        return {"simplified": "", "engine": "local-rules"}
    if ark_api_key and ark_model:
        try:
            rewritten = call_openai_compatible(
                api_key=ark_api_key,
                base_url=ark_base_url,
                model=ark_model,
                system_prompt=SIMPLIFY_SYSTEM_PROMPT,
                user_content=text.strip(),
                max_tokens=220,
                temperature=0.2,
                timeout=18,
            )
            return {"simplified": rewritten.strip(), "engine": "ark-llm", "model": ark_model}
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError) as exc:
            return {"simplified": simplify_rules(text), "engine": "local-rules-fallback", "fallback_reason": str(exc)[:160]}
    return {"simplified": simplify_rules(text), "engine": "local-rules"}


def generate_tone_note(
    *,
    text: str,
    signals: dict[str, Any] | None,
    ark_api_key: str,
    ark_base_url: str,
    ark_model: str,
) -> dict[str, Any]:
    if not text.strip():
        return {"note": "No text provided.", "engine": "local-rules"}
    if ark_api_key and ark_model:
        payload = json.dumps({"transcript": text.strip(), "signals": signals or {}}, ensure_ascii=False)
        try:
            note = call_openai_compatible(
                api_key=ark_api_key,
                base_url=ark_base_url,
                model=ark_model,
                system_prompt=TONE_SYSTEM_PROMPT,
                user_content=payload,
                max_tokens=160,
                temperature=0.2,
                timeout=15,
            )
            return {"note": note.strip(), "engine": "ark-llm", "model": ark_model}
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError) as exc:
            return {"note": tone_rules(text, signals), "engine": "local-rules-fallback", "fallback_reason": str(exc)[:160]}
    return {"note": tone_rules(text, signals), "engine": "local-rules"}
