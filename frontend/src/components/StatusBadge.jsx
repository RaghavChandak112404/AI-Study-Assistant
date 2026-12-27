import React from "react";
import { AlertCircle, CheckCircle2, Clock, Info, XCircle } from "lucide-react";

const TONE_META = {
  success: { Icon: CheckCircle2, className: "badge badge-success" },
  warning: { Icon: AlertCircle, className: "badge badge-warning" },
  error: { Icon: XCircle, className: "badge badge-error" },
  accent: { Icon: Info, className: "badge badge-accent" },
  pending: { Icon: Clock, className: "badge badge-neutral" },
  neutral: { Icon: null, className: "badge badge-neutral" },
};

/**
 * Accessible status badge that pairs text and icon with semantic color
 * (never relies on color alone to convey document or answer state).
 */
export default function StatusBadge({ tone = "neutral", label, showIcon = true, title }) {
  const meta = TONE_META[tone] || TONE_META.neutral;
  const Icon = meta.Icon;

  return (
    <span className={meta.className} title={title}>
      {showIcon && Icon && <Icon size={12} strokeWidth={2} aria-hidden="true" />}
      <span>{label}</span>
    </span>
  );
}
