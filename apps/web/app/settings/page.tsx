"use client";

// Settings: API keys (persisted server-side to data/settings.json, masked here),
// ElevenLabs voice, and the per-agent Claude Agent SDK rollout toggles.
import { useEffect, useState } from "react";
import Link from "next/link";
import { LABEL } from "../useJarvis";

const API = process.env.NEXT_PUBLIC_JARVIS_API || "http://localhost:8000";

type Settings = {
  anthropic_api_key: string; openai_api_key: string; elevenlabs_api_key: string;
  elevenlabs_voice_id: string; sdk_agents: string[]; sdk_candidates: string[];
  workspace: string;
};

const KEY_FIELDS = [
  { id: "anthropic_api_key", label: "Anthropic API key", hint: "powers all agents" },
  { id: "openai_api_key", label: "OpenAI API key", hint: "Realtime STT (voice in)" },
  { id: "elevenlabs_api_key", label: "ElevenLabs API key", hint: "TTS (voice out)" },
] as const;

export default function SettingsPage() {
  const [s, setS] = useState<Settings | null>(null);
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [voiceId, setVoiceId] = useState("");
  const [agents, setAgents] = useState<string[]>([]);
  const [note, setNote] = useState("");

  useEffect(() => {
    fetch(`${API}/api/settings`).then((r) => r.json()).then((d: Settings) => {
      setS(d); setAgents(d.sdk_agents || []); setVoiceId(d.elevenlabs_voice_id || "");
    }).catch(() => setNote("Could not reach the backend."));
  }, []);

  async function save() {
    setNote("Saving…");
    try {
      const r = await fetch(`${API}/api/settings`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          anthropic_api_key: keys.anthropic_api_key || null,
          openai_api_key: keys.openai_api_key || null,
          elevenlabs_api_key: keys.elevenlabs_api_key || null,
          elevenlabs_voice_id: voiceId || null,
          sdk_agents: agents,
        }),
      });
      const d: Settings = await r.json();
      setS(d); setKeys({});
      setNote("Saved ✓ — applied immediately, no restart needed.");
    } catch {
      setNote("Save failed — is the backend running?");
    }
    setTimeout(() => setNote(""), 4000);
  }

  function toggleAgent(a: string) {
    setAgents((cur) => (cur.includes(a) ? cur.filter((x) => x !== a) : [...cur, a]));
  }

  const row = { display: "flex", alignItems: "center", gap: 12, marginBottom: 10 } as const;
  const input = {
    flex: 1, background: "#11141c", border: "1px solid #2a2f3a", borderRadius: 6,
    color: "inherit", padding: "8px 10px", font: "inherit",
  } as const;

  return (
    <div style={{ maxWidth: 640, margin: "0 auto", padding: "24px 16px" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <div>
          <div className="hud-title" style={{ fontSize: 22 }}>SETTINGS</div>
          <div className="ftag">{s ? `workspace: ${s.workspace}` : "loading…"}</div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <Link className="toggle" href="/">⌂ HUD</Link>
          <Link className="toggle" href="/chat">💬 Chat</Link>
          <Link className="toggle" href="/runs">📊 Runs</Link>
        </div>
      </div>

      <div className="ftag" style={{ marginBottom: 8 }}>API KEYS</div>
      {KEY_FIELDS.map((f) => (
        <div key={f.id} style={row}>
          <label style={{ width: 170 }}>{f.label}</label>
          <input style={input} type="password" autoComplete="off"
            placeholder={s?.[f.id] ? `configured (${s[f.id]}) — blank to keep` : "not set"}
            value={keys[f.id] || ""}
            onChange={(e) => setKeys((k) => ({ ...k, [f.id]: e.target.value }))} />
          <span className="ftag" style={{ width: 150 }}>{f.hint}</span>
        </div>
      ))}
      <div style={row}>
        <label style={{ width: 170 }}>ElevenLabs voice id</label>
        <input style={input} value={voiceId} placeholder="not set"
          onChange={(e) => setVoiceId(e.target.value)} />
        <span className="ftag" style={{ width: 150 }}>which voice speaks</span>
      </div>

      <div className="ftag" style={{ margin: "18px 0 8px" }}>
        AGENT SDK ROLLOUT — checked agents run on the Claude Agent SDK; others use the legacy loop
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6 }}>
        {(s?.sdk_candidates || []).map((a) => (
          <label key={a} style={{ display: "flex", gap: 8, alignItems: "center", cursor: "pointer" }}>
            <input type="checkbox" checked={agents.includes(a)} onChange={() => toggleAgent(a)} />
            <span>{LABEL[a] || a}</span>
          </label>
        ))}
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 12, marginTop: 20 }}>
        <button className="toggle" onClick={save} disabled={!s}>💾 Save</button>
        {note && <span className="ftag">{note}</span>}
      </div>
      <div className="ftag" style={{ marginTop: 14 }}>
        Keys are stored server-side in data/settings.json (mode 600) and override .env.
        They are masked above and never sent back in full.
      </div>
    </div>
  );
}
