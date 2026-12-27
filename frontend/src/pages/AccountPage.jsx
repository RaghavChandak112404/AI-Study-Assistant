import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, Check, Copy, LogOut, Moon, Sun } from "lucide-react";
import { clearAuthSession, getStoredUser } from "../api";
import PageHeader from "../components/PageHeader.jsx";
import EmptyState from "../components/EmptyState.jsx";

export default function AccountPage({
  user: propUser,
  theme = "dark",
  onThemeChange,
  onLogout,
}) {
  const nav = useNavigate();
  const [copied, setCopied] = useState(false);

  const token = localStorage.getItem("token");
  const user = propUser || getStoredUser();
  const email = user?.email || localStorage.getItem("userEmail") || "";
  const displayName = user?.name || (email ? email.split("@")[0] : "User");

  const safePicture =
    typeof user?.picture === "string" && /^https?:\/\//i.test(user.picture)
      ? user.picture
      : null;

  const handleLogout = () => {
    if (onLogout) {
      onLogout();
    } else {
      clearAuthSession();
    }
    nav("/login", { replace: true });
  };

  const handleCopyEmail = async () => {
    if (!email || !navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(email);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // clipboard blocked silently
    }
  };

  if (!token || !email) {
    return (
      <EmptyState
        eyebrow="Account"
        title="You are signed out"
        description="Sign in with your Google account to manage your profile and access your document Library."
        actions={
          <button type="button" className="btn btn-primary" onClick={() => nav("/login")}>
            Go to sign in
          </button>
        }
      />
    );
  }

  return (
    <div className="enter-rise">
      <PageHeader
        eyebrow="Profile & Preferences"
        title="Account"
        subtitle="Your verified Google identity, reading theme preference, and active session controls."
        actions={
          <button type="button" className="btn" onClick={() => nav("/")}>
            <ArrowLeft size={14} aria-hidden="true" />
            <span>Dashboard</span>
          </button>
        }
      />

      <div className="account-grid">
        <section className="panel account-identity" aria-labelledby="identity-heading">
          <h2 id="identity-heading" className="section-label" style={{ marginBottom: "var(--space-4)" }}>
            Signed-in Identity
          </h2>

          <div className="account-profile-row">
            <div className="avatar account-avatar-lg" aria-hidden="true">
              {safePicture ? (
                <img
                  src={safePicture}
                  alt=""
                  referrerPolicy="no-referrer"
                  className="avatar-img"
                />
              ) : (
                (displayName || email)[0].toUpperCase()
              )}
            </div>

            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="account-name">{displayName}</div>
              <div className="account-email-row">
                <span className="account-email-full">{email}</span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={handleCopyEmail}
                  aria-label="Copy email address"
                >
                  {copied ? (
                    <>
                      <Check size={12} aria-hidden="true" />
                      <span>Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy size={12} aria-hidden="true" />
                      <span>Copy</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>

          <dl className="account-details-list">
            <div className="account-detail-row">
              <dt className="account-detail-label">Authentication</dt>
              <dd className="account-detail-value" style={{ margin: 0 }}>
                Google Sign-In (verified ID token)
              </dd>
            </div>
            <div className="account-detail-row">
              <dt className="account-detail-label">Document Isolation</dt>
              <dd className="account-detail-value" style={{ margin: 0 }}>
                Owner-scoped to your verified account
              </dd>
            </div>
            <div className="account-detail-row">
              <dt className="account-detail-label">Chat History</dt>
              <dd className="account-detail-value" style={{ margin: 0 }}>
                Saved per document (clear anytime in AI Workspace)
              </dd>
            </div>
          </dl>
        </section>

        <section className="panel account-prefs" aria-labelledby="prefs-heading">
          <div>
            <h2 id="prefs-heading" className="section-label" style={{ marginBottom: "var(--space-3)" }}>
              Appearance
            </h2>
            <div className="theme-choice-grid" role="group" aria-label="Choose interface theme">
              <button
                type="button"
                className={`theme-choice-card ${theme === "dark" ? "active" : ""}`}
                aria-pressed={theme === "dark"}
                onClick={() => onThemeChange && onThemeChange("dark")}
              >
                <div className="theme-swatch theme-swatch-dark" aria-hidden="true">
                  <span className="theme-swatch-dot" style={{ background: "#D96B4F" }} />
                  <span className="theme-swatch-line" style={{ background: "#F2EDE4" }} />
                </div>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "var(--text-sm)", fontWeight: 510 }}>
                  <Moon size={13} aria-hidden="true" />
                  Dark Archive
                </span>
                <span className="field-hint">Warm charcoal default</span>
              </button>

              <button
                type="button"
                className={`theme-choice-card ${theme === "light" ? "active" : ""}`}
                aria-pressed={theme === "light"}
                onClick={() => onThemeChange && onThemeChange("light")}
              >
                <div className="theme-swatch theme-swatch-light" aria-hidden="true">
                  <span className="theme-swatch-dot" style={{ background: "#A63D24" }} />
                  <span className="theme-swatch-line" style={{ background: "#1C1916" }} />
                </div>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "var(--text-sm)", fontWeight: 510 }}>
                  <Sun size={13} aria-hidden="true" />
                  Light Paper
                </span>
                <span className="field-hint">Warm off-white desk</span>
              </button>
            </div>
            <p className="field-hint" style={{ marginTop: "var(--space-2)", marginBottom: 0 }}>
              Theme preference is saved locally in this browser.
            </p>
          </div>

          <div style={{ paddingTop: "var(--space-4)", borderTop: "1px solid var(--color-separator)" }}>
            <h3 className="section-label" style={{ marginBottom: "var(--space-3)" }}>
              Session
            </h3>
            <button
              type="button"
              className="btn btn-quiet-danger"
              style={{ width: "100%", justifyContent: "center" }}
              onClick={handleLogout}
            >
              <LogOut size={15} aria-hidden="true" />
              <span>Sign out of Study Assistant</span>
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
