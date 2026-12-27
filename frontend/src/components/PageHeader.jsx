import React from "react";

/**
 * Single canonical page-heading primitive (resolves Issue 2: duplicated headings).
 * Topbar provides slim navigation context; PageHeader owns the page's sole <h1>.
 */
export default function PageHeader({ eyebrow, title, subtitle, actions, id }) {
  return (
    <header className="page-header">
      <div className="page-header-copy">
        {eyebrow && <div className="page-eyebrow">{eyebrow}</div>}
        <h1 id={id} className="page-heading">
          {title}
        </h1>
        {subtitle && <p className="page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="page-header-actions">{actions}</div>}
    </header>
  );
}
