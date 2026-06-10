"use client";

// Wake + continuous-listen state machine over the always-on Realtime mic.
//   off / asleep / awake.  Awake = listen continuously, accumulate the whole
//   prompt, and send it only after you've genuinely STOPPED speaking for
//   SILENCE_MS. The timer is driven by the Realtime VAD (speech_started /
//   speech_stopped), so long prompts with natural pauses are never cut off.
//
// Wake phrases:  "wake up Jarvis" -> full wake + briefing
//                "hey Jarvis"     -> quick re-wake
// Interrupt:     any speech while Jarvis is talking cancels his speech (barge-in);
//                the full new request is captured, not a partial.
import { useEffect, useRef, useState } from "react";

type Mode = "off" | "asleep" | "awake";

interface VoiceLike {
  listening: boolean; speaking: boolean;
  startListening: () => Promise<void> | void;
  stopListening: () => void; cancelSpeak: () => void;
}
interface JarvisLike { running: boolean; send: (t?: string) => void; }

// With semantic VAD the model decides when you're truly done; this is only a small
// safety buffer after that, so consecutive thoughts merge but it still feels snappy.
const SILENCE_MS = 2_000;            // fallback silence after speech -> Jarvis answers
const GRACE_MS = 18_000;             // after addressing Jarvis, follow-ups skip the wake word
const AWAKE_MS = 30 * 60_000;        // stay awake this long after last activity
const LS_KEY = "jarvis_last_activity";

const FULL_WAKE = /wake up\b.*\bjarvis|jarvis\b.*\bwake up/i;
const HEY_WAKE = /\bhey\s+jarvis\b/i;
const strip = (t: string) => t.replace(/^\s*(hey\s+|ok\s+|yo\s+)?jarvis[\s,.:!-]*/i, "").trim();

const loadLast = () => (typeof window === "undefined" ? 0 : Number(localStorage.getItem(LS_KEY) || 0));
const saveLast = (t: number) => { if (typeof window !== "undefined") localStorage.setItem(LS_KEY, String(t)); };

export function useWakeSession(opts: {
  voice: VoiceLike; jarvis: JarvisLike; wake: () => void; reWake: () => void;
  // When set, the next spoken prompt is routed here (answering Jarvis's question).
  answerRef: { current: ((t: string) => void) | null };
  // True while music/podcast/etc. is playing — forces strict "Jarvis" addressing
  // so the played audio's words aren't captured as input.
  mediaPlaying?: boolean;
}) {
  const { voice, jarvis, wake, reWake, answerRef } = opts;
  const playbackRef = useRef(false);
  // Any audio out of the speakers (Jarvis's TTS or media) = self-hearing risk.
  playbackRef.current = voice.speaking || !!opts.mediaPlaying;
  const [mode, setMode] = useState<Mode>("off");
  const [capturing, setCapturing] = useState(false);
  const [transcript, setTranscript] = useState("");   // live accumulated prompt
  const modeRef = useRef(mode); modeRef.current = mode;
  const lastActivity = useRef(loadLast());
  const buffer = useRef("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const runningRef = useRef(jarvis.running); runningRef.current = jarvis.running;
  const addressedUntil = useRef(0);   // within this window, follow-ups don't need "Jarvis"
  const capturingRef = useRef(false); // are we mid directed-capture?

  function markActivity() { lastActivity.current = Date.now(); saveLast(lastActivity.current); }
  function clearTimer() { if (timer.current) { clearTimeout(timer.current); timer.current = null; } }
  function inConversation() { return answerRef.current != null || Date.now() < addressedUntil.current; }

  // Is this utterance actually meant for Jarvis? (vs. ambient noise / other people /
  // the music or podcast Jarvis is playing through the speakers)
  function isDirected(text: string): boolean {
    const hasName = /\bjarvis\b/i.test(text);
    if (answerRef.current) return true;               // answering Jarvis's question
    if (playbackRef.current) return hasName;          // audio playing -> ONLY explicit "Jarvis"
    if (hasName) return true;                          // explicitly addressed
    // Recent follow-up without re-saying "Jarvis" — require >=2 words so single-word
    // noise ("hi", "stop", "hello") is ignored.
    if (Date.now() < addressedUntil.current && text.trim().split(/\s+/).length >= 2) return true;
    return false;
  }

  function flush() {
    clearTimer(); setCapturing(false); capturingRef.current = false;
    const prompt = (strip(buffer.current) || buffer.current).trim();
    buffer.current = ""; setTranscript("");
    if (!prompt) return;
    markActivity();
    const ans = answerRef.current;
    if (ans) { answerRef.current = null; ans(prompt); return; } // replying to a question
    jarvis.send(prompt);                                        // concurrent task — no queue
  }
  function scheduleFlush() { clearTimer(); timer.current = setTimeout(flush, SILENCE_MS); }

  // --- handlers wired to the Realtime mic ---
  function onSpeechStart() {
    if (modeRef.current !== "awake" || !inConversation()) return; // ignore noise when idle
    clearTimer();                              // you're talking -> hold off answering
    if (voice.speaking) voice.cancelSpeak();   // barge-in only during an active conversation
    markActivity();
  }
  function onSpeechStop() {
    if (modeRef.current !== "awake") return;
    if (capturingRef.current) scheduleFlush(); // only count down if we captured directed speech
  }
  function onUtterance(t?: string) {
    const text = (t || "").trim();
    if (!text) return;
    if (modeRef.current !== "awake") {
      if (FULL_WAKE.test(text)) { wake(); setMode("awake"); markActivity(); }
      else if (HEY_WAKE.test(text)) { reWake(); setMode("awake"); markActivity(); }
      return;
    }
    if (!isDirected(text)) return;             // not meant for Jarvis -> ignore
    if (voice.speaking) voice.cancelSpeak();   // barge-in on directed speech
    addressedUntil.current = Date.now() + GRACE_MS;
    capturingRef.current = true;
    buffer.current = `${buffer.current} ${text}`.trim();
    setTranscript(buffer.current);
    setCapturing(true);
    markActivity();
    scheduleFlush();
  }

  // Sleep after AWAKE_MS of inactivity — never while a run is in progress.
  useEffect(() => {
    if (mode !== "awake") return;
    const id = setInterval(() => {
      if (runningRef.current) { markActivity(); return; }
      if (Date.now() - lastActivity.current > AWAKE_MS) setMode("asleep");
    }, 5000);
    return () => clearInterval(id);
  }, [mode]);

  async function startSession() {
    await voice.startListening();
    const stillAwake = lastActivity.current > 0 && Date.now() - lastActivity.current < AWAKE_MS;
    setMode(stillAwake ? "awake" : "asleep");
  }
  function stopSession() {
    voice.stopListening(); clearTimer(); buffer.current = ""; setTranscript("");
    setCapturing(false); setMode("off");
  }
  async function forceWake() {
    if (!voice.listening) await voice.startListening();
    wake(); setMode("awake"); markActivity();
  }

  return { mode, capturing, transcript, onUtterance, onSpeechStart, onSpeechStop,
           startSession, stopSession, forceWake };
}
