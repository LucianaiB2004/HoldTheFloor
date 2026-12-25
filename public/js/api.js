/**
 * HoldTheFloor REST API client.
 * Keeps optional judge-provided session key strictly in memory (never localStorage/disk).
 */

let sessionSignSpeakKey = "";

export function setSessionSignSpeakKey(key) {
  sessionSignSpeakKey = (key || "").trim();
}

export function hasSessionSignSpeakKey() {
  return Boolean(sessionSignSpeakKey);
}

function buildHeaders(extra = {}) {
  const headers = { ...extra };
  if (sessionSignSpeakKey) {
    headers["X-Session-Sign-Speak-Key"] = sessionSignSpeakKey;
  }
  return headers;
}

async function requestJson(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: buildHeaders(options.headers),
  });
  let data = null;
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await res.json();
  } else {
    const text = await res.text();
    data = { message: text };
  }
  if (!res.ok) {
    const err = new Error(data?.message || `HTTP ${res.status}`);
    err.status = res.status;
    err.code = data?.error || "request_failed";
    throw err;
  }
  return data;
}

export const api = {
  getConfig: () => requestJson("/api/config"),
  getSampleScenario: () => requestJson("/api/sample-scenario"),
  getUsage: () => requestJson("/api/usage"),

  recover: (payload) =>
    requestJson("/api/recovery", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  simplify: (text) =>
    requestJson("/api/simplify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),

  tone: (text, signals) =>
    requestJson("/api/tone", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, signals }),
    }),

  mintRealtimeSession: (payload) =>
    requestJson("/api/realtime/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  uploadAndTranslate: async (file, model) => {
    const fd = new FormData();
    fd.append("file", file, file.name);
    const res = await fetch(`/api/sign/upload-and-translate?model=${encodeURIComponent(model)}`, {
      method: "POST",
      headers: buildHeaders(),
      body: fd,
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data?.message || `Upload failed (HTTP ${res.status})`);
    }
    return data;
  },

  getTranslation: (id) => requestJson(`/api/sign/translations/${encodeURIComponent(id)}`),

  createGeneration: (payload) =>
    requestJson("/api/sign/generations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getGeneration: (id) => requestJson(`/api/sign/generations/${encodeURIComponent(id)}`),

  submitFeedback: (payload) =>
    requestJson("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  synthesizeSpeech: async (input, voice = "default-female") => {
    const res = await fetch("/api/audio/speech", {
      method: "POST",
      headers: buildHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ input, voice }),
    });
    if (!res.ok) {
      let msg = `TTS HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j?.message) msg = j.message;
      } catch {}
      throw new Error(msg);
    }
    return await res.blob();
  },
};
