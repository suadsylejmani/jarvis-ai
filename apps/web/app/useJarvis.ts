"use client";

// Shared Jarvis run engine: one place that talks to /api/chat + the SSE stream
// and maintains all run state. The HUD (/) and Chat (/chat) are thin views over it.
import { useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";

export type Ev = {
  type: string; text?: string; tool?: string; reason?: string; summary?: string;
  args?: Record<string, unknown>; approval_id?: string; message?: string;
  agent?: string; agent_name?: string; task?: string; question_id?: string;
  conversation_id?: string; title?: string; target?: string; url?: string;
  query?: string; video_id?: string | null;
  id?: string; command?: string; workspace?: string; label?: string; secret?: boolean;
  diff?: string; detail?: string;
};
export type InputReq = { id: string; label: string; secret: boolean };
export type Panel = { id: number; target: string };
export type Media = { query: string; videoId: string | null };
export type Terminal = { id: string; command: string; reason: string; workspace: string };
export type Approval = { id: string; tool: string; reason: string; args: Record<string, unknown>; diff?: string };
export type Question = { id: string; text: string };
export type AgentCost = {
  agent: string; model: string; status: string; tokens_in: number; tokens_out: number;
  cost_usd: number; tool_calls: number; is_orchestrator: boolean;
};
export type Summary = { run_id: string; total_cost_usd: number; agents: AgentCost[] };
export type Agent = { agent: string; name: string; status: "active" | "done"; events: Ev[] };

export const LABEL: Record<string, string> = {
  orchestrator: "Jarvis", pm: "PM", architect: "Architect", coding: "Coding", qa: "QA",
  security: "Security", pr_reviewer: "PR", research: "Research", devops: "DevOps",
  memory: "Memory", frontend: "Frontend",
};

// Which event types belong in the chronological chat log.
const LOG_TYPES = new Set([
  "user", "assistant_text", "agent_start", "agent_end",
  "tool_call", "tool_result", "tool_denied", "tool_rejected",
  "error", "cancelled",
]);

// "new platform/project/app" -> a separate parallel chat (not folded into the current one)
const NEW_PLATFORM = /\b(new|another|second|separate|different)\s+(platform|project|app|application|product|website|service|tool)\b/i;

export function useJarvis(opts?: { onOrchestratorText?: (t: string) => void; onQueued?: () => void }) {
  // One active run PER conversation (serialized); different conversations run in parallel.
  const activeConvs = useRef<Set<string>>(new Set());     // conversation_ids with a live run
  const queueByConv = useRef<Map<string, string[]>>(new Map());
  const runToConv = useRef<Map<string, string>>(new Map());
  const [runningCount, setRunningCount] = useState(0);
  const [activeConvIds, setActiveConvIds] = useState<string[]>([]); // chats with a live run
  const running = runningCount > 0;
  const [log, setLog] = useState<Ev[]>([]);          // chronological (chat view)
  const [agents, setAgents] = useState<Agent[]>([]);  // orbiting nodes (HUD view)
  const [selected, setSelected] = useState<string | null>(null);
  const [planText, setPlanText] = useState("");
  const [summary, setSummary] = useState<Summary | null>(null);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [answer, setAnswer] = useState("");
  const [convTitle, setConvTitle] = useState("New conversation");
  const [panels, setPanels] = useState<Panel[]>([]);
  const [media, setMedia] = useState<Media | null>(null); // YouTube, if playing
  const [terminals, setTerminals] = useState<Terminal[]>([]); // human-run terminals
  const [inputReq, setInputReq] = useState<InputReq | null>(null); // key/value request
  const [streaming, setStreaming] = useState<{ agent?: string; text: string } | null>(null);
  const panelId = useRef(0);
  const convIdRef = useRef<string | null>(null);
  const onTextRef = useRef(opts?.onOrchestratorText);
  onTextRef.current = opts?.onOrchestratorText;

  function upsertAgent(agent: string, name: string, mut: (a: Agent) => void) {
    setAgents((prev) => {
      const i = prev.findIndex((a) => a.agent === agent);
      if (i === -1) { const a: Agent = { agent, name, status: "active", events: [] }; mut(a); return [...prev, a]; }
      const next = [...prev]; const a = { ...next[i], events: [...next[i].events] }; mut(a); next[i] = a; return next;
    });
  }

  function resetView() {
    setAgents([]); setPlanText(""); setSummary(null); setSelected(null);
  }

  function newConversation() {
    convIdRef.current = null; setConvTitle("New conversation"); resetView(); setLog([]);
  }

  // Public entry: decides whether this prompt joins the current chat (and serializes)
  // or forks a new parallel chat ("create a new platform").
  async function send(textOverride?: string, agent: "orchestrator" | "security" = "orchestrator", inputFallback = "") {
    const message = (textOverride ?? inputFallback).trim();
    if (!message) return;
    const forceNew = agent === "orchestrator" && NEW_PLATFORM.test(message);
    const cid = forceNew ? null : convIdRef.current;
    // Same chat already has a run in flight -> queue it (no parallel same-chat collisions).
    if (cid && activeConvs.current.has(cid)) {
      const q = queueByConv.current.get(cid) || [];
      q.push(message); queueByConv.current.set(cid, q);
      setLog((l) => [...l, { type: "user", text: message }, { type: "queued", text: "queued — Jarvis will do this next" }]);
      opts?.onQueued?.();
      return;
    }
    await dispatch(message, agent, cid);
  }

  async function dispatch(message: string, agent: "orchestrator" | "security", cid: string | null) {
    if (activeConvs.current.size === 0) resetView();   // only clear the board when nothing is running
    setLog((l) => [...l, { type: "user", text: message }]);

    const isNew = !cid;
    const res = await fetch(`${API}/api/chat`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, agent, conversation_id: cid }),
    });
    const data = await res.json();
    if (data.error) { setLog((l) => [...l, { type: "error", message: data.error }]); return; }
    const runId: string = data.run_id;
    const convId: string = data.conversation_id || runId;
    activeConvs.current.add(convId);
    runToConv.current.set(runId, convId);
    setRunningCount(activeConvs.current.size);
    setActiveConvIds([...activeConvs.current]);
    convIdRef.current = convId;                        // focus follows the latest task
    if (isNew && agent === "orchestrator") setConvTitle(message.slice(0, 40));

    const es = new EventSource(`${API}/api/events/${runId}`);
    es.onmessage = (m) => {
      const ev: Ev = JSON.parse(m.data);
      const who = ev.agent;

      if (ev.type === "approval_request") { setApproval({ id: ev.approval_id!, tool: ev.tool!, reason: ev.reason || "", args: ev.args || {}, diff: ev.diff }); return; }
      if (ev.type === "question") { setQuestion({ id: ev.question_id!, text: ev.text || "" }); return; }
      if (ev.type === "question_answered") return;
      if (ev.type === "conversation_switch") {
        if (ev.conversation_id) convIdRef.current = ev.conversation_id;
        if (ev.title) setConvTitle(ev.title);
        return;
      }
      if (ev.type === "conversation_title") {
        if (ev.title && ev.conversation_id === convIdRef.current) setConvTitle(ev.title);
        return;
      }
      if (ev.type === "open_panel") {
        const target = ev.target || "plan";
        setPanels((p) => (p.some((x) => x.target === target) ? p : [...p, { id: ++panelId.current, target }]));
        return;
      }
      if (ev.type === "play_youtube") { if (ev.query) setMedia({ query: ev.query, videoId: ev.video_id ?? null }); return; }
      if (ev.type === "stop_media") { setMedia(null); return; }
      if (ev.type === "open_url") { if (ev.url) window.open(ev.url, "_blank", "noopener"); return; }
      if (ev.type === "terminal_request") {
        setTerminals((t) => [...t, { id: ev.id!, command: ev.command || "", reason: ev.reason || "", workspace: ev.workspace || "" }]);
        return;
      }
      if (ev.type === "input_request") {
        setInputReq({ id: ev.id!, label: ev.label || "Jarvis needs a value", secret: !!ev.secret });
        return;
      }

      if (ev.type === "agent_start" && who && who !== "orchestrator")
        upsertAgent(who, ev.agent_name || LABEL[who] || who, (a) => { a.status = "active"; });
      if (ev.type === "agent_end" && who)
        upsertAgent(who, ev.agent_name || LABEL[who] || who, (a) => { a.status = "done"; });

      if (ev.type === "cancelled") setStreaming(null);

      if (ev.type === "assistant_delta") {
        setStreaming((prev) => ({
          agent: ev.agent,
          text: (prev && prev.agent === ev.agent ? prev.text : "") + (ev.text || ""),
        }));
        return;
      }
      if (ev.type === "assistant_text" && ev.text) {
        setStreaming(null); // final arrived -> it goes to the log below
        if (who === "orchestrator") { setPlanText(ev.text); onTextRef.current?.(ev.text); }
        else if (who) upsertAgent(who, LABEL[who] || who, (a) => a.events.push(ev));
      }
      if (["tool_call", "tool_result", "tool_denied", "tool_rejected"].includes(ev.type) && who && who !== "orchestrator")
        upsertAgent(who, LABEL[who] || who, (a) => a.events.push(ev));

      if (LOG_TYPES.has(ev.type)) setLog((l) => [...l, ev]);

      if (ev.type === "stream_end") {
        es.close();
        setStreaming(null);
        finishRun(runId, convId);
        fetch(`${API}/api/runs/${runId}/summary`).then((r) => r.json()).then(setSummary).catch(() => {});
      }
    };
    es.onerror = () => {
      // EventSource auto-reconnects and sends Last-Event-ID, so the server
      // replays whatever we missed — a transient blip needs no action here.
      // Only a CLOSED state is fatal (backend gone / stream rejected).
      if (es.readyState === EventSource.CLOSED) {
        setStreaming(null);
        finishRun(runId, convId);
      }
    };
  }

  // Cancel the live run(s) — for the given conversation, or the focused one,
  // or every active run when neither exists. The backend unwinds the agent
  // task; the 'cancelled' + 'stream_end' events close things out client-side.
  async function stop(convId?: string) {
    const target = convId ?? convIdRef.current;
    const calls: Promise<unknown>[] = [];
    for (const [runId, cid] of runToConv.current.entries()) {
      if (!target || cid === target)
        calls.push(fetch(`${API}/api/runs/${runId}/cancel`, { method: "POST" }).catch(() => {}));
    }
    await Promise.all(calls);
  }

  function finishRun(runId: string, convId: string) {
    activeConvs.current.delete(convId);
    runToConv.current.delete(runId);
    setRunningCount(activeConvs.current.size);
    setActiveConvIds([...activeConvs.current]);
    // Run the next queued prompt for this same chat (serialized).
    const q = queueByConv.current.get(convId);
    if (q && q.length) {
      const next = q.shift()!;
      queueByConv.current.set(convId, q);
      dispatch(next, "orchestrator", convId);
    }
  }

  async function decide(decision: "approved" | "rejected") {
    if (!approval) return;
    await fetch(`${API}/api/approvals/${approval.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    setApproval(null);
  }

  async function answerQuestion(text: string) {
    const q = question;
    if (!q) return;
    const a = text.trim() || "(no answer)";
    await fetch(`${API}/api/approvals/${q.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: a }),
    });
    setLog((l) => [...l, { type: "user", text: `↳ ${a}` }]);
    setQuestion(null);
  }

  async function submitAnswer() {
    if (!question) return;
    const a = answer.trim() || "(no answer)";
    await fetch(`${API}/api/approvals/${question.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: a }),
    });
    setLog((l) => [...l, { type: "user", text: `↳ ${a}` }]);
    setQuestion(null); setAnswer("");
  }

  async function loadConversation(cid: string, title: string) {
    convIdRef.current = cid; setConvTitle(title); resetView(); setLog([]);
  }

  function openPanel(target: string) {
    setPanels((p) => (p.some((x) => x.target === target) ? p : [...p, { id: ++panelId.current, target }]));
  }
  function closePanel(id: number) { setPanels((p) => p.filter((x) => x.id !== id)); }
  function closeTerminal(id: string) { setTerminals((t) => t.filter((x) => x.id !== id)); }

  async function provideInput(value: string) {
    if (!inputReq) return;
    await fetch(`${API}/api/approvals/${inputReq.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: value }),
    });
    setInputReq(null);
  }
  async function declineInput() {
    if (!inputReq) return;
    await fetch(`${API}/api/approvals/${inputReq.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: "__DECLINED__" }),
    });
    setInputReq(null);
  }

  return {
    running, log, agents, selected, setSelected, planText, summary,
    approval, question, answer, setAnswer, convTitle, convIdRef,
    panels, openPanel, closePanel, media, setMedia, terminals, closeTerminal,
    activeConvIds, inputReq, provideInput, declineInput, streaming,
    send, stop, decide, submitAnswer, answerQuestion, newConversation, loadConversation,
  };
}

export type JarvisEngine = ReturnType<typeof useJarvis>;
