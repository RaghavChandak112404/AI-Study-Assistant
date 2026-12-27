import React from "react";
import { Menu } from "lucide-react";

/**
 * Slim breadcrumb context bar (does NOT render an <h1> — each page owns its
 * single canonical heading via PageHeader, resolving Issue 2).
 */
export default function Topbar({ section, menuButtonRef, isMenuOpen = false, onMenuToggle }) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          ref={menuButtonRef}
          type="button"
          className="btn btn-ghost btn-icon topbar-menu-btn"
          aria-label={isMenuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={isMenuOpen}
          aria-controls="workspace-sidebar"
          onClick={onMenuToggle}
        >
          <Menu size={18} strokeWidth={1.8} aria-hidden="true" />
        </button>
        <nav className="topbar-crumb" aria-label="Breadcrumb">
          <span className="topbar-crumb-root">Study Assistant</span>
          <span className="topbar-crumb-sep" aria-hidden="true">/</span>
          <span className="topbar-crumb-current">{section}</span>
        </nav>
      </div>
    </header>
  );
}
