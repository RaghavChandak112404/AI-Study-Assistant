import React from "react";
import { useNavigate } from "react-router-dom";
import { clearAuthSession, getStoredUser } from "../api";

export default function AccountPage({ user: propUser, onLogout }) {
  const nav = useNavigate();
  const token = localStorage.getItem("token");
  const user = propUser || getStoredUser();
  const email = user?.email || localStorage.getItem("userEmail");
  const displayName = user?.name || (email ? email.split("@")[0] : "");

  const logout = () => {
    if (onLogout) {
      onLogout();
    } else {
      clearAuthSession();
    }
    nav("/login", { replace: true });
  };

  if (!token || !email) {
    return (
      <section className="glass" style={{ padding: 16, borderRadius: 14 }}>
        <div>You are not logged in.</div>
        <button type="button" className="btn" style={{ marginTop: 10 }} onClick={() => nav("/login")}>
          Go to Login
        </button>
      </section>
    );
  }

  const safePicture =
    typeof user?.picture === "string" && /^https?:\/\//i.test(user.picture)
      ? user.picture
      : null;

  return (
    <section className="glass" style={{ padding: 16, borderRadius: 14, maxWidth: 500 }}>
      <h2 style={{ marginTop: 0 }}>Account</h2>
      <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
        {safePicture ? (
          <img
            src={safePicture}
            alt={`${displayName} profile photo`}
            referrerPolicy="no-referrer"
            style={{ width: 44, height: 44, borderRadius: 999, objectFit: "cover" }}
          />
        ) : (
          <div
            aria-hidden="true"
            style={{
              width: 44,
              height: 44,
              background: "#3b82f6",
              borderRadius: 999,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontWeight: 700,
              color: "#fff",
            }}
          >
            {(displayName || email)[0].toUpperCase()}
          </div>
        )}
        <div>
          <div style={{ fontWeight: 600 }}>{displayName}</div>
          <div style={{ color: "var(--muted)", fontSize: 14 }}>{email}</div>
        </div>
      </div>
      <div style={{ display: "flex", gap: 8, marginTop: 14 }}>
        <button type="button" className="btn" onClick={() => nav("/")}>
          Back to Dashboard
        </button>
        <button
          type="button"
          className="btn"
          style={{ background: "rgba(255,80,80,.25)", borderColor: "rgba(255,80,80,.4)" }}
          onClick={logout}
        >
          Log Out
        </button>
      </div>
    </section>
  );
}
