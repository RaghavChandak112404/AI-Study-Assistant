/**
 * Pure utilities for server-validated citation normalization and safe inline
 * marker detection. Never fabricates citations or accepts malformed metadata.
 */

export const CITATION_TOKEN_RE = /\[([A-Za-z]?\d+(?:\s*,\s*[A-Za-z]?\d+)*)\]/g;
export const SINGLE_CITATION_ID_RE = /^C(\d+)$/i;

export function normalizeCitations(raw) {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter(
      (c) =>
        c &&
        typeof c === "object" &&
        typeof c.citation_id === "string" &&
        c.citation_id.trim() !== "" &&
        typeof c.filename === "string" &&
        c.filename.trim() !== "" &&
        typeof c.page_number === "number" &&
        Number.isInteger(c.page_number) &&
        c.page_number >= 1
    )
    .map((c) => ({
      citation_id: c.citation_id.trim(),
      chunk_id: c.chunk_id ?? null,
      document_id: c.document_id ?? null,
      filename: c.filename.trim(),
      page_number: c.page_number,
      excerpt: typeof c.excerpt === "string" ? c.excerpt : "",
      score: typeof c.score === "number" ? c.score : null,
    }));
}

/**
 * Split a plain text segment into alternating text and recognized citation parts.
 * Only IDs present in `validIds` become interactive citation chips; unknown
 * brackets (e.g. Markdown/math/code like `[0]` or `[note]`) remain plain text.
 */
export function splitTextWithCitations(text, validIds) {
  if (typeof text !== "string" || !text) return [];
  if (!validIds || validIds.size === 0) {
    return [{ type: "text", value: text }];
  }

  const re = /\[(C\d+(?:\s*,\s*C\d+)*)\]/gi;
  const parts = [];
  let lastIndex = 0;
  let match;

  while ((match = re.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ type: "text", value: text.slice(lastIndex, match.index) });
    }

    const inner = match[1];
    const ids = inner
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter((id) => validIds.has(id));

    if (ids.length === 0) {
      parts.push({ type: "text", value: match[0] });
    } else if (ids.length === 1 && inner.trim().toUpperCase() === ids[0]) {
      parts.push({ type: "citation", id: ids[0] });
    } else {
      // Handle grouped markers like [C1, C2] cleanly as adjacent interactive buttons
      const allTokens = inner.split(",").map((s) => s.trim().toUpperCase());
      allTokens.forEach((tok, idx) => {
        if (validIds.has(tok)) {
          parts.push({ type: "citation", id: tok });
        } else {
          parts.push({ type: "text", value: `[${tok}]` });
        }
        if (idx < allTokens.length - 1) {
          parts.push({ type: "text", value: " " });
        }
      });
    }

    lastIndex = re.lastIndex;
  }

  if (lastIndex < text.length) {
    parts.push({ type: "text", value: text.slice(lastIndex) });
  }

  return parts;
}

export function buildCitationLookup(citations) {
  const map = new Map();
  for (const c of citations || []) {
    if (c && typeof c.citation_id === "string") {
      map.set(c.citation_id.trim().toUpperCase(), c);
    }
  }
  return map;
}

export function truncateExcerpt(excerpt, maxChars = 190) {
  if (typeof excerpt !== "string") return "";
  const cleaned = excerpt.replace(/\s+/g, " ").trim();
  if (cleaned.length <= maxChars) return cleaned;
  return `${cleaned.slice(0, maxChars - 1).trimEnd()}…`;
}
