"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRealtimeVoice } from "./useRealtimeVoice";
import { useJarvis, LABEL, Ev, Agent } from "./useJarvis";
import { useWakeSession } from "./useWakeSession";
import { HudStage, AgentNode } from "./HudStage";
import { FloatingPanel } from "./FloatingPanel";
import { TerminalWindow } from "./TerminalWindow";
import { HistoryPanel } from "./HistoryPanel";
import { InputModal } from "./InputModal";
import { DiffView } from "./DiffView";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";
type Briefing = { greeting: string; speech: string; items: { source: string; title: string; url: string; subtitle: string }[] };

export default function Page() {
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const utterRef = useRef<(t?: string) => void>(() => {});
  const startRef = useRef<() => void>(() => {});
  const stopRef = useRef<() => void>(() => {});
  const voice = useRealtimeVoice({
    onFinalTranscript: (t) => utterRef.current(t),
    onSpeechStart: () => startRef.current(),
    onSpeechStop: () => stopRef.current(),
  });
  const j = useJarvis({
    onOrchestratorText: (t) => voice.speak(t),
    onQueued: () => voice.speak("Noted — I'll get to that right after the current task."),
  });

  async function wake() {
    try {
      const r = await fetch(`${API}/api/wake`);
      const d: Briefing = await r.json();
      setBriefing(d);
      j.openPanel("briefing");
      voice.speak(d.speech);
    } catch { /* ignore */ }
  }

  function reWake() {
    voice.speak("Welcome back, Sir. What would you like to do in this session?");
  }
  const answerRef = useRef<((t: string) => void) | null>(null);
  const session = useWakeSession({ voice, jarvis: j, wake, reWake, answerRef, mediaPlaying: !!j.media });
  utterRef.current = session.onUtterance;
  startRef.current = session.onSpeechStart;
  stopRef.current = session.onSpeechStop;

  // When Jarvis asks a question: read it aloud and route the next spoken reply to it.
  useEffect(() => {
    if (j.question) {
      voice.speak(j.question.text);
      answerRef.current = (t) => j.answerQuestion(t);
    } else {
      answerRef.current = null;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [j.question]);

  const nodes: AgentNode[] = j.agents.map((a) => ({
    agent: a.agent, name: a.name, status: a.status, latest: latestOf(a),
  }));

  function panelBody(target: string) {
    if (target === "plan") return <pre>{j.planText || "No plan yet."}</pre>;
    if (target === "briefing") {
      if (!briefing) return <div className="ftag">No briefing.</div>;
      return (
        <div className="briefing">
          <div className="briefing-greet">{briefing.greeting}</div>
          {briefing.items.map((it, i) => (
            <a key={i} className="briefing-item" href={it.url} target="_blank" rel="noreferrer">
              <div className="bsrc">{it.source}</div>
              <div className="btitle">{it.title}</div>
              <div className="bsub">{it.subtitle}</div>
            </a>
          ))}
        </div>
      );
    }
    if (target === "files") {
      const files = j.agents.flatMap((a) => a.events).filter((e) => e.tool === "write_file" || e.tool === "read_file");
      return files.length ? files.map((e, i) => <FeedItem key={i} ev={e} />) : <div className="ftag">No file activity yet.</div>;
    }
    if (target === "all" || target === "agents") {
      if (!j.agents.length) return <div className="ftag">No agent activity yet.</div>;
      return j.agents.map((a) => (
        <div key={a.agent} style={{ marginBottom: 10 }}>
          <div className="ftag">{a.name} · {a.status}</div>
          {a.events.map((e, i) => <FeedItem key={i} ev={e} />)}
        </div>
      ));
    }
    const ag = j.agents.find((a) => a.agent === target);
    if (ag) return ag.events.length ? ag.events.map((e, i) => <FeedItem key={i} ev={e} />) : <div className="ftag">No activity yet.</div>;
    return <div className="ftag">Nothing to show for “{target}”.</div>;
  }

  return (
    <div className="hud-root">
      <div className="hud-top">
        <div>
          <div className="hud-title">JARVIS</div>
          <div className="conv-name">
            {j.convTitle}
            {j.summary && <span className="cost-badge"> · ${j.summary.total_cost_usd.toFixed(4)}</span>}
          </div>
        </div>
        <div className="hud-actions">
          {j.running && (
            <button className="toggle" onClick={() => j.stop()} title="Stop the current task">■ Stop task</button>
          )}
          <Link className="toggle" href="/chat">💬 Chat</Link>
          <Link className="toggle" href="/runs">📊 Runs</Link>
          <Link className="toggle" href="/settings">⚙</Link>
          <button className="toggle" onClick={() => session.forceWake()} title="Wake up Jarvis">☀ Wake</button>
          <button className="toggle" disabled={j.running} onClick={() => j.newConversation()}>+ New</button>
          <button className="toggle" disabled={j.running}
            onClick={() => j.send("Run a full security review of the workspace.", "security")}>🛡 Security</button>
          <button className={`toggle ${voice.ttsEnabled ? "on" : ""}`}
            onClick={() => { voice.cancelSpeak(); voice.setTtsEnabled(!voice.ttsEnabled); }}>
            {voice.ttsEnabled ? "🔊 Voice" : "🔇 Muted"}
          </button>
        </div>
      </div>

      <div className="hud-main">
        <div className="stage-wrap">
          <HudStage running={j.running} speaking={voice.speaking} mode={session.mode} agents={nodes}
            selected={j.selected} onSelect={(a) => j.openPanel(a)} />

          {session.mode === "awake" && (session.transcript || voice.interim) && (
            <div className="live-prompt">
              <div className="lp-label">● hearing you</div>
              <div className="lp-text">
                {session.transcript}{" "}
                <span className="lp-interim">{voice.interim}</span>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="composer voice-only">
        {voice.error && <div className="voice-err">Voice error: {voice.error}</div>}
        {!voice.listening ? (
          <button className="activate" onClick={() => session.startSession()}>
            ⏻ Activate Jarvis · always-on voice
          </button>
        ) : (
          <div className={`voice-bar ${session.mode}`}>
            <span className="dot" />
            <span className="vstate">
              {session.mode === "awake"
                ? (session.capturing ? "Listening… pause when you’re done" : "Awake — speak your request")
                : "Asleep — say “wake up Jarvis”"}
            </span>
            {voice.interim && <span className="vinterim">{voice.interim}</span>}
            <span className="cost-note">● Realtime billing active</span>
            <button className="stop-session" onClick={() => session.stopSession()}>■ Stop</button>
          </div>
        )}
      </div>

      {j.approval && (
        <div className="modal-bg"><div className="modal">
          <h2>Approval required</h2>
          <div className="reason">{j.approval.tool} — {j.approval.reason}</div>
          {j.approval.diff
            ? <DiffView diff={j.approval.diff} />
            : <pre>{JSON.stringify(j.approval.args, null, 2)}</pre>}
          <div className="row">
            <button className="btn-reject" onClick={() => j.decide("rejected")}>Reject</button>
            <button className="btn-approve" onClick={() => j.decide("approved")}>Approve</button>
          </div>
        </div></div>
      )}

      {j.question && (
        <div className="modal-bg"><div className="modal">
          <h2>Jarvis is asking</h2>
          <div className="reason">{j.question.text}</div>
          <div className="reply-listen">
            <span className="dot" /> Reply out loud — I’m listening
            {voice.interim && <em> · {voice.interim}</em>}
          </div>
          <div className="row">
            <button className="btn-reject" onClick={() => j.answerQuestion("(skip)")}>Dismiss</button>
          </div>
        </div></div>
      )}

      {j.panels.map((p, i) => (
        <FloatingPanel key={p.id} offset={i}
          title={p.target === "history" ? "CHAT HISTORY" : `${(LABEL[p.target] || p.target).toUpperCase()} · live`}
          onClose={() => j.closePanel(p.id)}>
          {p.target === "history"
            ? <HistoryPanel activeIds={j.activeConvIds} currentId={j.convIdRef.current}
                onSwitch={(id, title) => { j.loadConversation(id, title); j.closePanel(p.id); }} />
            : panelBody(p.target)}
        </FloatingPanel>
      ))}

      {j.inputReq && <InputModal req={j.inputReq} onProvide={j.provideInput} onDecline={j.declineInput} />}

      {j.terminals.map((t, i) => (
        <TerminalWindow key={t.id} t={t} offset={i} onClose={() => j.closeTerminal(t.id)} />
      ))}

      {j.media && (
        <FloatingPanel title={`♪ ${j.media.query}`} offset={j.panels.length} onClose={() => j.setMedia(null)}>
          {j.media.videoId ? (
            <iframe className="yt" width="320" height="180" frameBorder={0}
              allow="autoplay; encrypted-media" allowFullScreen
              src={`https://www.youtube.com/embed/${j.media.videoId}?autoplay=1`} />
          ) : (
            <div className="ftag">Couldn’t resolve a video — open the search instead:</div>
          )}
          <a className="yt-link" target="_blank" rel="noreferrer"
            href={`https://www.youtube.com/results?search_query=${encodeURIComponent(j.media.query)}`}>Open in YouTube ↗</a>
        </FloatingPanel>
      )}
    </div>
  );
}

function latestOf(a: Agent): string {
  const e = a.events[a.events.length - 1];
  if (!e) return a.status === "active" ? "starting…" : "";
  if (e.type === "tool_call") return `${e.tool}…`;
  if (e.type === "tool_result") return `${e.tool} ✓`;
  if (e.type === "assistant_text") return (e.text || "").slice(0, 36);
  if (e.type === "tool_denied" || e.type === "tool_rejected") return "blocked";
  return "";
}

function FeedItem({ ev }: { ev: Ev }) {
  if (ev.type === "assistant_text") return <div className="feed-item"><div className="ftag">says</div><pre>{ev.text}</pre></div>;
  if (ev.type === "tool_call") return <div className="feed-item tool"><div className="ftag">{ev.tool}</div><pre>{JSON.stringify(ev.args, null, 2)}</pre></div>;
  if (ev.type === "tool_result") return <div className="feed-item result"><div className="ftag">{ev.tool} ✓</div><pre>{ev.summary}</pre></div>;
  if (ev.type === "tool_denied" || ev.type === "tool_rejected") return <div className="feed-item blocked"><div className="ftag">blocked</div><pre>{ev.reason || ev.tool}</pre></div>;
  return null;
}
