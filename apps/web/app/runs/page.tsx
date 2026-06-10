"use client";

// Runs dashboard: every top-level run with status, duration, team size, and
// cost (delegated agents included). Click a row for the per-agent cost
// breakdown and the full audited tool-call log.
import { useEffect, useState } from "react";
import Link from "next/link";
import { LABEL, Summary } from "../useJarvis";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";

type Run = {
  id: string; agent_type: string; status: string; task: string;
  started_at: number; ended_at: number | null; cost_usd: number;
  child_agents: number; conversation_id: string | null;
};
type ToolCall = {
  tool_name: string; decision: string; path: string;
  result_summary: string; created_at: number;
};

const STATUS_COLOR: Record<string, string> = {
  completed: "#7ee787", running: "#79c0ff", error: "#ff7b72",
  cancelled: "#ffa657", interrupted: "#ffa657",
};
const DECISION_COLOR: Record<string, string> = {
  ALLOW: "#7ee787", META: "#79c0ff", MANUAL: "#79c0ff",
  DENY: "#ff7b72", REJECTED: "#ffa657",
};

function fmtTime(t: number) {
  return new Date(t * 1000).toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}
function fmtDuration(r: Run) {
  if (!r.ended_at) return "…";
  const s = Math.max(0, Math.round(r.ended_at - r.started_at));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

export default function RunsPage() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [audit, setAudit] = useState<ToolCall[]>([]);

  useEffect(() => {
    fetch(`${API}/api/runs`)
      .then((r) => r.json())
      .then((d) => setRuns(d.runs || []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  async function toggle(id: string) {
    if (open === id) { setOpen(null); return; }
    setOpen(id); setSummary(null); setAudit([]);
    try {
      const [s, a] = await Promise.all([
        fetch(`${API}/api/runs/${id}/summary`).then((r) => r.json()),
        fetch(`${API}/api/runs/${id}/audit`).then((r) => r.json()),
      ]);
      setSummary(s);
      setAudit(a.tool_calls || []);
    } catch { /* panel just stays empty */ }
  }

  const total = runs.reduce((s, r) => s + (r.cost_usd || 0), 0);

  return (
    <div style={{ maxWidth: 980, margin: "0 auto", padding: "24px 16px" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <div className="hud-title" style={{ fontSize: 22 }}>RUNS</div>
          <div className="ftag">
            {loading ? "loading…" : `${runs.length} recent runs · $${total.toFixed(4)} total`}
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <Link className="toggle" href="/">⌂ HUD</Link>
          <Link className="toggle" href="/chat">💬 Chat</Link>
          <Link className="toggle" href="/settings">⚙</Link>
        </div>
      </div>

      {!loading && runs.length === 0 && (
        <div className="ftag" style={{ padding: 20 }}>No runs yet — give Jarvis a task first.</div>
      )}

      {runs.map((r) => (
        <div key={r.id} style={{ border: "1px solid #2a2f3a", borderRadius: 8, marginBottom: 8 }}>
          <button onClick={() => toggle(r.id)} style={{
            display: "grid", width: "100%", textAlign: "left", cursor: "pointer",
            gridTemplateColumns: "110px 90px 1fr 70px 60px 80px", gap: 10,
            alignItems: "center", padding: "10px 12px",
            background: "transparent", border: "none", color: "inherit", font: "inherit",
          }}>
            <span className="ftag">{fmtTime(r.started_at)}</span>
            <span>{LABEL[r.agent_type] || r.agent_type}</span>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {r.task || "(no task)"}
            </span>
            <span style={{ color: STATUS_COLOR[r.status] || "#9aa4b2" }}>{r.status}</span>
            <span className="ftag">{fmtDuration(r)}</span>
            <span style={{ textAlign: "right" }}>${(r.cost_usd || 0).toFixed(4)}</span>
          </button>

          {open === r.id && (
            <div style={{ borderTop: "1px solid #2a2f3a", padding: "10px 12px" }}>
              {summary && summary.agents?.length > 0 && (
                <table style={{ width: "100%", fontSize: 13, borderCollapse: "collapse", marginBottom: 10 }}>
                  <thead>
                    <tr className="ftag" style={{ textAlign: "left" }}>
                      <th style={{ padding: 4 }}>agent</th><th>model</th><th>status</th>
                      <th style={{ textAlign: "right" }}>in</th>
                      <th style={{ textAlign: "right" }}>out</th>
                      <th style={{ textAlign: "right" }}>tools</th>
                      <th style={{ textAlign: "right" }}>cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.agents.map((a, i) => (
                      <tr key={i} style={{ borderTop: "1px solid #222733" }}>
                        <td style={{ padding: 4 }}>{LABEL[a.agent] || a.agent}{a.is_orchestrator ? " ★" : ""}</td>
                        <td className="ftag">{a.model}</td>
                        <td style={{ color: STATUS_COLOR[a.status] || "#9aa4b2" }}>{a.status}</td>
                        <td style={{ textAlign: "right" }}>{a.tokens_in.toLocaleString()}</td>
                        <td style={{ textAlign: "right" }}>{a.tokens_out.toLocaleString()}</td>
                        <td style={{ textAlign: "right" }}>{a.tool_calls}</td>
                        <td style={{ textAlign: "right" }}>${a.cost_usd.toFixed(4)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <div className="ftag" style={{ marginBottom: 6 }}>
                tool calls ({audit.length})
              </div>
              <div style={{ maxHeight: 260, overflow: "auto" }}>
                {audit.map((t, i) => (
                  <div key={i} style={{ display: "flex", gap: 8, fontSize: 12, padding: "2px 0" }}>
                    <span style={{ color: DECISION_COLOR[t.decision] || "#9aa4b2", width: 70 }}>{t.decision}</span>
                    <span style={{ width: 130 }}>{t.tool_name}</span>
                    <span className="ftag" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {t.path || t.result_summary?.slice(0, 100)}
                    </span>
                  </div>
                ))}
                {audit.length === 0 && <div className="ftag">No tool calls recorded.</div>}
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
