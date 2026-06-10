"use client";

import { useState } from "react";
import { InputReq } from "./useJarvis";

// Pops when Jarvis needs a typed value (API key, token, file key…). Secrets masked.
export function InputModal({
  req, onProvide, onDecline,
}: {
  req: InputReq; onProvide: (v: string) => void; onDecline: () => void;
}) {
  const [val, setVal] = useState("");
  return (
    <div className="modal-bg">
      <div className="modal">
        <h2>Jarvis needs an input</h2>
        <div className="reason">{req.label}</div>
        <input
          autoFocus
          type={req.secret ? "password" : "text"}
          value={val}
          onChange={(e) => setVal(e.target.value)}
          placeholder={req.secret ? "Paste your key/token (hidden)…" : "Type the value…"}
          style={{ width: "100%", padding: 11, borderRadius: 8, border: "1px solid #2a3142",
                   background: "#0b0d12", color: "#e6e8ee", font: "inherit" }}
          onKeyDown={(e) => { if (e.key === "Enter" && val.trim()) onProvide(val.trim()); }}
        />
        {req.secret && <div className="ftag" style={{ marginTop: 6 }}>🔒 Hidden &amp; not logged. Tip: secrets are best kept in your .env.</div>}
        <div className="row">
          <button className="btn-reject" onClick={onDecline}>Don’t provide</button>
          <button className="btn-approve" disabled={!val.trim()} onClick={() => onProvide(val.trim())}>Provide</button>
        </div>
      </div>
    </div>
  );
}
