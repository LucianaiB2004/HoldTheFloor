/**
 * Sign-Speak /v1/realtime/calls WebRTC client.
 *
 * Implements the exact contract documented at https://docs.sign-speak.com/guides/realtime:
 * - Backend mints short-lived client secret (s8k_cs_...) via POST /api/realtime/session
 * - Offer media order: audio section FIRST, video section SECOND
 * - Trickle ICE via PATCH (application/trickle-ice-sdpfrag)
 * - Data channel named "sign-speak-events" carrying JSON events
 * - Supports slr-continuous (tentative / finalizing / final segments),
 *   sign-activity-detection (gaze-filtered auto-trigger), asr.1, and transparent slg avatar
 * - Packed RGB+Alpha canvas compositor (top half = RGB, bottom half = alpha grayscale)
 */

const SIGN_SPEAK_API_ORIGIN = "https://api.sign-speak.com";

export class SignSpeakRealtimeClient {
  constructor(callbacks = {}) {
    this.cb = callbacks;
    this.pc = null;
    this.dc = null;
    this.media = null;
    this.callUrl = null;
    this.clientSecret = null;
    this.pendingCandidates = [];
    this.rafId = null;
    this.hiddenVideo = null;
    this.scratchCanvas = null;
  }

  async connect({ sessionResp, cameraVideoEl, avatarCanvasEl, transparentAvatar = true }) {
    const secret = sessionResp?.client_secret?.value;
    const iceServers = Array.isArray(sessionResp?.ice_servers) ? sessionResp.ice_servers : [];
    if (!secret) throw new Error("Missing client_secret.value from server.");
    this.clientSecret = secret;

    this.pc = new RTCPeerConnection({ iceServers });
    this.dc = this.pc.createDataChannel("sign-speak-events");
    this.dc.onopen = () => this.cb.onStatus?.("Data channel open — waiting for admission...");
    this.dc.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        this.cb.onEvent?.(msg);
      } catch {}
    };

    // Audio FIRST, then video (strict Sign-Speak WebRTC ordering requirement).
    try {
      this.media = await navigator.mediaDevices.getUserMedia({ audio: true, video: true });
    } catch {
      // Fallback: video-only camera if microphone denied
      this.media = await navigator.mediaDevices.getUserMedia({ audio: false, video: true });
      this.pc.addTransceiver("audio");
    }

    const audioTracks = this.media.getAudioTracks();
    const videoTracks = this.media.getVideoTracks();
    if (audioTracks.length === 0) {
      this.pc.addTransceiver("audio");
    } else {
      for (const t of audioTracks) this.pc.addTrack(t, this.media);
    }
    for (const t of videoTracks) this.pc.addTrack(t, this.media);

    if (cameraVideoEl) {
      cameraVideoEl.srcObject = this.media;
    }

    // Incoming SLG avatar video track
    this.pc.ontrack = (evt) => {
      if (evt.track.kind !== "video" || !avatarCanvasEl) return;
      const stream = evt.streams?.[0] || new MediaStream([evt.track]);
      if (transparentAvatar) {
        this._startAlphaCompositor(stream, avatarCanvasEl);
      } else {
        this.cb.onOpaqueAvatarStream?.(stream);
      }
    };

    this.pendingCandidates = [];
    this.callUrl = null;
    this.pc.onicecandidate = ({ candidate }) => {
      this.pendingCandidates.push(candidate);
      if (this.callUrl) this._trickle();
    };

    await this.pc.setLocalDescription(await this.pc.createOffer());

    const res = await fetch(`${SIGN_SPEAK_API_ORIGIN}/v1/realtime/calls`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.clientSecret}`,
        "Content-Type": "application/sdp",
      },
      body: this.pc.localDescription.sdp,
    });

    if (res.status !== 201) {
      const errText = await res.text();
      throw new Error(`WebRTC call rejected (${res.status}): ${errText.slice(0, 220)}`);
    }

    const location = res.headers.get("Location");
    this.callUrl = location ? new URL(location, SIGN_SPEAK_API_ORIGIN).toString() : null;
    await this.pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
    this._trickle();
  }

  _trickle() {
    if (!this.callUrl || !this.pendingCandidates.length) return;
    const byMid = new Map();
    let done = false;
    for (const c of this.pendingCandidates.splice(0)) {
      if (!c || !c.candidate) {
        done = true;
        continue;
      }
      if (!byMid.has(c.sdpMid)) byMid.set(c.sdpMid, []);
      byMid.get(c.sdpMid).push(`a=${c.candidate}`);
    }
    const lines = [];
    for (const [mid, candidates] of byMid) {
      const kind = this.pc?.getTransceivers().find((t) => t.mid === mid)?.receiver?.track?.kind || "audio";
      lines.push(`m=${kind} 9 UDP/TLS/RTP/SAVPF 0`, `a=mid:${mid}`, ...candidates);
    }
    if (done) lines.push("a=end-of-candidates");
    if (!lines.length) return;

    fetch(this.callUrl, {
      method: "PATCH",
      headers: {
        Authorization: `Bearer ${this.clientSecret}`,
        "Content-Type": "application/trickle-ice-sdpfrag",
      },
      body: lines.join("\r\n") + "\r\n",
    }).catch(() => {});
  }

  _startAlphaCompositor(stream, targetCanvas) {
    // Sign-Speak packs transparent WebRTC SLG video as double-height:
    // Top half = unmixed RGB, bottom half = alpha grayscale (R=G=B=round(255*alpha)).
    if (this.rafId) cancelAnimationFrame(this.rafId);
    const v = document.createElement("video");
    v.srcObject = stream;
    v.muted = true;
    v.playsInline = true;
    v.play().catch(() => {});
    this.hiddenVideo = v;
    this.scratchCanvas = document.createElement("canvas");
    const scratchCtx = this.scratchCanvas.getContext("2d", { willReadFrequently: true });
    const outCtx = targetCanvas.getContext("2d");

    const draw = () => {
      if (!this.hiddenVideo) return;
      const vw = v.videoWidth;
      const vh = v.videoHeight;
      if (vw > 0 && vh >= 4) {
        const halfH = Math.floor(vh / 2);
        if (this.scratchCanvas.width !== vw || this.scratchCanvas.height !== vh) {
          this.scratchCanvas.width = vw;
          this.scratchCanvas.height = vh;
          targetCanvas.width = vw;
          targetCanvas.height = halfH;
        }
        scratchCtx.drawImage(v, 0, 0, vw, vh);
        const rgbFrame = scratchCtx.getImageData(0, 0, vw, halfH);
        const alphaFrame = scratchCtx.getImageData(0, halfH, vw, halfH);
        const out = rgbFrame.data;
        const alpha = alphaFrame.data;
        for (let i = 0; i < out.length; i += 4) {
          out[i + 3] = alpha[i];
        }
        outCtx.putImageData(rgbFrame, 0, 0);
        targetCanvas.hidden = false;
        this.cb.onTransparentAvatarReady?.();
      }
      this.rafId = requestAnimationFrame(draw);
    };
    this.rafId = requestAnimationFrame(draw);
  }

  sendEvent(payload) {
    if (!this.dc || this.dc.readyState !== "open") return false;
    this.dc.send(JSON.stringify({ event_id: crypto.randomUUID(), ...payload }));
    return true;
  }

  startSigning() {
    return this.sendEvent({ type: "slr.start" });
  }

  stopSigning() {
    return this.sendEvent({ type: "slr.stop" });
  }

  renderAvatar(text) {
    const clean = (text || "").trim().slice(0, 10000);
    if (!clean) return false;
    return this.sendEvent({ type: "slg.render", text: clean });
  }

  async close() {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.hiddenVideo = null;
    if (this.callUrl && this.clientSecret) {
      try {
        await fetch(this.callUrl, {
          method: "DELETE",
          headers: { Authorization: `Bearer ${this.clientSecret}` },
        });
      } catch {}
    }
    try { this.dc?.close(); } catch {}
    try { this.pc?.close(); } catch {}
    this.media?.getTracks().forEach((t) => t.stop());
    this.dc = null;
    this.pc = null;
    this.media = null;
    this.callUrl = null;
    this.clientSecret = null;
  }
}
