import React, { useCallback, useEffect, useRef, useState } from "react";
import { BrowserRouter as Router, Routes, Route, Navigate, Link, useLocation } from "react-router-dom";
import { Compass } from "lucide-react";

import api, { clearAuthSession, getStoredUser, setUnauthorizedHandler } from "./api";
import Sidebar from "./components/Sidebar.jsx";
import Topbar from "./components/Topbar.jsx";
import EmptyState from "./components/EmptyState.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import LibraryPage from "./pages/LibraryPage.jsx";
import ChatPage from "./pages/ChatPage.jsx";
import RecommendPage from "./pages/RecommendPage.jsx";
import AccountPage from "./pages/AccountPage.jsx";
import LoginPage from "./pages/LoginPage.jsx";

const SECTION_LABELS = {
  "/": "Dashboard",
  "/library": "Library",
  "/chat": "AI Workspace",
  "/recommend": "Recommendations",
  "/account": "Account",
};

function readInitialTheme() {
  try {
    return localStorage.getItem("theme") === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function applyThemeToDom(theme) {
  const isLight = theme === "light";
  document.documentElement.classList.toggle("light", isLight);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute("content", isLight ? "#F6F2EA" : "#141210");
  }
}

function NotFoundPage() {
  return (
    <EmptyState
      icon={Compass}
      eyebrow="404"
      title="Page not found"
      description="The route you requested does not exist. Choose a section below to return to your workspace."
      actions={
        <>
          <Link className="btn btn-primary" to="/">
            Dashboard
          </Link>
          <Link className="btn" to="/library">
            Library
          </Link>
          <Link className="btn" to="/chat">
            AI Workspace
          </Link>
        </>
      }
    />
  );
}

function AuthenticatedShell({
  user,
  onLogout,
  theme,
  onThemeChange,
  recentQuestions,
  onQuestionAsked,
  onRemoveRecentQuestion,
}) {
  const location = useLocation();
  const isWorkspace = location.pathname === "/chat";
  const section = SECTION_LABELS[location.pathname] || "Not found";
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const menuButtonRef = useRef(null);

  const closeMobileNav = useCallback((restoreFocus = false) => {
    setMobileNavOpen(false);
    if (restoreFocus && menuButtonRef.current) {
      menuButtonRef.current.focus();
    }
  }, []);

  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const handleKeyDown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeMobileNav(true);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileNavOpen, closeMobileNav]);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <div
        className={`sidebar-backdrop ${mobileNavOpen ? "open" : ""}`}
        aria-hidden="true"
        onClick={() => closeMobileNav(true)}
      />
      <Sidebar
        user={user}
        onLogout={onLogout}
        theme={theme}
        onThemeChange={onThemeChange}
        isOpen={mobileNavOpen}
        onClose={() => closeMobileNav(false)}
        onDismiss={() => closeMobileNav(true)}
      />
      <div className="main-region">
        <Topbar
          section={section}
          menuButtonRef={menuButtonRef}
          isMenuOpen={mobileNavOpen}
          onMenuToggle={() => setMobileNavOpen((prev) => !prev)}
        />
        <main
          id="main-content"
          className={`page-container ${isWorkspace ? "page-container-workspace" : ""}`}
          tabIndex={-1}
        >
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route
              path="/chat"
              element={<ChatPage onQuestionAsked={onQuestionAsked} />}
            />
            <Route
              path="/recommend"
              element={
                <RecommendPage
                  recentQuestions={recentQuestions}
                  onRemoveRecentQuestion={onRemoveRecentQuestion}
                />
              }
            />
            <Route
              path="/account"
              element={
                <AccountPage
                  user={user}
                  theme={theme}
                  onThemeChange={onThemeChange}
                  onLogout={onLogout}
                />
              }
            />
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
  const [checkingSession, setCheckingSession] = useState(() =>
    Boolean(localStorage.getItem("token"))
  );
  const [sessionNotice, setSessionNotice] = useState("");
  const [theme, setTheme] = useState(readInitialTheme);
  // In-memory only (cleared on logout/refresh; scoped by documentId).
  const [recentQuestions, setRecentQuestions] = useState([]);

  const handleThemeChange = useCallback((nextTheme) => {
    const normalized = nextTheme === "light" ? "light" : "dark";
    setTheme(normalized);
    applyThemeToDom(normalized);
    try {
      localStorage.setItem("theme", normalized);
    } catch {
      // ignore storage errors
    }
  }, []);

  useEffect(() => {
    applyThemeToDom(theme);
  }, [theme]);

  const handleQuestionAsked = useCallback((questionText, docMeta = null) => {
    const trimmed = typeof questionText === "string" ? questionText.trim() : "";
    if (!trimmed) return;
    const entry = {
      text: trimmed,
      documentId: docMeta?.id || null,
      filename: docMeta?.filename || "",
    };
    setRecentQuestions((prev) => {
      const deduped = prev.filter(
        (item) =>
          !(
            item.text.toLowerCase() === trimmed.toLowerCase() &&
            item.documentId === entry.documentId
          )
      );
      return [entry, ...deduped].slice(0, 8);
    });
  }, []);

  const handleRemoveRecentQuestion = useCallback((target) => {
    setRecentQuestions((prev) =>
      prev.filter(
        (item) =>
          !(
            item.text.toLowerCase() === String(target?.text || "").toLowerCase() &&
            item.documentId === (target?.documentId || null)
          )
      )
    );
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
      {checkingSession ? (
        <div role="status" aria-live="polite" className="shell-center">
          <div className="panel" style={{ padding: "var(--space-6) var(--space-8)", textAlign: "center" }}>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
              Verifying session…
            </div>
          </div>
        </div>
      ) : token ? (
        <AuthenticatedShell
          user={user}
          onLogout={handleLogout}
          theme={theme}
          onThemeChange={handleThemeChange}
          recentQuestions={recentQuestions}
          onQuestionAsked={handleQuestionAsked}
          onRemoveRecentQuestion={handleRemoveRecentQuestion}
        />
      ) : (
        <main id="main-content">
          <Routes>
            <Route
              path="/login"
              element={
                <LoginPage
                  onAuthenticated={handleAuthenticated}
                  sessionNotice={sessionNotice}
                  theme={theme}
                  onThemeChange={handleThemeChange}
                />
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
