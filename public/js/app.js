/**
 * HoldTheFloor — Main accessible client controller.
 * Uses safe DOM builders (no untrusted innerHTML) and native <dialog> top-layer APIs.
 */

import { api, setSessionSignSpeakKey, hasSessionSignSpeakKey } from "./api.js";
import { SignSpeakRealtimeClient } from "./webrtc.js";

const state = {
  config: null,
  scenario: null,
  turns: [],
  activeThread: "All",
  replayIndex: 0,
  replayTimer: null,
  awaySince: null,
  awayTimer: null,
  dismissedTurnIds: new Set(),
  draftSegments: [],
  draftConfidence: null,
  draftModel: null,
  draftSrtUrl: null,
  lastRecovery: null,
  sharedHistory: [],
  rtcClient: null,
  rtcAdmitted: false,
  rtcSigning: false,
  rtcAvatarActive: false,
  srTimer: null,
};

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  for (const child of children) {
    if (child == null || child === false) continue;
    node.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

function announce(message, urgent = false) {
  const target = urgent ? $("sr-assertive") : $("sr-polite");
  if (!target) return;
  clearTimeout(state.srTimer);
  state.srTimer = setTimeout(() => {
    target.textContent = "";
    requestAnimationFrame(() => {
      target.textContent = message;
    });
  }, 120);
}

function setDockState(label, variant = "accent") {
  const badge = $("dock-state-badge");
  badge.textContent = label;
  badge.className = `pill pill-${variant}`;
}

function getUserName() {
  return ($("user-name-input").value || "Alex").trim();
}

function getWatchwords() {
  return ($("watchwords-input").value || "")
    .split(",")
    .map((w) => w.trim())
    .filter(Boolean);
}

function isSignSpeakReady() {
  return Boolean(state.config?.signSpeakConfigured || hasSessionSignSpeakKey());
}

function updateServicePills() {
  const apiPill = $("pill-api");
  if (state.config?.signSpeakConfigured) {
    apiPill.textContent = "Sign-Speak: Live API";
    apiPill.className = "pill pill-ok";
  } else if (hasSessionSignSpeakKey()) {
    apiPill.textContent = "Sign-Speak: Session key";
    apiPill.className = "pill pill-ok";
  } else {
    apiPill.textContent = "Sign-Speak: Demo mode";
    apiPill.className = "pill pill-muted";
  }

  const llmPill = $("pill-llm");
  if (state.config?.llmConfigured) {
    llmPill.textContent = `Recovery AI: ${state.config.llmModel || "Ark"}`;
    llmPill.className = "pill pill-accent";
  } else {
    llmPill.textContent = "Recovery AI: Local rules";
    llmPill.className = "pill pill-muted";
  }

  const diag = $("diag-summary");
  diag.textContent =
    `Sign-Speak key: ${state.config?.signSpeakConfigured ? "configured in server .env" : hasSessionSignSpeakKey() ? "session key in memory" : "not set (Demo Replay Mode active)"} | ` +
    `Recovery AI: ${state.config?.llmConfigured ? `${state.config.llmProvider} (${state.config.llmModel})` : "deterministic local rules"}`;
}

function renderHighlightedText(container, text, watchwords) {
  container.textContent = "";
  const valid = watchwords.filter((w) => w.length >= 2).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!valid.length) {
    container.textContent = text;
    return;
  }
  const regex = new RegExp(`\\b(${valid.join("|")})\\b`, "gi");
  let last = 0;
  let match;
  while ((match = regex.exec(text)) !== null) {
    if (match.index > last) container.append(document.createTextNode(text.slice(last, match.index)));
    container.append(el("mark", { text: match[0] }));
    last = match.index + match[0].length;
  }
  if (last < text.length) container.append(document.createTextNode(text.slice(last)));
}

function renderThreadFilters() {
  const host = $("thread-filters");
  host.textContent = "";
  const topics = ["All", ...new Set(state.turns.map((t) => t.thread || "General"))];
  for (const topic of topics) {
    const count = topic === "All" ? state.turns.length : state.turns.filter((t) => (t.thread || "General") === topic).length;
    host.append(
      el("button", {
        type: "button",
        class: "reply-chip",
        "aria-pressed": state.activeThread === topic ? "true" : "false",
        text: `${topic} (${count})`,
        onClick: () => {
          state.activeThread = topic;
          renderThreadFilters();
          renderTurns();
        },
      })
    );
  }
}

