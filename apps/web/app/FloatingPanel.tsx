"use client";

import { useRef, useState, ReactNode } from "react";

// A small draggable HUD window. Drag by its header; ✕ to close.
export function FloatingPanel({
  title, onClose, children, offset = 0,
}: {
  title: string; onClose: () => void; children: ReactNode; offset?: number;
}) {
  const [pos, setPos] = useState({ x: 70 + offset * 30, y: 90 + offset * 30 });
  const drag = useRef<{ dx: number; dy: number } | null>(null);

  function onMove(e: PointerEvent) {
    if (drag.current) setPos({ x: e.clientX - drag.current.dx, y: e.clientY - drag.current.dy });
  }
  function onUp() {
    drag.current = null;
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
  }
  function onDown(e: React.PointerEvent) {
    drag.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  return (
    <div className="fpanel" style={{ left: pos.x, top: pos.y }}>
      <div className="fpanel-head" onPointerDown={onDown}>
        <span>{title}</span>
        <button className="fpanel-x" onClick={onClose}>✕</button>
      </div>
      <div className="fpanel-body">{children}</div>
    </div>
  );
}
