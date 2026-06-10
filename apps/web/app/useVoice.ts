"use client";

/**
 * MVP 2 — voice. Browser-native Web Speech API:
 *   - STT via SpeechRecognition (push-to-talk, live interim transcript)
 *   - TTS via speechSynthesis (spoken responses)
 *
 * No API keys, no backend. To upgrade later (Whisper/Deepgram/ElevenLabs),
 * replace the bodies of startListening/speak with calls to a backend endpoint —
 * the rest of the app talks only to this hook.
 */
import { useCallback, useEffect, useRef, useState } from "react";

// Minimal ambient typing — TS has no built-in SpeechRecognition types.
type SpeechRecognition = any;

function getRecognitionCtor(): (new () => SpeechRecognition) | null {
  if (typeof window === "undefined") return null;
  const w = window as any;
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

export function useVoice(opts: { lang?: string; onFinalTranscript?: (t: string) => void }) {
  const lang = opts.lang || "en-US";
  const [supported, setSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [ttsEnabled, setTtsEnabled] = useState(true);

  const recogRef = useRef<SpeechRecognition | null>(null);
  const finalRef = useRef("");
  // Keep the latest callback so the recognition handlers never go stale.
  const onFinalRef = useRef(opts.onFinalTranscript);
  onFinalRef.current = opts.onFinalTranscript;

  useEffect(() => {
    const Ctor = getRecognitionCtor();
    setSupported(!!Ctor && typeof window !== "undefined" && "speechSynthesis" in window);
    if (!Ctor) return;

    const recog: SpeechRecognition = new Ctor();
    recog.lang = lang;
    recog.interimResults = true;
    recog.continuous = false;

    recog.onresult = (e: any) => {
      let interimText = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const chunk = e.results[i][0].transcript;
        if (e.results[i].isFinal) finalRef.current += chunk;
        else interimText += chunk;
      }
      setInterim(interimText);
    };

    recog.onend = () => {
      setListening(false);
      setInterim("");
      const text = finalRef.current.trim();
      finalRef.current = "";
      if (text) onFinalRef.current?.(text);
    };

    recog.onerror = () => {
      setListening(false);
      setInterim("");
    };

    recogRef.current = recog;
    return () => {
      try {
        recog.abort();
      } catch {
        /* ignore */
      }
    };
  }, [lang]);

  const cancelSpeak = useCallback(() => {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, []);

  const startListening = useCallback(() => {
    const recog = recogRef.current;
    if (!recog || listening) return;
    cancelSpeak(); // barge-in: stop Jarvis talking when you start
    finalRef.current = "";
    setInterim("");
    try {
      recog.start();
      setListening(true);
    } catch {
      /* start() throws if already running — ignore */
    }
  }, [listening, cancelSpeak]);

  const stopListening = useCallback(() => {
    recogRef.current?.stop();
  }, []);

  const speak = useCallback(
    (text: string) => {
      if (!ttsEnabled || typeof window === "undefined" || !("speechSynthesis" in window)) return;
      const clean = text?.trim();
      if (!clean) return;
      const u = new SpeechSynthesisUtterance(clean);
      u.lang = lang;
      u.rate = 1.0;
      window.speechSynthesis.speak(u); // queues in order across streamed turns
    },
    [ttsEnabled, lang]
  );

  return {
    supported,
    listening,
    interim,
    startListening,
    stopListening,
    speak,
    cancelSpeak,
    ttsEnabled,
    setTtsEnabled,
  };
}
