import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  FileText,
  Loader2,
  Moon,
  Sun,
} from "lucide-react";
import api, { extractApiError } from "../api";

const GOOGLE_CLIENT_ID = (import.meta.env.VITE_GOOGLE_CLIENT_ID || "").trim();

const SAMPLE_SOURCES = [
  {
    id: "C1",
    page: 14,
    excerpt:
      "Each citation links straight to the matching page and exact excerpt from your PDF, so you can double-check any point in seconds.",
  },
  {
    id: "C2",
    page: 15,
    excerpt:
      "When your uploaded file does not contain enough information to answer a question, the assistant clearly abstains instead of guessing.",
  },
];

export default function LoginPage({
  onAuthenticated,
  sessionNotice = "",
  theme = "dark",
  onThemeChange,
}) {
  const nav = useNavigate();
  const buttonRef = useRef(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [gisReady, setGisReady] = useState(false);
  const [activeSample, setActiveSample] = useState("C1");
  const [previewOpen, setPreviewOpen] = useState(true);

  const handleCredentialResponse = useCallback(
    async (response) => {
      const credential = response?.credential;
      if (!credential) {
        setError("Google did not return a valid sign-in credential.");
        return;
      }

      setLoading(true);
      setError("");
      try {
        const res = await api.post("/auth/google", { credential });
        const accessToken = res.data?.access_token;
        const userProfile = res.data?.user;
        if (!accessToken || !userProfile) {
          setError("Authentication response was incomplete. Please try again.");
          return;
        }
        if (onAuthenticated) {
          onAuthenticated(accessToken, userProfile);
        } else {
          localStorage.setItem("token", accessToken);
          localStorage.setItem("user", JSON.stringify(userProfile));
          localStorage.setItem("userEmail", userProfile.email || "");
        }
        nav("/", { replace: true });
      } catch (err) {
        setError(extractApiError(err, "Google sign-in failed. Please try again."));
      } finally {
        setLoading(false);
      }
    },
    [nav, onAuthenticated]
  );

  useEffect(() => {
    if (!GOOGLE_CLIENT_ID) return;

    let cancelled = false;
    let attempts = 0;
    const maxAttempts = 50;

    const initGoogleButton = () => {
      if (cancelled) return true;
      const gsi = window.google?.accounts?.id;
      if (!gsi || !buttonRef.current) return false;

      gsi.initialize({
        client_id: GOOGLE_CLIENT_ID,
        callback: handleCredentialResponse,
        auto_select: false,
      });

      buttonRef.current.innerHTML = "";
      gsi.renderButton(buttonRef.current, {
        theme: theme === "light" ? "outline" : "filled_black",
        size: "large",
        text: "signin_with",
        shape: "rectangular",
        width: 280,
      });
      setGisReady(true);
      return true;
    };

    if (initGoogleButton()) return;

    const timer = window.setInterval(() => {
      attempts += 1;
      if (initGoogleButton()) {
        window.clearInterval(timer);
      } else if (attempts >= maxAttempts) {
        window.clearInterval(timer);
        if (!cancelled) {
          setError("Unable to load Google Sign-In. Check your network connection and refresh.");
        }
      }
    }, 200);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [handleCredentialResponse, theme]);

  return (
    <div className="login-shell">
      <section className="login-auth-col" aria-labelledby="login-heading">
        <div className="login-brand-row">
          <div className="login-brand">
            <BookOpen size={19} strokeWidth={1.8} style={{ color: "var(--color-accent)" }} aria-hidden="true" />
            <span className="login-brand-name">Study Assistant</span>
          </div>

          {onThemeChange && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => onThemeChange(theme === "light" ? "dark" : "light")}
              aria-label={`Switch to ${theme === "light" ? "Dark Archive" : "Light Paper"} theme`}
            >
              {theme === "light" ? (
                <Moon size={14} strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <Sun size={14} strokeWidth={1.75} aria-hidden="true" />
              )}
              <span>{theme === "light" ? "Dark" : "Paper"}</span>
            </button>
          )}
        </div>

        <div className="login-auth-body enter-rise">
          <div className="login-eyebrow">Citation-grounded reading desk</div>
          <h1 id="login-heading" className="login-heading">
            Study directly from your sources.
          </h1>
          <p className="login-lead">
            Upload your PDFs and ask focused questions backed by page-level excerpts, verified
            inline citations, and honest abstention when the text does not say.
          </p>

          {sessionNotice && !error && (
            <div className="banner banner-warning" role="status" aria-live="polite" style={{ marginBottom: "var(--space-4)" }}>
              <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
              <div className="banner-body">{sessionNotice}</div>
            </div>
          )}

          {!GOOGLE_CLIENT_ID ? (
            <div className="banner banner-error" role="alert">
              <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
              <div className="banner-body">
                Google Sign-In is not configured. Set <code>VITE_GOOGLE_CLIENT_ID</code> in{" "}
                <code>frontend/.env</code> and restart the dev server.
              </div>
            </div>
          ) : (
            <div>
              <div ref={buttonRef} className="login-gis-slot" />
              {!gisReady && !error && (
                <div className="login-status-text" role="status">
                  <Loader2 size={13} className="spin" aria-hidden="true" />
                  <span>Loading Google Sign-In…</span>
                </div>
              )}
              {loading && (
                <div className="login-status-text" role="status" aria-live="polite">
                  <Loader2 size={13} className="spin" aria-hidden="true" />
                  <span>Verifying account and starting session…</span>
                </div>
              )}
              {error && (
                <div className="banner banner-error" role="alert" style={{ marginTop: "var(--space-3)" }}>
                  <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
                  <div className="banner-body">{error}</div>
                </div>
              )}
            </div>
          )}
        </div>

        <p className="login-privacy-note">
          Documents stay scoped to your verified Google account. External recommendation lookups
          receive only short topic phrases — never your PDFs, excerpts, or raw questions.
        </p>
      </section>

      <aside className="login-preview-col" aria-label="Workspace preview">
        <div className="preview-caption">
          <span>Static Workspace Illustration</span>
          <button
            type="button"
            className="btn btn-ghost btn-sm preview-toggle-mobile"
            aria-expanded={previewOpen}
            onClick={() => setPreviewOpen((v) => !v)}
          >
            <span>{previewOpen ? "Hide preview" : "Show preview"}</span>
            {previewOpen ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
          </button>
        </div>

        {previewOpen && (
          <div className="preview-frame">
            <div className="preview-doc-bar">
              <span className="preview-doc-title">
                <FileText size={13} style={{ color: "var(--color-accent)", flexShrink: 0 }} aria-hidden="true" />
                <span>retrieval-notes.pdf</span>
              </span>
              <span className="mono" style={{ fontSize: "0.6875rem", color: "var(--color-text-muted)" }}>
                24 pages · Indexed
              </span>
            </div>

            <div className="preview-body">
              <div className="preview-answer">
                <p className="preview-question">
                  How do I know an answer actually comes from my notes?
                </p>
                <p className="preview-prose">
                  Every answer pulls the most relevant passages from your PDF and marks each point
                  with a clickable citation{" "}
                  <button
                    type="button"
                    className={`citation-chip ${activeSample === "C1" ? "active" : ""}`}
                    aria-pressed={activeSample === "C1"}
                    onClick={() => setActiveSample("C1")}
                  >
                    C1
                  </button>
                  .
                </p>
                <p className="preview-prose">
                  If your document does not cover a question, the assistant tells you honestly
                  instead of making something up{" "}
                  <button
                    type="button"
                    className={`citation-chip ${activeSample === "C2" ? "active" : ""}`}
                    aria-pressed={activeSample === "C2"}
                    onClick={() => setActiveSample("C2")}
                  >
                    C2
                  </button>
                  .
                </p>
              </div>

              <div className="preview-sources">
                {SAMPLE_SOURCES.map((src) => (
                  <button
                    key={src.id}
                    type="button"
                    className={`preview-source-card ${activeSample === src.id ? "active" : ""}`}
                    onClick={() => setActiveSample(src.id)}
                    style={{ textAlign: "left", cursor: "pointer" }}
                  >
                    <div className="preview-source-head">
                      <span style={{ color: "var(--color-accent)", fontWeight: 600 }}>[{src.id}]</span>
                      <span style={{ color: "var(--color-text-muted)" }}>p. {src.page}</span>
                    </div>
                    <p className="preview-source-text">{src.excerpt}</p>
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}
