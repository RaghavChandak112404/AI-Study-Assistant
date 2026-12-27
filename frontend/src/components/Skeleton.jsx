import React from "react";

/**
 * Shape-matched loading skeletons (preferred over generic spinners when layout is known).
 * Respects prefers-reduced-motion automatically via CSS.
 */
export function SkeletonLine({ width = "100%", height = 14, className = "" }) {
  return (
    <span
      className={`skeleton ${className}`.trim()}
      style={{ width, height }}
      aria-hidden="true"
    />
  );
}

export function SkeletonDocumentRows({ count = 4 }) {
  return (
    <div className="skeleton-stack" role="status" aria-live="polite" aria-label="Loading documents">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="skeleton-row">
          <div className="skeleton-row-main">
            <SkeletonLine width={i % 2 === 0 ? "48%" : "62%"} height={15} />
            <SkeletonLine width={i % 2 === 0 ? "34%" : "40%"} height={12} />
          </div>
          <div className="skeleton-row-side">
            <SkeletonLine width={72} height={22} />
            <SkeletonLine width={68} height={32} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function SkeletonAnswer() {
  return (
    <div className="skeleton-answer" role="status" aria-live="polite" aria-label="Searching passages and drafting grounded answer">
      <div className="skeleton-answer-label">Searching passages and verifying citations…</div>
      <SkeletonLine width="92%" height={14} />
      <SkeletonLine width="86%" height={14} />
      <SkeletonLine width="64%" height={14} />
    </div>
  );
}

export function SkeletonRecommendations({ count = 3 }) {
  return (
    <div className="skeleton-stack" role="status" aria-live="polite" aria-label="Loading recommendations">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="skeleton-rec">
          <SkeletonLine width="56%" height={16} />
          <SkeletonLine width="24%" height={12} />
          <SkeletonLine width="88%" height={13} />
          <SkeletonLine width="42%" height={20} />
        </div>
      ))}
    </div>
  );
}
