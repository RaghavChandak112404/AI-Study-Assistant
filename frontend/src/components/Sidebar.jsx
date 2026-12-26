import React from "react";
import { useNavigate, useLocation } from "react-router-dom";

export default function Sidebar({ user, onLogout }) {
  const navigate = useNavigate();
  const location = useLocation();
  const email = user?.email || localStorage.getItem("userEmail");
  const displayName = user?.name || email || "User";

  const go = (p) => navigate(p);
  const is = (p) => location.pathname === p;

  const toggleTheme = () => {
    const isLight = document.documentElement.classList.toggle("light");
    localStorage.setItem("theme", isLight ? "light" : "dark");
  };

  const navItems = [
    { path: "/", label: "Dashboard", icon: "📄" },
    { path: "/chat", label: "Ask AI", icon: "💬" },
    { path: "/library", label: "My Library", icon: "📚" },
    { path: "/recommend", label: "Recommendations", icon: "🎓" },
  ];

  return (
    <aside className="sidebar" aria-label="Workspace sidebar">
      <div className="sidebar-inner">
        <h1>
          <span aria-hidden="true">📘 </span>Study Assistant
        </h1>

        <nav aria-label="Main navigation">
          {navItems.map((item) => (
            <button
              key={item.path}
              type="button"
              className={`nav-item ${is(item.path) ? "active" : ""}`}
              aria-current={is(item.path) ? "page" : undefined}
              onClick={() => go(item.path)}
            >
              <span aria-hidden="true">{item.icon}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div style={{ marginTop: 14 }}>
          <button type="button" className="btn" onClick={toggleTheme}>
            <span aria-hidden="true">🌗</span>
            <span>Toggle Theme</span>
          </button>
        </div>

        <div className="sidebar-bottom">
          <button
            type="button"
            onClick={() => go("/account")}
            className="nav-item profile-row"
            aria-current={is("/account") ? "page" : undefined}
            aria-label={`Open account settings for ${displayName}`}
            style={{ marginBottom: 12, padding: "8px 10px" }}
          >
            <span className="avatar" aria-hidden="true">
              {(displayName || "U")[0].toUpperCase()}
            </span>
            <span style={{ textAlign: "left", minWidth: 0 }}>
              <span style={{ display: "block", fontSize: 14, fontWeight: 600 }}>{displayName}</span>
              <span style={{ display: "block", fontSize: 12, color: "var(--muted)", overflow: "hidden", textOverflow: "ellipsis" }}>
                {email || "Not Logged In"}
              </span>
            </span>
          </button>

          <button
            type="button"
            className="btn"
            style={{
              width: "100%",
              justifyContent: "center",
              background: "linear-gradient(90deg,#ff7a7a,#ff5a5a)",
              borderColor: "rgba(255,80,80,.22)",
              color: "#fff",
            }}
            onClick={() => {
              if (onLogout) {
                onLogout();
              } else {
                localStorage.removeItem("token");
                localStorage.removeItem("user");
                localStorage.removeItem("userEmail");
              }
              navigate("/login", { replace: true });
            }}
          >
            Log Out
          </button>
        </div>
      </div>
    </aside>
  );
}
