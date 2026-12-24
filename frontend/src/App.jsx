import React, { useEffect, useState } from "react";
import { BrowserRouter as Router, Routes, Route, Navigate } from "react-router-dom";

import api, { clearAuthSession, getStoredUser } from "./api";
import Sidebar from "./components/Sidebar.jsx";
import Background from "./components/Background.jsx";
import Topbar from "./components/Topbar.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import LibraryPage from "./pages/LibraryPage.jsx";
import ChatPage from "./pages/ChatPage.jsx";
import RecommendPage from "./pages/RecommendPage.jsx";
import AccountPage from "./pages/AccountPage.jsx";
import LoginPage from "./pages/LoginPage.jsx";

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem("token"));
  const [user, setUser] = useState(() => getStoredUser());
  const [checkingSession, setCheckingSession] = useState(() => Boolean(localStorage.getItem("token")));

  useEffect(() => {
    const saved = localStorage.getItem("theme");
    if (saved === "light") document.documentElement.classList.add("light");
  }, []);

  useEffect(() => {
    if (!token) {
      setCheckingSession(false);
      return;
    }

    let cancelled = false;
    api
      .get("/me")
      .then((res) => {
        if (cancelled) return;
        const verifiedUser = res.data?.user || null;
        setUser(verifiedUser);
        if (verifiedUser) {
          localStorage.setItem("user", JSON.stringify(verifiedUser));
          localStorage.setItem("userEmail", verifiedUser.email || "");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        if (err.response?.status === 401) {
          clearAuthSession();
          setToken(null);
          setUser(null);
        }
      })
      .finally(() => {
        if (!cancelled) setCheckingSession(false);
      });

    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleAuthenticated = (accessToken, userProfile) => {
    localStorage.setItem("token", accessToken);
    localStorage.setItem("user", JSON.stringify(userProfile));
    localStorage.setItem("userEmail", userProfile?.email || "");
    setToken(accessToken);
    setUser(userProfile);
  };

  const handleLogout = () => {
    clearAuthSession();
    setToken(null);
    setUser(null);
  };

  return (
    <Router>
      <Background />
      {checkingSession ? (
        <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
          <div className="glass auth-panel" style={{ textAlign: "center" }}>
            <div style={{ color: "var(--muted)", fontSize: 14 }}>Checking session…</div>
          </div>
        </div>
      ) : token ? (
        <div className="app">
          <div className="sidebar">
            <Sidebar user={user} onLogout={handleLogout} />
          </div>
          <div className="main">
            <Topbar title={window.location.pathname === "/" ? "Dashboard" : ""} />
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/library" element={<LibraryPage />} />
              <Route path="/chat" element={<ChatPage />} />
              <Route path="/recommend" element={<RecommendPage />} />
              <Route path="/account" element={<AccountPage user={user} onLogout={handleLogout} />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </div>
        </div>
      ) : (
        <Routes>
          <Route path="/login" element={<LoginPage onAuthenticated={handleAuthenticated} />} />
          <Route path="/signup" element={<Navigate to="/login" replace />} />
          <Route path="*" element={<Navigate to="/login" replace />} />
        </Routes>
      )}
    </Router>
  );
}