function isAddressedToUser(turn) {
  const name = getUserName();
  if (!name) return false;
  const re = new RegExp(`\\b${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
  return re.test(turn.text || "");
}

function triggerForYouAlert(turn) {
  if (state.dismissedTurnIds.has(turn.id)) return;
  const banner = $("for-you-banner");
  $("for-you-text").textContent = `${turn.speaker} mentioned you: "${turn.text}"`;
  banner.hidden = false;
  banner.classList.remove("pulse-once");
  void banner.offsetWidth;
  banner.classList.add("pulse-once");
  if ($("haptic-toggle").checked && typeof navigator.vibrate === "function") {
    try { navigator.vibrate([120, 80, 120]); } catch {}
  }
  announce(`Directed at you by ${turn.speaker}: ${turn.text}`, true);
}

function renderTurns() {
  const list = $("turns-list");
  list.textContent = "";
  const watchwords = getWatchwords();
  const visible = state.activeThread === "All"
    ? state.turns
    : state.turns.filter((t) => (t.thread || "General") === state.activeThread);

  if (!visible.length) {
    list.append(el("li", { class: "hint-text", text: "No conversation turns yet. Click \"Play 4-speaker demo\" or add a line below." }));
    return;
  }

  for (const turn of visible) {
    const addressed = isAddressedToUser(turn);
    const isAsl = turn.channel === "slr";
    const textEl = el("p", { class: "turn-text" });
    renderHighlightedText(textEl, turn.text || "", watchwords);

    const card = el(
      "li",
      { class: `turn-card${addressed ? " is-addressed" : ""}${isAsl ? " is-asl" : ""}` },
      [
        el("div", { class: "turn-meta" }, [
          el("span", { class: "turn-speaker", text: turn.speaker || "Speaker" }),
          turn.role ? el("span", { class: "hint-text", text: turn.role }) : null,
          el("span", { class: "pill pill-muted", text: turn.thread || "General" }),
          isAsl ? el("span", { class: "pill pill-ok", text: "ASL confirmed" }) : null,
          addressed ? el("span", { class: "badge badge-alert", text: "For you" }) : null,
          el("span", { class: "turn-time", text: turn.timestamp_label || "live" }),
        ]),
        textEl,
        turn.tone_hint ? el("p", { class: "turn-cue", text: `Delivery cue: ${turn.tone_hint}` }) : null,
      ]
    );
    list.append(card);
  }
}

function pushTurn(turn) {
  state.turns.push(turn);
  renderThreadFilters();
  renderTurns();
  if (isAddressedToUser(turn) && turn.channel !== "slr") {
    triggerForYouAlert(turn);
  }
}

function stopReplay() {
  if (state.replayTimer) {
    clearInterval(state.replayTimer);
    state.replayTimer = null;
  }
  $("btn-demo-play").textContent = "Play 4-speaker demo";
}

function stepReplay() {
  const all = state.scenario?.turns || [];
  if (state.replayIndex >= all.length) {
    stopReplay();
    return false;
  }
  pushTurn(all[state.replayIndex]);
  state.replayIndex += 1;
  if (state.replayIndex >= all.length) stopReplay();
  return true;
}

function resetReplay() {
  stopReplay();
  state.turns = [];
  state.replayIndex = 0;
  state.activeThread = "All";
  state.dismissedTurnIds.clear();
  $("for-you-banner").hidden = true;
  $("recovery-content").hidden = true;
  $("recovery-empty").hidden = false;
  $("recovery-engine-badge").textContent = "Ready";
  renderThreadFilters();
  renderTurns();
}

function toggleReplay() {
  if (state.replayTimer) {
    stopReplay();
    return;
  }
  if (state.replayIndex >= (state.scenario?.turns?.length || 0)) {
    resetReplay();
  }
  stepReplay();
  $("btn-demo-play").textContent = "Pause demo";
  state.replayTimer = setInterval(() => {
    if (!stepReplay()) stopReplay();
  }, 1600);
}

async function loadDemoAndCatchUp() {
  stopReplay();
  state.turns = [...(state.scenario?.turns || [])];
  state.replayIndex = state.turns.length;
  renderThreadFilters();
  renderTurns();
  const addressed = state.turns.find((t) => isAddressedToUser(t));
  if (addressed) triggerForYouAlert(addressed);
  await runRecovery();
}

function startAwayBreak() {
  state.awaySince = Date.now();
  $("btn-away").setAttribute("aria-pressed", "true");
  $("away-banner").hidden = false;
  $("away-elapsed").textContent = "0s";
  clearInterval(state.awayTimer);
  state.awayTimer = setInterval(() => {
    const secs = Math.max(1, Math.round((Date.now() - state.awaySince) / 1000));
    $("away-elapsed").textContent = `${secs}s`;
  }, 1000);
  announce("Focus break started. Press Space when you return to catch up.");
}

async function returnFromAwayBreak() {
  let gap = Number($("gap-select").value) || 75;
  if (state.awaySince) {
    gap = Math.max(10, Math.round((Date.now() - state.awaySince) / 1000));
    state.awaySince = null;
  }
  clearInterval(state.awayTimer);
  state.awayTimer = null;
  $("btn-away").setAttribute("aria-pressed", "false");
  $("away-banner").hidden = true;
  await runRecovery(gap);
}

async function runRecovery(overrideGap) {
  const btn = $("btn-miss");
  const gapSeconds = overrideGap || Number($("gap-select").value) || 75;
  btn.disabled = true;
  $("recovery-engine-badge").textContent = "Summarizing...";
  $("recovery-engine-badge").className = "pill pill-accent";

  try {
    const res = await api.recover({
      turns: state.turns,
      user_name: getUserName(),
      watchwords: getWatchwords(),
      gap_seconds: gapSeconds,
    });
    state.lastRecovery = res;
    renderRecovery(res);
    announce(`Catch-up ready. ${res.headline}`);
  } catch (err) {
    $("recovery-engine-badge").textContent = "Error";
    $("recovery-engine-badge").className = "pill pill-danger";
    announce(`Recovery failed: ${err.message}`, true);
  } finally {
    btn.disabled = false;
  }
}

function renderRecovery(res) {
  $("recovery-empty").hidden = true;
  $("recovery-content").hidden = false;

  const engineBadge = $("recovery-engine-badge");
  if (res.engine === "ark-llm") {
    engineBadge.textContent = `AI · ${res.model || "Ark"}`;
    engineBadge.className = "pill pill-ok";
  } else if (res.engine === "local-rules-fallback") {
    engineBadge.textContent = "Fallback rules";
    engineBadge.className = "pill pill-warn";
  } else {
    engineBadge.textContent = "Local rules";
    engineBadge.className = "pill pill-muted";
  }

  $("recovery-headline").textContent = res.headline || "Catch-up summary ready.";

  const addressedBox = $("recovery-addressed");
  if (res.addressed_to_you?.detected && res.addressed_to_you?.summary) {
    addressedBox.hidden = false;
    $("addressed-speaker").textContent = `${res.addressed_to_you.speaker || "Someone"} asked / mentioned you:`;
    $("addressed-summary").textContent = res.addressed_to_you.summary;
  } else {
    addressedBox.hidden = true;
  }

  const threadsHost = $("recovery-threads");
  threadsHost.textContent = "";
  for (const th of res.threads || []) {
    const badgeClass = th.status === "needs_action" ? "pill-warn" : th.status === "resolved" ? "pill-ok" : "pill-accent";
    const statusLabel = th.status === "needs_action" ? "Needs action" : th.status === "resolved" ? "Resolved" : "Open";
    threadsHost.append(
      el("li", { class: "thread-summary-item" }, [
        el("div", { class: "thread-summary-top" }, [
          el("strong", { text: th.topic }),
          el("span", { class: `pill ${badgeClass}`, text: statusLabel }),
        ]),
        el("p", { text: th.summary }),
        th.speakers?.length ? el("p", { class: "hint-text", text: `Speakers: ${th.speakers.join(", ")}` }) : null,
      ])
    );
  }
  if (!(res.threads || []).length) {
    threadsHost.append(el("li", { class: "hint-text", text: "No active threads in this window." }));
  }

  const changesHost = $("recovery-changes");
  changesHost.textContent = "";
  for (const ch of res.changes || []) {
    changesHost.append(el("li", { text: ch }));
  }
  if (!(res.changes || []).length) {
    changesHost.append(el("li", { class: "hint-text", text: "No time, room, or deadline changes detected." }));
  }

  $("recovery-tone").textContent = res.tone_note ? `Delivery cue: ${res.tone_note}` : "";
  $("avatar-script-text").textContent = res.plain_language_avatar_script || "";
  $("avatar-status").textContent = isSignSpeakReady()
    ? "Ready to render with Sign-Speak slg.3.md avatar."
    : "Connect a Sign-Speak API key in Settings to render this script with a live signing avatar.";

  const repliesHost = $("suggested-replies");
  repliesHost.textContent = "";
  for (const r of res.suggested_replies || []) {
    repliesHost.append(
      el("button", {
        type: "button",
        class: "reply-chip",
        text: `${r.label}: "${r.text}"`,
        onClick: () => loadDraft({ text: r.text, confidence: null, model: "draft-reply", segments: [] }),
      })
    );
  }
}

function loadDraft({ text, confidence = null, model = null, segments = [], srtUrl = null }) {
  $("draft-textarea").value = text || "";
  state.draftConfidence = confidence;
  state.draftModel = model;
  state.draftSegments = Array.isArray(segments) ? segments : [];
  state.draftSrtUrl = srtUrl;

  const badge = $("confidence-badge");
  const hint = $("confidence-hint");
  if (typeof confidence === "number") {
    if (confidence >= 0.85) {
      badge.textContent = `High · ${confidence.toFixed(2)}`;
      badge.className = "pill pill-ok";
      hint.textContent = `Draft from ${model || "IRIS 5"} — still yours to confirm before anyone sees or hears it.`;
    } else if (confidence >= 0.65) {
      badge.textContent = `Moderate · ${confidence.toFixed(2)}`;
      badge.className = "pill pill-warn";
      hint.textContent = "Moderate confidence — please glance over key times, numbers, and names before sharing.";
    } else {
      badge.textContent = `Low · ${confidence.toFixed(2)}`;
      badge.className = "pill pill-danger";
      hint.textContent = "Low recognition confidence — please edit or confirm carefully before speaking.";
    }
    setDockState("Review draft", confidence >= 0.85 ? "ok" : "warn");
  } else {
    badge.textContent = model === "draft-reply" ? "Editable reply" : "Manual draft";
    badge.className = "pill pill-accent";
    hint.textContent = "Review or edit your exact words before sharing.";
    setDockState("Draft ready", "accent");
  }

  $("btn-download-srt").hidden = !srtUrl;
  renderSegmentsReview();
  $("draft-textarea").focus();
}

function renderSegmentsReview() {
  const host = $("segments-review");
  host.textContent = "";
  if (!state.draftSegments.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;
  host.append(el("p", { class: "hint-text", text: "Segment feedback (sent to POST /v1/feedback when live):" }));
  for (const seg of state.draftSegments) {
    const statusMsg = el("span", { class: "hint-text" });
    const row = el("div", { class: "seg-card" }, [
      el("div", { text: `[${Number(seg.start || 0).toFixed(1)}s–${Number(seg.end || 0).toFixed(1)}s] ${seg.text}` }),
      el("div", { class: "seg-card-actions" }, [
        el("button", {
          type: "button",
          class: "btn btn-sm btn-ghost",
          "aria-label": `Mark segment accurate: ${seg.text}`,
          text: "Accurate",
          onClick: () => sendSegmentFeedback(seg, "good", statusMsg),
        }),
        el("button", {
          type: "button",
          class: "btn btn-sm btn-ghost",
          "aria-label": `Report error for segment: ${seg.text}`,
          text: "Fix error",
          onClick: () => sendSegmentFeedback(seg, "bad", statusMsg),
        }),
        statusMsg,
      ]),
    ]);
    host.append(row);
  }
}

async function sendSegmentFeedback(seg, rating, statusEl) {
  let correction = "";
  if (rating === "bad") {
    correction = ($("draft-textarea").value || "").trim();
  }
  if (!isSignSpeakReady() || String(seg.id || "").startsWith("demo_")) {
    statusEl.textContent = `Demo logged (${rating}) — live key posts directly to /v1/feedback.`;
    return;
  }
  statusEl.textContent = "Sending...";
  try {
    await api.submitFeedback({
      segment_id: seg.id,
      rating,
      correction: rating === "bad" ? correction : undefined,
      comment: "HoldTheFloor user review",
    });
    statusEl.textContent = "Saved to Sign-Speak feedback.";
  } catch (err) {
    statusEl.textContent = `Feedback failed: ${err.message}`;
  }
}

async function simplifyDraft() {
  const input = $("draft-textarea").value.trim();
  if (!input) return;
  const btn = $("btn-simplify-draft");
  btn.disabled = true;
  try {
    const res = await api.simplify(input);
    $("draft-textarea").value = res.simplified;
    $("share-status").textContent =
      res.engine === "ark-llm"
        ? `Simplified with ${res.model} for Plain English / ASL avatar.`
        : "Simplified with local Plain-English rules.";
  } catch (err) {
    $("share-status").textContent = `Simplify failed: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

async function shareDraft({ speak = true }) {
  const text = $("draft-textarea").value.trim();
  if (!text) {
    $("share-status").textContent = "Add or sign a message before sharing.";
    $("draft-textarea").focus();
    return;
  }

  // Record in conversation timeline + history
  pushTurn({
    id: `asl_${Date.now()}`,
    timestamp_label: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    speaker: getUserName(),
    role: "You (Confirmed ASL)",
    channel: "slr",
    thread: state.activeThread === "All" ? "Release Timeline" : state.activeThread,
    text,
    tone_hint: "Approved by signer before sharing.",
  });

  state.sharedHistory.unshift(text);
  const hist = $("shared-history");
  hist.textContent = "";
  for (const item of state.sharedHistory.slice(0, 5)) {
    hist.append(el("li", { class: "history-item", text: item }));
  }

  // Open high-contrast room card (<dialog> native modal)
  $("room-card-heading").textContent = text;
  $("room-card-sender").textContent = getUserName();
  $("room-card-audio-label").textContent = speak ? "Spoken + visual display" : "Silent visual display";
  $("room-card-dialog").showModal();
  setDockState("Shared", "ok");

  if (!speak) {
    $("share-status").textContent = "Shown silently on room card.";
    return;
  }

  if (isSignSpeakReady()) {
    $("share-status").textContent = "Generating speech via Sign-Speak /v1/audio/speech...";
    try {
      const blob = await api.synthesizeSpeech(text, "default-female");
      const url = URL.createObjectURL(blob);
      const audioEl = $("tts-audio");
      audioEl.src = url;
      audioEl.hidden = false;
      await audioEl.play().catch(() => {});
      $("share-status").textContent = "Spoken with Sign-Speak TTS.";
      return;
    } catch (err) {
      $("share-status").textContent = `Sign-Speak TTS unavailable (${err.message}); using browser voice fallback.`;
    }
  } else {
    $("share-status").textContent = "Demo mode: using browser voice fallback (add Sign-Speak key for /v1/audio/speech).";
  }

  if ("speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = "en-US";
      window.speechSynthesis.speak(utter);
    } catch {}
  }
}

async function generateAvatarRecap() {
  const script = ($("avatar-script-text").textContent || $("draft-textarea").value || "").trim();
  if (!script) return;
  const statusEl = $("avatar-status");

  // If live WebRTC session with SLG is connected, stream straight over data channel!
  if (state.rtcClient && state.rtcAdmitted) {
    const sent = state.rtcClient.renderAvatar(script);
    if (sent) {
      statusEl.textContent = "Streaming live transparent avatar over WebRTC...";
      $("avatar-media-slot").hidden = false;
      return;
    }
  }

  if (!isSignSpeakReady()) {
    const video = $("avatar-video");
    video.src = "./samples/recap_avatar.mp4";
    video.hidden = false;
    $("avatar-canvas").hidden = true;
    $("avatar-media-slot").hidden = false;
    statusEl.textContent = "Showing pre-rendered Sign-Speak slg.3.md sample clip (4.98s). Add an API key in Settings to generate live custom scripts.";
    video.play().catch(() => {});
    return;
  }

  const btn = $("btn-generate-avatar");
  btn.disabled = true;
  statusEl.textContent = "Queuing avatar generation (slg.3.md)...";
  try {
    const job = await api.createGeneration({
      text: script,
      avatar: $("avatar-select").value || "default-female",
      background: $("transparent-toggle").checked ? "transparent" : "solid",
    });
    let current = job;
    for (let i = 0; i < 60 && (current.status === "queued" || current.status === "in_progress"); i++) {
      await new Promise((r) => setTimeout(r, 1500));
      current = await api.getGeneration(job.id);
      statusEl.textContent = `Avatar status: ${current.status}...`;
    }
    if (current.status !== "completed" || !current.output?.url) {
      throw new Error(current.error?.message || `Generation ended with status ${current.status}`);
    }
    const video = $("avatar-video");
    video.src = current.output.url;
    video.hidden = false;
    $("avatar-canvas").hidden = true;
    $("avatar-media-slot").hidden = false;
    statusEl.textContent = "Avatar ready.";
    video.play().catch(() => {});
  } catch (err) {
    statusEl.textContent = `Avatar generation failed: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

async function handleUploadTranslate() {
  const file = $("asl-file-input").files?.[0];
  const statusEl = $("upload-status");
  const prog = $("upload-progress");
  if (!file) {
    statusEl.textContent = "Please choose a signed video clip first.";
    return;
  }
  if (!isSignSpeakReady()) {
    statusEl.textContent = "Add a Sign-Speak API key in Settings (or server .env) to translate real video clips.";
    return;
  }
  const model = $("upload-model").value || "iris.5.glance";
  prog.hidden = false;
  $("btn-upload-translate").disabled = true;
  statusEl.textContent = `Uploading to /v1/files and queuing ${model}...`;
  try {
    const job = await api.uploadAndTranslate(file, model);
    let current = job;
    for (let i = 0; i < 90 && (current.status === "queued" || current.status === "in_progress"); i++) {
      await new Promise((r) => setTimeout(r, 1500));
      current = await api.getTranslation(job.id);
      statusEl.textContent = `Translation status: ${current.status} (${model})...`;
    }
    if (current.status !== "completed") {
      throw new Error(current.error?.message || `Job ended with status ${current.status}`);
    }
    statusEl.textContent = `Completed with ${model}. Review your draft below.`;
    loadDraft({
      text: current.text || "",
      confidence: typeof current.confidence === "number" ? current.confidence : null,
      model: current.model || model,
      segments: current.segments || [],
      srtUrl: current.caption_file?.url || null,
    });
  } catch (err) {
    statusEl.textContent = `Translation failed: ${err.message}`;
  } finally {
    prog.hidden = true;
    $("btn-upload-translate").disabled = false;
  }
}

async function connectRealtime() {
  const statusEl = $("rtc-status");
  if (!isSignSpeakReady()) {
    statusEl.textContent = "Configure SIGN_SPEAK_API_KEY in .env (or session key in Settings) to start WebRTC live signing.";
    return;
  }
  const model = $("rt-model-select").value || "iris.5.glance";
  const continuous = $("continuous-toggle").checked;
  const sad = $("sad-toggle").checked;
  const transparent = $("transparent-toggle").checked;
  $("webrtc-model-badge").textContent = model;
  $("btn-rtc-connect").disabled = true;
  statusEl.textContent = "Minting short-lived client secret...";

  try {
    const sessionResp = await api.mintRealtimeSession({
      model,
      interim_model: model === "iris.5.glimpse" ? "" : "iris.5.glimpse",
      continuous,
      sign_activity_detection: sad,
      autotrigger: sad,
      enable_asr: true,
      enable_slg: true,
      avatar: $("avatar-select").value || "default-female",
      transparent_avatar: transparent,
    });

    const client = new SignSpeakRealtimeClient({
      onStatus: (msg) => { statusEl.textContent = msg; },
      onTransparentAvatarReady: () => {
        $("avatar-video").hidden = true;
        $("avatar-media-slot").hidden = false;
      },
      onOpaqueAvatarStream: (stream) => {
        const video = $("avatar-video");
        video.srcObject = stream;
        video.hidden = false;
        $("avatar-canvas").hidden = true;
        $("avatar-media-slot").hidden = false;
      },
      onEvent: handleRealtimeEvent,
    });
    state.rtcClient = client;

    await client.connect({
      sessionResp,
      cameraVideoEl: $("camera-preview"),
      avatarCanvasEl: $("avatar-canvas"),
      transparentAvatar: transparent,
    });

    $("camera-placeholder").hidden = true;
    $("btn-rtc-hangup").disabled = false;
    setDockState("Waiting slot", "accent");
  } catch (err) {
    statusEl.textContent = `Live session error: ${err.message}`;
    $("btn-rtc-connect").disabled = false;
  }
}

function handleRealtimeEvent(evt) {
  const statusEl = $("rtc-status");
  if (evt.type === "session.waiting") {
    statusEl.textContent = `Waiting room (position ${evt.queue_position ?? "pending"})...`;
  } else if (evt.type === "session.admitted") {
    state.rtcAdmitted = true;
    $("btn-rtc-sign").disabled = false;
    setDockState("Live ready", "ok");
    statusEl.textContent = "Session admitted! Look at the camera to sign (or press Start signing).";
  } else if (evt.type === "sign_activity_detection.activity" || evt.type === "hotsign.activity") {
    const signing = evt.state === "signing";
    $("sad-badge").textContent = signing ? "Gaze detection: SIGNING" : "Gaze detection: Idle";
    if (signing) setDockState("Signing...", "accent");
  } else if (evt.type === "slr.transcript.delta") {
    $("continuous-strip").hidden = false;
    const host = $("continuous-text");
    host.textContent = "";
    const segs = Array.isArray(evt.segments) ? evt.segments : [];
    if (segs.length) {
      for (const s of segs) {
        const cls = s.status === "final" ? "seg-final" : s.status === "finalizing" ? "seg-finalizing" : "seg-tentative";
        host.append(el("span", { class: `seg-tag ${cls}`, text: s.text }), document.createTextNode(" "));
      }
    } else {
      host.textContent = evt.text || "";
    }
  } else if (evt.type === "slr.transcript.done") {
    state.rtcSigning = false;
    $("btn-rtc-sign").textContent = "Start signing";
    loadDraft({
      text: evt.text || "",
      confidence: typeof evt.confidence === "number" ? evt.confidence : null,
      model: evt.model || $("rt-model-select").value,
      segments: evt.segments || [],
    });
    statusEl.textContent = "Draft ready — review and confirm before sharing.";
  } else if (evt.type === "asr.transcript.done" && evt.text) {
    pushTurn({
      id: evt.item_id || `asr_${Date.now()}`,
      timestamp_label: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      speaker: "Room Mic",
      role: "Sign-Speak asr.1",
      channel: "asr",
      thread: "Live Room",
      text: evt.text,
      tone_hint: "Live speech captured via WebRTC.",
    });
  } else if (evt.type === "error") {
    statusEl.textContent = `Realtime error: ${evt.error?.message || evt.message || "unknown error"}`;
  } else if (evt.type === "session.ended") {
    hangupRealtime();
    statusEl.textContent = `Session ended (${evt.reason || "closed"}).`;
  }
}

async function hangupRealtime() {
  if (state.rtcClient) {
    await state.rtcClient.close();
    state.rtcClient = null;
  }
  state.rtcAdmitted = false;
  state.rtcSigning = false;
  $("camera-preview").srcObject = null;
  $("camera-placeholder").hidden = false;
  $("btn-rtc-connect").disabled = false;
  $("btn-rtc-sign").disabled = true;
  $("btn-rtc-sign").textContent = "Start signing";
  $("btn-rtc-hangup").disabled = true;
  $("sad-badge").textContent = "Gaze detection: Idle";
  setDockState("Ready", "accent");
}

function setupTabs() {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  const activate = (tab) => {
    for (const t of tabs) {
      const selected = t === tab;
      t.setAttribute("aria-selected", selected ? "true" : "false");
      t.setAttribute("tabindex", selected ? "0" : "-1");
      const panel = $(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !selected;
    }
  };
  tabs.forEach((tab, idx) => {
    tab.setAttribute("tabindex", idx === 0 ? "0" : "-1");
    tab.addEventListener("click", () => activate(tab));
    tab.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      const next = e.key === "ArrowRight" ? tabs[(idx + 1) % tabs.length] : tabs[(idx - 1 + tabs.length) % tabs.length];
      activate(next);
      next.focus();
    });
  });
}

function setupDialogFallbacks() {
  // Reset returnValue on close per modern-web-guidance
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("close", () => {
      dialog.returnValue = "";
    });
  }
  // Light-dismiss fallback for browsers without <dialog closedby="any">
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog); });
      dialog.addEventListener("pointerup", (e) => { if (pressedOutside && outside(e, dialog)) dialog.close(); });
    }
  }
  // Invoker command fallback for older browsers
  if (!("commandForElement" in HTMLButtonElement.prototype)) {
    const settingsBtn = $("btn-settings");
    settingsBtn?.addEventListener("click", () => $("settings-dialog").showModal());
  }
}

function setupThemeControl() {
  const select = $("theme-select");
  const meta = document.querySelector('meta[name="color-scheme"]');
  let saved = "system";
  try {
    saved = localStorage.getItem("htf_color_scheme") || "system";
  } catch {}
  select.value = saved === "light" || saved === "dark" ? saved : "system";

  select.addEventListener("change", () => {
    const val = select.value;
    if (val === "light" || val === "dark") {
      meta.content = val;
      try { localStorage.setItem("htf_color_scheme", val); } catch {}
    } else {
      meta.content = "light dark";
      try { localStorage.removeItem("htf_color_scheme"); } catch {}
    }
  });
}

function populateSelectors() {
  const models = state.config?.models || [];
  for (const selId of ["rt-model-select", "upload-model"]) {
    const sel = $(selId);
    sel.textContent = "";
    for (const m of models) {
      sel.append(el("option", { value: m.id, text: m.label, selected: m.id === (state.config?.defaultModel || "iris.5.glance") }));
    }
  }
  const avatarSel = $("avatar-select");
  avatarSel.textContent = "";
  for (const a of state.config?.avatars || []) {
    avatarSel.append(el("option", { value: a.id, text: a.label, selected: a.id === (state.config?.defaultAvatar || "default-female") }));
  }
}

function renderDemoAslButtons() {
  const host = $("sample-asl-buttons");
  host.textContent = "";
  (state.scenario?.sample_asl_utterances || []).forEach((u, idx) => {
    host.append(
      el("button", {
        type: "button",
        class: "sample-asl-btn",
        onClick: () =>
          loadDraft({
            text: u.text,
            confidence: u.confidence,
            model: u.model,
            segments: u.segments,
          }),
      }, [
        el("span", { text: `${idx + 1}. ${u.label}` }),
        el("span", { class: `pill ${u.confidence >= 0.85 ? "pill-ok" : "pill-danger"}`, text: u.confidence.toFixed(2) }),
      ])
    );
  });

  const phrases = $("quick-phrase-buttons");
  phrases.textContent = "";
  for (const p of state.scenario?.quick_phrases || []) {
    phrases.append(
      el("button", {
        type: "button",
        class: "reply-chip",
        text: p,
        onClick: () => loadDraft({ text: p, confidence: null, model: "quick-phrase", segments: [] }),
      })
    );
  }
}

async function init() {
  setupTabs();
  setupDialogFallbacks();
  setupThemeControl();

  const [cfg, scenario] = await Promise.all([api.getConfig(), api.getSampleScenario()]);
  state.config = cfg;
  state.scenario = scenario;

  updateServicePills();
  populateSelectors();
  renderDemoAslButtons();
  renderThreadFilters();
  renderTurns();

  // Wire controls
  $("btn-hero-demo").addEventListener("click", loadDemoAndCatchUp);
  $("btn-demo-play").addEventListener("click", toggleReplay);
  $("btn-demo-step").addEventListener("click", () => { stopReplay(); stepReplay(); });
  $("btn-demo-reset").addEventListener("click", resetReplay);
  $("btn-miss").addEventListener("click", () => (state.awaySince ? returnFromAwayBreak() : runRecovery()));
  $("btn-away").addEventListener("click", () => (state.awaySince ? returnFromAwayBreak() : startAwayBreak()));
  $("btn-away-return").addEventListener("click", returnFromAwayBreak);
  $("btn-banner-recover").addEventListener("click", () => runRecovery());
  $("btn-banner-dismiss").addEventListener("click", () => {
    const addressed = state.turns.find((t) => isAddressedToUser(t));
    if (addressed) state.dismissedTurnIds.add(addressed.id);
    $("for-you-banner").hidden = true;
  });

  $("manual-turn-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("manual-text").value.trim();
    if (!text) return;
    const speaker = $("manual-speaker").value.trim() || "Speaker";
    const thread = $("manual-thread").value.trim() || "General";
    $("manual-text").value = "";
    let toneHint = "";
    try {
      const t = await api.tone(text, { question: text.endsWith("?") });
      toneHint = t.note || "";
    } catch {}
    pushTurn({
      id: `manual_${Date.now()}`,
      timestamp_label: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      speaker,
      role: "Live caption",
      channel: "asr",
      thread,
      text,
      tone_hint: toneHint,
    });
  });

  $("btn-simplify-draft").addEventListener("click", simplifyDraft);
  $("btn-clear-draft").addEventListener("click", () => {
    $("draft-textarea").value = "";
    state.draftSegments = [];
    state.draftConfidence = null;
    state.draftSrtUrl = null;
    $("segments-review").hidden = true;
    $("btn-download-srt").hidden = true;
    $("confidence-badge").textContent = "No draft yet";
    $("confidence-badge").className = "pill pill-muted";
    setDockState("Ready", "accent");
  });
  $("btn-speak-card").addEventListener("click", () => shareDraft({ speak: true }));
  $("btn-show-card-only").addEventListener("click", () => shareDraft({ speak: false }));
  $("btn-generate-avatar").addEventListener("click", generateAvatarRecap);
  $("btn-upload-translate").addEventListener("click", handleUploadTranslate);
  $("btn-download-srt").addEventListener("click", () => {
    if (state.draftSrtUrl) window.open(state.draftSrtUrl, "_blank", "noopener,noreferrer");
  });

  $("btn-rtc-connect").addEventListener("click", connectRealtime);
  $("btn-rtc-sign").addEventListener("click", () => {
    if (!state.rtcClient || !state.rtcAdmitted) return;
    if (!state.rtcSigning) {
      state.rtcClient.startSigning();
      state.rtcSigning = true;
      $("btn-rtc-sign").textContent = "Stop signing";
      setDockState("Signing...", "accent");
    } else {
      state.rtcClient.stopSigning();
      state.rtcSigning = false;
      $("btn-rtc-sign").textContent = "Start signing";
    }
  });
  $("btn-rtc-hangup").addEventListener("click", hangupRealtime);

  $("session-key-input").addEventListener("input", (e) => {
    setSessionSignSpeakKey(e.target.value);
    updateServicePills();
  });

  $("btn-check-usage").addEventListener("click", async () => {
    const out = $("usage-output");
    out.hidden = false;
    out.textContent = "Loading /v1/usage...";
    try {
      const data = await api.getUsage();
      out.textContent = JSON.stringify(data, null, 2);
    } catch (err) {
      out.textContent = `Error: ${err.message}`;
    }
  });

  // Global accessible keyboard shortcuts (ignore when typing or inside modal dialogs)
  document.addEventListener("keydown", (e) => {
    if (document.querySelector("dialog[open]")) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "BUTTON") return;
    if (e.code === "Space") {
      e.preventDefault();
      if (state.awaySince) returnFromAwayBreak();
      else runRecovery();
    } else if (["1", "2", "3"].includes(e.key)) {
      const idx = Number(e.key) - 1;
      const sample = state.scenario?.sample_asl_utterances?.[idx];
      if (sample) {
        loadDraft({ text: sample.text, confidence: sample.confidence, model: sample.model, segments: sample.segments });
      }
    }
  });
}

init().catch((err) => {
  console.error(err);
  announce(`Initialization error: ${err.message}`, true);
});
