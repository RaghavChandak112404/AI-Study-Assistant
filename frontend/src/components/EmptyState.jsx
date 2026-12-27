import React from "react";

/**
 * Deliberate state presentation for distinct non-content scenarios:
 * first-use, no-results, cleared, and error.
 */
export default function EmptyState({
  icon: Icon,
  eyebrow,
  title,
  description,
  actions,
  tone = "neutral",
  role,
}) {
  return (
    <div
      className={`empty-state empty-state-${tone}`}
      role={role || (tone === "error" ? "alert" : "status")}
    >
      {Icon && (
        <div className="empty-state-icon" aria-hidden="true">
          <Icon size={20} strokeWidth={1.65} />
        </div>
      )}
      {eyebrow && <div className="empty-state-eyebrow">{eyebrow}</div>}
      <h2 className="empty-state-title">{title}</h2>
      {description && <p className="empty-state-description">{description}</p>}
      {actions && <div className="empty-state-actions">{actions}</div>}
    </div>
  );
}
