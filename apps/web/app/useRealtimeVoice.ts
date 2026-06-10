"use client";

/**
 * Voice via OpenAI Realtime (live STT over WebRTC) + ElevenLabs TTS (via backend).
 * Claude stays the brain: we only turn speech -> text, hand text to the
 * orchestrator, then voice its reply. Same return shape as the old useVoice hook.
 *
 * LIVE-TUNING NOTE: the OpenAI Realtime event names and SDP endpoint have changed
 * across versions. The two lines most likely to need adjustment against current
 * docs are marked  // ⚠️ verify.  Everything else is standard WebRTC.
 */
import { useCallback, useEffect, useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";
// GA SDP-exchange endpoint (beta /v1/realtime?model=… was retired 2026-05-12).
const REALTIME_CALLS = "https://api.openai.com/v1/realtime/calls";

export function useRealtimeVoice(opts: {
  onFinalTranscript?: (t: string) => void;
  onSpeechStart?: () => void;
  onSpeechStop?: () => void;
}) {
  const [supported, setSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [ttsEnabled, setTtsEnabled] = useState(true);
  const [speaking, setSpeaking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pcRef = useRef<RTCPeerConnection | null>(null);
  const micRef = useRef<MediaStream | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const finalRef = useRef("");
  const onFinalRef = useRef(opts.onFinalTranscript);
  const onStartRef = useRef(opts.onSpeechStart);
  const onStopRef = useRef(opts.onSpeechStop);
  onFinalRef.current = opts.onFinalTranscript;
  onStartRef.current = opts.onSpeechStart;
  onStopRef.current = opts.onSpeechStop;

  useEffect(() => {
    setSupported(
      typeof window !== "undefined" &&
        typeof RTCPeerConnection !== "undefined" &&
        !!navigator.mediaDevices?.getUserMedia
    );
    audioRef.current = typeof Audio !== "undefined" ? new Audio() : null;
  }, []);

  const ttsQueue = useRef<string[]>([]);
  const playingRef = useRef(false);
  const lastSpokenRef = useRef("");

  const cancelSpeak = useCallback(() => {
    ttsQueue.current = [];
    playingRef.current = false;
    const a = audioRef.current;
    if (a) { a.onended = null; a.pause(); a.src = ""; }
    setSpeaking(false);
  }, []);

  const stopListening = useCallback(() => {
    pcRef.current?.close();
    pcRef.current = null;
    micRef.current?.getTracks().forEach((t) => t.stop());
    micRef.current = null;
    setListening(false);
    setInterim("");
  }, []);

  const startListening = useCallback(async () => {
    if (listening) return;
    setError(null);
    cancelSpeak(); // barge-in
    finalRef.current = "";
    try {
      // 1. mint ephemeral token from our backend (real key stays server-side)
      const tokRes = await fetch(`${API}/api/realtime/token`, { method: "POST" });
      const session = await tokRes.json();
      if (session.error) throw new Error(session.error);
      // GA returns the token at top-level `value`; keep a fallback for older shapes.
      const ephemeral = session?.value || session?.client_secret?.value;
      if (!ephemeral) throw new Error("No ephemeral token returned.");

      // 2. mic + peer connection — enable echo cancellation / noise suppression so
      // the mic doesn't pick up speaker audio (music, podcast, Jarvis's own voice).
      const mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      micRef.current = mic;
      const pc = new RTCPeerConnection();
      pcRef.current = pc;
      mic.getTracks().forEach((t) => pc.addTrack(t, mic));

      // 3. data channel carries transcription events
      const dc = pc.createDataChannel("oai-events");
      dc.onmessage = (e) => {
        let msg: any;
        try {
          msg = JSON.parse(e.data);
        } catch {
          return;
        }
        const type: string = msg.type || "";
        // VAD: brackets each spoken utterance — drives the "stopped speaking" timer.
        if (type.endsWith("input_audio_buffer.speech_started")) {
          setInterim("");
          onStartRef.current?.();
        } else if (type.endsWith("input_audio_buffer.speech_stopped")) {
          onStopRef.current?.();
        } else if (type.endsWith("input_audio_transcription.delta")) {
          setInterim((prev) => prev + (msg.delta || ""));
        } else if (type.endsWith("input_audio_transcription.completed")) {
          const text = (msg.transcript || finalRef.current).trim();
          finalRef.current = "";
          setInterim("");
          if (text) onFinalRef.current?.(text);
        }
      };

      // 4. SDP offer/answer with OpenAI
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      // Model is bound to the ephemeral token, so no ?model= query param.
      const sdpRes = await fetch(REALTIME_CALLS, {
        method: "POST",
        body: offer.sdp,
        headers: { Authorization: `Bearer ${ephemeral}`, "Content-Type": "application/sdp" },
      });
      const answer = { type: "answer" as const, sdp: await sdpRes.text() };
      await pc.setRemoteDescription(answer);
      setListening(true);
    } catch (err: any) {
      setError(err?.message || "voice failed");
      stopListening();
    }
  }, [listening, cancelSpeak, stopListening]);

  // Play queued utterances ONE AT A TIME so replies never overlap/mix.
  const drainQueue = useCallback(async () => {
    if (playingRef.current) return;
    playingRef.current = true;
    setSpeaking(true);
    while (ttsQueue.current.length) {
      const text = ttsQueue.current.shift()!;
      try {
        const res = await fetch(`${API}/api/tts`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text }),
        });
        const ctype = res.headers.get("Content-Type") || "";
        if (!res.ok || ctype.includes("application/json")) {
          const detail = ctype.includes("json") ? (await res.json()).error : await res.text();
          console.error("[tts]", detail); setError("TTS: " + detail);
          continue;
        }
        const blob = await res.blob();
        const a = audioRef.current;
        if (!a) continue;
        a.src = URL.createObjectURL(blob);
        await new Promise<void>((resolve) => {
          a.onended = () => resolve();
          a.onerror = () => resolve();
          a.play().catch(() => {
            setError("Audio playback blocked — click anywhere, then try again.");
            resolve();
          });
        });
        if (!playingRef.current) break; // cancelled mid-play
      } catch (e: any) {
        console.error("[tts] fetch failed", e); setError("TTS failed: " + (e?.message || e));
      }
    }
    playingRef.current = false;
    setSpeaking(false);
  }, []);

  const speak = useCallback((text: string) => {
    if (!ttsEnabled || !text?.trim()) return;
    const clean = text.trim();
    if (clean === lastSpokenRef.current) return; // skip immediate duplicate
    lastSpokenRef.current = clean;
    ttsQueue.current.push(clean);
    drainQueue();
  }, [ttsEnabled, drainQueue]);

  return {
    supported,
    listening,
    interim,
    speaking,
    error,
    startListening,
    stopListening,
    speak,
    cancelSpeak,
    ttsEnabled,
    setTtsEnabled,
  };
}
