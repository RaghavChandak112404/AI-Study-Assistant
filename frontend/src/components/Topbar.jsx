import React from "react";

export default function Topbar({ title, user }) {
  const email = user?.email || localStorage.getItem("userEmail");
  const label = user?.name || (email ? email.split("@")[0] : "");

  return (
    <header className="topbar">
      <div className="page-title">{title}</div>
      {label && (
        <div style={{ fontSize: 13, color: "var(--muted)" }} aria-label="Signed in user">
          {label}
        </div>
      )}
    </header>
  );
}
