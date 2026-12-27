import React, { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import {
  buildCitationLookup,
  splitTextWithCitations,
  truncateExcerpt,
} from "../utils/citations";

function isSafeHref(href) {
  if (typeof href !== "string") return false;
  try {
    const parsed = new URL(href);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function CitationChip({ citation, isActive, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const id = citation.citation_id;
  const excerptPreview = truncateExcerpt(citation.excerpt, 180);

  return (
    <span
      className="citation-anchor"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      <button
        type="button"
        className={`citation-chip ${isActive ? "active" : ""}`}
        aria-pressed={isActive}
        aria-label={`Inspect source ${id}: ${citation.filename}, page ${citation.page_number}`}
        onFocus={() => setHovered(true)}
        onBlur={() => setHovered(false)}
        onClick={() => onSelect && onSelect(id)}
      >
        {id}
      </button>

      {hovered && (
        <span className="citation-popover" role="tooltip">
          <span className="citation-popover-head">
            <span className="citation-popover-id">[{id}]</span>
            <span className="citation-popover-page">p. {citation.page_number}</span>
          </span>
          <span className="citation-popover-file">{citation.filename}</span>
          {excerptPreview && (
            <span className="citation-popover-excerpt">“{excerptPreview}”</span>
          )}
          <span className="citation-popover-hint">Click to open in source panel</span>
        </span>
      )}
    </span>
  );
}

function renderWithCitations(children, validIds, lookup, activeCitationId, onSelectCitation) {
  return React.Children.map(children, (child) => {
    if (typeof child === "string") {
      const parts = splitTextWithCitations(child, validIds);
      return parts.map((part, idx) => {
        if (part.type === "citation") {
          const citation = lookup.get(part.id);
          if (!citation) return `[${part.id}]`;
          return (
            <CitationChip
              key={`${part.id}-${idx}`}
              citation={citation}
              isActive={activeCitationId?.toUpperCase() === part.id}
              onSelect={onSelectCitation}
            />
          );
        }
        return <React.Fragment key={`t-${idx}`}>{part.value}</React.Fragment>;
      });
    }
    return child;
  });
}

/**
 * Safe, sanitized Markdown + GFM renderer that preserves recognized inline
 * citation markers ([C1], [C2], ...) as interactive accessible buttons while
 * keeping raw HTML disabled and preventing XSS.
 */
export default function MarkdownAnswer({
  content,
  citations = [],
  activeCitationId = null,
  onSelectCitation,
}) {
  const { lookup, validIds } = useMemo(() => {
    const map = buildCitationLookup(citations);
    return { lookup: map, validIds: new Set(map.keys()) };
  }, [citations]);

  const components = useMemo(() => {
    const inject = (children) =>
      renderWithCitations(children, validIds, lookup, activeCitationId, onSelectCitation);

    return {
      p: ({ children }) => <p>{inject(children)}</p>,
      li: ({ children }) => <li>{inject(children)}</li>,
      h1: ({ children }) => <h3>{inject(children)}</h3>,
      h2: ({ children }) => <h3>{inject(children)}</h3>,
      h3: ({ children }) => <h4>{inject(children)}</h4>,
      h4: ({ children }) => <h4>{inject(children)}</h4>,
      strong: ({ children }) => <strong>{inject(children)}</strong>,
      em: ({ children }) => <em>{inject(children)}</em>,
      blockquote: ({ children }) => <blockquote>{children}</blockquote>,
      table: ({ children }) => (
        <div className="md-table-wrap">
          <table>{children}</table>
        </div>
      ),
      th: ({ children }) => <th>{inject(children)}</th>,
      td: ({ children }) => <td>{inject(children)}</td>,
      a: ({ href, children }) =>
        isSafeHref(href) ? (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {inject(children)}
          </a>
        ) : (
          <span>{inject(children)}</span>
        ),
      // Keep code blocks and inline code strictly literal (never parse citations inside code)
      code: ({ className, children, ...props }) => (
        <code className={className} {...props}>
          {children}
        </code>
      ),
      pre: ({ children }) => (
        <div className="md-pre-wrap">
          <pre>{children}</pre>
        </div>
      ),
    };
  }, [validIds, lookup, activeCitationId, onSelectCitation]);

  return (
    <div className="markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={components}
      >
        {typeof content === "string" ? content : ""}
      </ReactMarkdown>
    </div>
  );
}
