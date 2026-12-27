import React from "react";
import { useNavigate, useLocation } from "react-router-dom";
import {
  BookOpen,
  Compass,
  LayoutDashboard,
  Library,
  LogOut,
  MessageSquareText,
  Moon,
  Sun,
  X,
} from "lucide-react";

const NAV_ITEMS = [
  { path: "/", label: "Dashboard", Icon: LayoutDashboard },
  { path: "/chat", label: "AI Workspace", Icon: MessageSquareText },
  { path: "/library", label: "Library", Icon: Library },
  { path: "/recommend", label: "Recommendations", Icon: Compass },
];

export default function Sidebar({
  user,
  onLogout,
  theme = "dark",
  onThemeChange,
  isOpen = false,
  onClose,
  onDismiss,
}) {
  const navigate = useNavigate();
  const location = useLocation();

  const email = user?.email || localStorage.getItem("userEmail") || "";
  const displayName = user?.name || (email ? email.split("@")[0] : "User");
  const safePicture =
    typeof user?.picture === "string" && /^https?:\/\//i.test(user.picture)
      ? user.picture
      : null;

  const is = (p) => location.pathname === p;

  const go = (path) => {
    navigate(path);
    if (onClose) onClose();
  };

  const handleLogout = () => {
    if (onClose) onClose();
    if (onLogout) {
      onLogout();
    } else {
      localStorage.removeItem("token");
      localStorage.removeItem("user");
      localStorage.removeItem("userEmail");
    }
    navigate("/login", { replace: true });
  };

  return (
    <aside
      id="workspace-sidebar"
      className={`sidebar ${isOpen ? "open" : ""}`}
      aria-label="Workspace sidebar"
    >
      <div className="sidebar-header">
        <button
          type="button"
          className="sidebar-brand"
          onClick={() => go("/")}
          aria-label="Study Assistant — go to Dashboard"
        >
          <BookOpen className="sidebar-brand-icon" size={18} strokeWidth={1.8} aria-hidden="true" />
          <span className="sidebar-brand-title">Study Assistant</span>
        </button>

        <button
          type="button"
          className="btn btn-ghost btn-icon sidebar-close-btn"
          aria-label="Close navigation menu"
          onClick={onDismiss || onClose}
        >
          <X size={16} strokeWidth={1.85} aria-hidden="true" />
        </button>
      </div>

      <p className="sidebar-section-label">Workspace</p>

      <nav className="sidebar-nav" aria-label="Main navigation">
        {NAV_ITEMS.map(({ path, label, Icon }) => {
          const active = is(path);
          return (
            <button
              key={path}
              type="button"
              className={`nav-item ${active ? "active" : ""}`}
              aria-current={active ? "page" : undefined}
              onClick={() => go(path)}
            >
              <Icon className="nav-item-icon" size={16} strokeWidth={1.7} aria-hidden="true" />
              <span>{label}</span>
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <div className="theme-switch-row" role="group" aria-label="Color theme">
          <button
            type="button"
            className={`theme-switch-opt ${theme === "dark" ? "active" : ""}`}
            aria-pressed={theme === "dark"}
            onClick={() => onThemeChange && onThemeChange("dark")}
          >
            <Moon size={12} strokeWidth={1.8} aria-hidden="true" />
            <span>Dark</span>
          </button>
          <button
            type="button"
            className={`theme-switch-opt ${theme === "light" ? "active" : ""}`}
            aria-pressed={theme === "light"}
            onClick={() => onThemeChange && onThemeChange("light")}
          >
            <Sun size={12} strokeWidth={1.8} aria-hidden="true" />
            <span>Paper</span>
          </button>
        </div>

        <div className="sidebar-account-box">
          <button
            type="button"
            onClick={() => go("/account")}
            className={`sidebar-account ${is("/account") ? "active" : ""}`}
            aria-current={is("/account") ? "page" : undefined}
            aria-label={`Open account settings for ${displayName}${email ? `, ${email}` : ""}`}
            title={email ? `${displayName} (${email})` : displayName}
          >
            <span className="avatar" aria-hidden="true">
              {safePicture ? (
                <img
                  src={safePicture}
                  alt=""
                  referrerPolicy="no-referrer"
                  className="avatar-img"
                />
              ) : (
                (displayName || "U")[0].toUpperCase()
              )}
            </span>
            <span className="sidebar-account-meta">
              <span className="sidebar-account-name">{displayName}</span>
              <span className="sidebar-account-email">{email || "Not signed in"}</span>
            </span>
          </button>
        </div>

        <button
          type="button"
          className="btn btn-quiet-danger sidebar-logout-btn"
          onClick={handleLogout}
        >
          <LogOut size={15} strokeWidth={1.7} aria-hidden="true" />
          <span>Sign out</span>
        </button>
      </div>
    </aside>
  );
}
