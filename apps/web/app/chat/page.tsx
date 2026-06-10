"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useJarvis, LABEL, Ev } from "../useJarvis";
import { InputModal } from "../InputModal";
import { DiffView } from "../DiffView";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";
type Conv = { id: string; title: string; project: string; status: string; updated_at: number };
type TLItem = { role: string; content: string; created_at: number; agent_type: string };

export default function ChatPage() {
  const [input, setInput] = useState("");
  const [convs, setConvs] = useState<Conv[]>([]);
  const [timeline, setTimeline] = useState<TLItem[]>([]); // loaded history of the open session
  const j = useJarvis(); // no voice in chat mode
  const bottomRef = useRef<HTMLDivElement | null>(null);

  async function loadList() {
    try { const r = await fetch(`${API}/api/conversations`); setConvs((await r.json()).conversations || []); }
    catch { /* ignore */ }
  }
  useEffect(() => { loadList(); }, []);
  useEffect(() => { if (!j.running) loadList(); }, [j.running]);
  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: "smooth" }); }, [j.log, timeline]);

  function submit() {
    const v = input.trim();
    if (!v || j.running) return;
    setInput("");
    j.send(v);
  }

  async function openConv(c: Conv) {
    j.loadConversation(c.id, c.title);          // make it active + clear live log
    try {
      const r = await fetch(`${API}/api/conversations/${c.id}/timeline`);
      setTimeline((await r.json()).timeline || []); // full team chat (Jarvis + all agents)
    } catch { setTimeline([]); }
  }

  return (
    <div className="chat-root">
      <aside className="chat-side">
        <div className="chat-side-head">
          <Link className="toggle" href="/">⌂ HUD</Link>
          <Link className="toggle" href="/runs">📊 Runs</Link>
          <Link className="toggle" href="/settings">⚙</Link>
          <button className="toggle" onClick={() => { j.newConversation(); setTimeline([]); }}>+ New</button>
        </div>
        <div className="chat-side-list">
          {convs.map((c) => (
            <button key={c.id} className="conv-row" onClick={() => openConv(c)}>
              <div className="conv-row-title">{c.title || "Untitled"}</div>
              <div className="conv-row-meta">{c.status}</div>
            </button>
          ))}
          {convs.length === 0 && <div className="ftag" style={{ padding: 12 }}>No conversations yet.</div>}
        </div>
      </aside>

      <main className="chat-main">
        <div className="chat-top">
          <strong>{j.convTitle}</strong>
          <span className="ftag">text mode · no voice</span>
        </div>

        <div className="chat-log">
          {timeline.length === 0 && j.log.length === 0 && <div className="ftag" style={{ padding: 20 }}>Start chatting — or pick a session on the left to see the full team conversation.</div>}
          {timeline.map((t, i) => <TimelineMsg key={"t" + i} item={t} />)}
          {j.log.map((ev, i) => <ChatMsg key={i} ev={ev} />)}
          {j.streaming && j.streaming.text && (
            <div className="msg jarvis">
              <div className="who">{j.streaming.agent ? (LABEL[j.streaming.agent] || j.streaming.agent) : "Jarvis"}</div>
              <div className="bubble">{j.streaming.text}<span className="cursor">▍</span></div>
            </div>
          )}
          <div ref={bottomRef} />
        </div>

        <div className="chat-composer">
          <textarea value={input} placeholder="Message Jarvis…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }} />
          {j.running
            ? <button className="send" onClick={() => j.stop()} title="Stop the current run">■ Stop</button>
            : <button className="send" onClick={submit}>Send</button>}
        </div>
      </main>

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
          <textarea autoFocus value={j.answer} onChange={(e) => j.setAnswer(e.target.value)} placeholder="Your answer…"
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); j.submitAnswer(); } }} />
          <div className="row"><button className="btn-approve" onClick={j.submitAnswer}>Reply</button></div>
        </div></div>
      )}
      {j.inputReq && <InputModal req={j.inputReq} onProvide={j.provideInput} onDecline={j.declineInput} />}
    </div>
  );
}

function TimelineMsg({ item }: { item: TLItem }) {
  const isUser = item.role === "user";
  const who = item.agent_type === "orchestrator" ? "Jarvis" : (LABEL[item.agent_type] || item.agent_type);
  if (isUser) return <div className="msg user"><div className="bubble">{item.content}</div></div>;
  return <div className="msg jarvis"><div className="who">{who}</div><div className="bubble">{item.content}</div></div>;
}

function ChatMsg({ ev }: { ev: Ev }) {
  const who = ev.agent ? LABEL[ev.agent] || ev.agent : null;
  if (ev.type === "user") return <div className="msg user"><div className="bubble">{ev.text}</div></div>;
  if (ev.type === "assistant_text")
    return <div className="msg jarvis"><div className="who">{who || "Jarvis"}</div><div className="bubble">{ev.text}</div></div>;
  if (ev.type === "agent_start") return <div className="msg sys">▸ {ev.agent_name} working{ev.task ? ` — ${ev.task}` : ""}</div>;
  if (ev.type === "agent_end") return <div className="msg sys done">✓ {ev.agent_name} finished</div>;
  if (ev.type === "tool_call") return <div className="msg sys dim">{who} · {ev.tool}</div>;
  if (ev.type === "tool_result") return <div className="msg sys dim">{who} · {ev.tool} ✓</div>;
  if (ev.type === "tool_denied" || ev.type === "tool_rejected") return <div className="msg sys block">blocked: {ev.reason || ev.tool}</div>;
  if (ev.type === "error") return <div className="msg sys block">error: {ev.message}</div>;
  if (ev.type === "cancelled") return <div className="msg sys block">■ stopped by user</div>;
  return null;
}
