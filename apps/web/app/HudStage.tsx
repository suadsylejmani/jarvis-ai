"use client";

// The Jarvis core (animated SVG reactor) + specialist agents orbiting it.
// Agents spawn as nodes when the orchestrator delegates (agent_start events).

export type AgentNode = { agent: string; name: string; status: "active" | "done"; latest?: string };

// Fixed home angle per agent so nodes don't jump around as others appear.
const SLOT: Record<string, number> = {
  pm: 0, architect: 1, coding: 2, qa: 3, security: 4,
  pr_reviewer: 5, research: 6, devops: 7, memory: 8, frontend: 9,
};
const SLOTS = 10;

// Round so server-rendered and client-rendered SVG coords are byte-identical
// (Math.cos/sin can differ in the last ULP between Node and the browser).
const r = (n: number) => Math.round(n * 100) / 100;

function Reactor({ running, speaking, asleep }: { running: boolean; speaking: boolean; asleep: boolean }) {
  const ticks = Array.from({ length: 48 });
  const cls = `reactor ${running ? "run" : ""} ${speaking ? "speak" : ""} ${asleep ? "asleep" : ""}`;
  return (
    <svg className={cls} viewBox="0 0 400 400">
      <defs>
        <radialGradient id="core" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#9ff6fb" stopOpacity="0.9" />
          <stop offset="45%" stopColor="#38e1e8" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#0a2a2e" stopOpacity="0" />
        </radialGradient>
      </defs>

      {/* outer thin ring */}
      <g className="ring r1">
        <circle cx="200" cy="200" r="185" fill="none" stroke="#123038" strokeWidth="1" />
        <circle cx="200" cy="200" r="170" fill="none" stroke="#0f2a30" strokeWidth="6" strokeDasharray="2 10" />
      </g>

      {/* tick ring */}
      <g className="ring r2">
        {ticks.map((_, i) => {
          const a = (i / ticks.length) * Math.PI * 2;
          const x1 = r(200 + Math.cos(a) * 150), y1 = r(200 + Math.sin(a) * 150);
          const x2 = r(200 + Math.cos(a) * (i % 4 === 0 ? 132 : 142));
          const y2 = r(200 + Math.sin(a) * (i % 4 === 0 ? 132 : 142));
          return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="#2a7e85" strokeWidth="1.5" />;
        })}
      </g>

      {/* inner dotted ring */}
      <g className="ring r3">
        <circle cx="200" cy="200" r="118" fill="none" stroke="#1a5a60" strokeWidth="2" strokeDasharray="1 7" />
      </g>

      {/* active arc */}
      <g className="arc">
        <circle cx="200" cy="200" r="160" fill="none" stroke="#ff7a1a" strokeWidth="3"
          strokeDasharray="120 880" strokeLinecap="round" opacity="0.9" />
      </g>

      {/* geodesic dome hint */}
      <circle cx="200" cy="200" r="100" fill="none" stroke="#103238" strokeWidth="1" />
      <circle cx="200" cy="200" r="70" fill="none" stroke="#0e2a30" strokeWidth="1" />

      {/* glowing core */}
      <circle className="core" cx="200" cy="200" r="92" fill="url(#core)" />
    </svg>
  );
}

export function HudStage({
  running, speaking, mode, agents, selected, onSelect,
}: {
  running: boolean; speaking: boolean; mode: "off" | "asleep" | "awake";
  agents: AgentNode[]; selected: string | null;
  onSelect: (agent: string) => void;
}) {
  const status = running ? "ORCHESTRATING"
    : speaking ? "SPEAKING"
    : mode === "awake" ? "LISTENING"
    : mode === "asleep" ? "ASLEEP"
    : "STANDBY";
  return (
    <div className="stage">
      <Reactor running={running} speaking={speaking} asleep={mode === "asleep"} />

      <div className="core-label">
        <div className="big">JARVIS</div>
        <div className="small">{status}</div>
      </div>

      {agents.map((a) => {
        const slot = SLOT[a.agent] ?? 0;
        const angle = (slot / SLOTS) * Math.PI * 2 - Math.PI / 2;
        const R = 44; // % radius from centre
        const x = r(50 + R * Math.cos(angle));
        const y = r(50 + R * Math.sin(angle));
        return (
          <button
            key={a.agent}
            className={`node ${a.status} ${selected === a.agent ? "sel" : ""}`}
            style={{ left: `${x}%`, top: `${y}%` }}
            onClick={() => onSelect(a.agent)}
            title={`${a.name} — ${a.status} · click to open`}
          >
            <span className="node-dot" />
            <span className="node-label">{a.name}</span>
            {a.status === "active" && a.latest && <span className="node-activity">{a.latest}</span>}
          </button>
        );
      })}
    </div>
  );
}
