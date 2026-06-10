"use client";

import { useRef, useState } from "react";
import { Terminal } from "./useJarvis";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";

// Draggable terminal. Shows the command an agent needs run; you review/edit it,
// hit Run, and the output is sent back to the waiting agent.
export function TerminalWindow({ t, onClose, offset = 0 }: {
  t: Terminal; onClose: () => void; offset?: number;
}) {
  const [cmd, setCmd] = useState(t.command);
  const [output, setOutput] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [done, setDone] = useState(false);
  const [pos, setPos] = useState({ x: 90 + offset * 32, y: 120 + offset * 32 });
  const drag = useRef<{ dx: number; dy: number } | null>(null);

  function onMove(e: PointerEvent) {
    if (drag.current) setPos({ x: e.clientX - drag.current.dx, y: e.clientY - drag.current.dy });
  }
  function onUp() { drag.current = null; window.removeEventListener("pointermove", onMove); window.removeEventListener("pointerup", onUp); }
  function onDown(e: React.PointerEvent) {
    drag.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y };
    window.addEventListener("pointermove", onMove); window.addEventListener("pointerup", onUp);
  }

  async function run() {
    if (running || done) return;
    setRunning(true);
    try {
      const res = await fetch(`${API}/api/terminal/run`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: t.id, command: cmd, workspace: t.workspace }),
      });
      const data = await res.json();
      setOutput(data.output || "(no output)");
      setDone(true); // agent has been unblocked with this output
    } catch (e: any) {
      setOutput("ERROR: " + (e?.message || e));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="term" style={{ left: pos.x, top: pos.y }}>
      <div className="term-head" onPointerDown={onDown}>
        <span>▍ terminal — agent needs this run</span>
        <button className="term-x" onClick={onClose}>✕</button>
      </div>
      {t.reason && <div className="term-reason">{t.reason}</div>}
      <div className="term-cwd">cwd: {t.workspace}</div>
      <div className="term-line">
        <span className="term-prompt">$</span>
        <input className="term-input" value={cmd} disabled={done}
          onChange={(e) => setCmd(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") run(); }} />
      </div>
      {output !== null && <pre className="term-out">{output}</pre>}
      <div className="term-actions">
        {!done ? (
          <button className="term-run" onClick={run} disabled={running}>
            {running ? "running…" : "▶ Run"}
          </button>
        ) : (
          <span className="term-done">✓ sent to agent</span>
        )}
        <button className="term-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
