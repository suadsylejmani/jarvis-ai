"use client";

import { useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";
type Conv = { id: string; title: string; project: string; status: string; updated_at: number };

// Lists every chat session. The currently-running session(s) pulse. Click to switch.
export function HistoryPanel({
  activeIds, currentId, onSwitch,
}: {
  activeIds: string[]; currentId: string | null; onSwitch: (id: string, title: string) => void;
}) {
  const [convs, setConvs] = useState<Conv[]>([]);
  useEffect(() => {
    fetch(`${API}/api/conversations`).then((r) => r.json()).then((d) => setConvs(d.conversations || [])).catch(() => {});
  }, []);

  if (!convs.length) return <div className="ftag">No sessions yet.</div>;
  return (
    <div className="history">
      {convs.map((c) => {
        const live = activeIds.includes(c.id);
        const current = c.id === currentId;
        return (
          <button key={c.id} className={`hist-row ${live ? "live" : ""} ${current ? "current" : ""}`}
            onClick={() => onSwitch(c.id, c.title || "Untitled")}>
            <span className="hist-dot" />
            <span className="hist-title">{c.title || "Untitled"}</span>
            <span className="hist-meta">{live ? "working…" : c.status}</span>
          </button>
        );
      })}
    </div>
  );
}
