import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api, { extractApiError } from "../api";

const GOOGLE_CLIENT_ID = (import.meta.env.VITE_GOOGLE_CLIENT_ID || "").trim();

export default function LoginPage({ onAuthenticated, sessionNotice = "" }) {
  const nav = useNavigate();
  const buttonRef = useRef(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [gisReady, setGisReady] = useState(false);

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
        theme: "outline",
        size: "large",
        text: "signin_with",
        shape: "pill",
        width: 320,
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
  }, [handleCredentialResponse]);

  return (
    <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
      <section className="glass auth-panel" style={{ textAlign: "center" }} aria-labelledby="login-heading">
        <h1 id="login-heading" style={{ marginTop: 0, marginBottom: 6, fontSize: 22 }}>
          AI Study Assistant
        </h1>
        <p style={{ color: "var(--muted)", fontSize: 14, marginTop: 0, marginBottom: 16 }}>
          Sign in with your Google account to continue.
        </p>

        {sessionNotice && !error && (
          <div
            role="status"
            aria-live="polite"
            style={{
              fontSize: 13,
              color: "#fbbf24",
              marginBottom: 14,
              lineHeight: 1.4,
            }}
          >
            {sessionNotice}
          </div>
        )}

        {!GOOGLE_CLIENT_ID ? (
          <div role="alert" style={{ fontSize: 13, color: "#ff9b9b", lineHeight: 1.5 }}>
            Google Sign-In is not configured. Set <code>VITE_GOOGLE_CLIENT_ID</code> in{" "}
            <code>frontend/.env</code> and restart the dev server.
          </div>
        ) : (
          <div style={{ display: "grid", gap: 12, justifyItems: "center" }}>
            <div ref={buttonRef} style={{ minHeight: 44 }} />
            {!gisReady && !error && (
              <div role="status" style={{ fontSize: 12, color: "var(--muted)" }}>
                Loading Google Sign-In…
              </div>
            )}
            {loading && (
              <div role="status" aria-live="polite" style={{ fontSize: 12, color: "var(--muted)" }}>
                Signing you in…
              </div>
            )}
            {error && (
              <div role="alert" style={{ fontSize: 12, color: "#ff9b9b", lineHeight: 1.4 }}>
                {error}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
