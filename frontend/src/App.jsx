import React, { useCallback, useEffect, useState } from "react";
import { BrowserRouter as Router, Routes, Route, Navigate, Link, useLocation } from "react-router-dom";

import api, { clearAuthSession, getStoredUser, setUnauthorizedHandler } from "./api";
import Sidebar from "./components/Sidebar.jsx";
import Background from "./components/Background.jsx";
import Topbar from "./components/Topbar.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import LibraryPage from "./pages/LibraryPage.jsx";
import ChatPage from "./pages/ChatPage.jsx";
import RecommendPage from "./pages/RecommendPage.jsx";
import AccountPage from "./pages/AccountPage.jsx";
import LoginPage from "./pages/LoginPage.jsx";

const PAGE_TITLES = {
  "/": "Dashboard",
  "/library": "My Library",
  "/chat": "Ask AI",
  "/recommend": "Recommendations",
  "/account": "Account",
};

function NotFoundPage() {
  return (
    <section className="glass" style={{ padding: 24, borderRadius: 14, maxWidth: 560 }}>
      <h2 style={{ marginTop: 0 }}>Page not found</h2>
      <p style={{ color: "var(--muted)", fontSize: 14, lineHeight: 1.5 }}>
        The page you requested does not exist. Use the links below to return to your workspace.
      </p>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginTop: 14 }}>
        <Link className="btn btn-primary" to="/">
          Dashboard
        </Link>
        <Link className="btn" to="/library">
          My Library
        </Link>
        <Link className="btn" to="/chat">
          Ask AI
        </Link>
      </div>
    </section>
  );
}

function AuthenticatedShell({ user, onLogout, recentQuestions, onQuestionAsked }) {
  const location = useLocation();
  const title = PAGE_TITLES[location.pathname] || "Not Found";

  return (
    <div className="app">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <Sidebar user={user} onLogout={onLogout} />
      <div className="main">
        <Topbar title={title} user={user} />
        <main id="main-content" tabIndex={-1}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/chat" element={<ChatPage onQuestionAsked={onQuestionAsked} />} />
            <Route path="/recommend" element={<RecommendPage recentQuestions={recentQuestions} />} />
            <Route path="/account" element={<AccountPage user={user} onLogout={onLogout} />} />
            <Route path="/login" element={<Navigate to="/" replace />} />
            <Route path="/signup" element={<Navigate to="/" replace />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem("token"));
  const [user, setUser] = useState(() => getStoredUser());
  const [checkingSession, setCheckingSession] = useState(() => Boolean(localStorage.getItem("token")));
  const [sessionNotice, setSessionNotice] = useState("");
  // In-memory only (cleared on logout/refresh; never stored in localStorage or DB).
  const [recentQuestions, setRecentQuestions] = useState([]);

  const handleQuestionAsked = useCallback((q) => {
    const trimmed = typeof q === "string" ? q.trim() : "";
    if (!trimmed) return;
    setRecentQuestions((prev) => {
      const deduped = prev.filter((item) => item.toLowerCase() !== trimmed.toLowerCase());
      return [trimmed, ...deduped].slice(0, 5);
    });
  }, []);

  useEffect(() => {
    const saved = localStorage.getItem("theme");
    if (saved === "light") document.documentElement.classList.add("light");
  }, []);

  const clearSessionState = useCallback((notice = "") => {
    clearAuthSession();
    setToken(null);
    setUser(null);
    setRecentQuestions([]);
    setCheckingSession(false);
    setSessionNotice(notice);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler((code) => {
      const msg =
        code === "TOKEN_EXPIRED"
          ? "Your session expired. Please sign in again."
          : "Your session is no longer valid. Please sign in again.";
      clearSessionState(msg);
    });
    return () => setUnauthorizedHandler(null);
  }, [clearSessionState]);

  useEffect(() => {
    if (!token) {
      setCheckingSession(false);
      return;
    }

    let cancelled = false;
    setCheckingSession(true);
    api
      .get("/me")
      .then((res) => {
        if (cancelled) return;
        const verifiedUser = res.data?.user || null;
        if (!verifiedUser) {
          clearSessionState("Unable to verify your session. Please sign in again.");
          return;
        }
        setUser(verifiedUser);
        setSessionNotice("");
        localStorage.setItem("user", JSON.stringify(verifiedUser));
        localStorage.setItem("userEmail", verifiedUser.email || "");
      })
      .catch((err) => {
        if (cancelled) return;
        if (err.response?.status === 401) {
          clearSessionState("Your session expired or is invalid. Please sign in again.");
        }
      })
      .finally(() => {
        if (!cancelled) setCheckingSession(false);
      });

    return () => {
      cancelled = true;
    };
  }, [token, clearSessionState]);

  const handleAuthenticated = (accessToken, userProfile) => {
    localStorage.setItem("token", accessToken);
    localStorage.setItem("user", JSON.stringify(userProfile));
    localStorage.setItem("userEmail", userProfile?.email || "");
    setSessionNotice("");
    setToken(accessToken);
    setUser(userProfile);
  };

  const handleLogout = () => {
    clearSessionState("");
  };

  return (
    <Router>
      <Background />
      {checkingSession ? (
        <div
          role="status"
          aria-live="polite"
          style={{ display: "grid", placeItems: "center", height: "100vh" }}
        >
          <div className="glass auth-panel" style={{ textAlign: "center" }}>
            <div style={{ color: "var(--muted)", fontSize: 14 }}>Checking session…</div>
          </div>
        </div>
      ) : token ? (
        <AuthenticatedShell
          user={user}
          onLogout={handleLogout}
          recentQuestions={recentQuestions}
          onQuestionAsked={handleQuestionAsked}
        />
      ) : (
        <main id="main-content">
          <Routes>
            <Route
              path="/login"
              element={
                <LoginPage onAuthenticated={handleAuthenticated} sessionNotice={sessionNotice} />
              }
            />
            <Route path="/signup" element={<Navigate to="/login" replace />} />
            <Route path="*" element={<Navigate to="/login" replace />} />
          </Routes>
        </main>
      )}
    </Router>
  );
}
