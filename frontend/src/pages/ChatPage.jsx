import React from "react";

export default function ChatPage() {
  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Ask AI</h2>
      <div className="glass" style={{ padding: 20, borderRadius: 14, maxWidth: 640 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>
          Document chat is not yet available
        </div>
        <div style={{ color: "var(--muted)", fontSize: 14, lineHeight: 1.5 }}>
          The legacy whole-text chat flow has been disabled so all answers will use
          verified, retrieved passages from your persistent Library documents in a
          later phase.
        </div>
      </div>
    </div>
  );
}
