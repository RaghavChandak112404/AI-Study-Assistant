import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api, { extractApiError } from "../api";

const MAX_MANUAL_TOPIC_CHARS = 120;

function isSafeExternalUrl(raw) {
  if (typeof raw !== "string") return false;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function isSafeThumbnailUrl(raw) {
  if (typeof raw !== "string") return false;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function formatProviderNotice(name, provider) {
  if (!provider || provider.status === "ok" || provider.status === "skipped") return "";
  if (provider.status === "not_configured") {
    return `${name} is not configured on the server.`;
  }
  if (provider.status === "no_results") {
    return `No matching ${name} resources were found for this query.`;
  }
  return provider.message || `${name} is temporarily unavailable.`;
}

function ResourceCard({ item }) {
  const safeUrl = isSafeExternalUrl(item?.url) ? item.url : null;
  const safeThumb = isSafeThumbnailUrl(item?.thumbnail) ? item.thumbnail : null;
  if (!safeUrl) return null;

  return (
    <li className="glass" style={{ padding: 14, borderRadius: 12 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "flex-start", flexWrap: "wrap" }}>
        {safeThumb && (
          <img
            src={safeThumb}
            alt=""
            referrerPolicy="no-referrer"
            style={{
              width: 120,
              height: 68,
              objectFit: "cover",
              borderRadius: 8,
              flexShrink: 0,
            }}
          />
        )}
        <div style={{ flex: 1, minWidth: 200 }}>
          <a
            href={safeUrl}
            target="_blank"
            rel="noopener noreferrer"
            style={{ fontWeight: 600, fontSize: 14, color: "var(--accent)", textDecoration: "underline" }}
          >
            {item.title || "Untitled resource"}
          </a>
          <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 3 }}>
            {item.source || (item.provider === "youtube" ? "YouTube" : "Web")}
          </div>
          {item.description && (
            <div style={{ fontSize: 13, color: "var(--fg)", opacity: 0.9, marginTop: 6, lineHeight: 1.45 }}>
              {item.description}
            </div>
          )}
          {item.why_this && (
            <div
              style={{
                marginTop: 8,
                fontSize: 12,
                color: "#86efac",
                padding: "4px 8px",
                borderRadius: 6,
                display: "inline-block",
                background: "rgba(34,197,94,0.10)",
                border: "1px solid rgba(34,197,94,0.28)",
              }}
            >
              Why this: {item.why_this}
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

export default function RecommendPage({ recentQuestions = [] }) {
  const nav = useNavigate();
  const mountedRef = useRef(true);
  const lastRequestKeyRef = useRef("");

  const [docs, setDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");

  const [selectedDocId, setSelectedDocId] = useState("");
  const [manualTopic, setManualTopic] = useState("");
  const [filter, setFilter] = useState("all");
  const [includeRecent, setIncludeRecent] = useState(recentQuestions.length > 0);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [errorCode, setErrorCode] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadDocuments = useCallback(async () => {
    setLoadingDocs(true);
    setDocsError("");
    try {
      const { data } = await api.get("/documents");
      if (!mountedRef.current) return;
      const list = Array.isArray(data?.data?.documents) ? data.data.documents : [];
      const ready = list.filter((d) => d.status === "ready");
      setDocs(ready);
      setSelectedDocId((prev) => (prev && ready.some((d) => d.id === prev) ? prev : ""));
    } catch (err) {
      if (!mountedRef.current) return;
      setDocsError(extractApiError(err, "Unable to load your documents."));
    } finally {
      if (mountedRef.current) setLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    loadDocuments();
  }, [loadDocuments]);

  const effectiveQuestions = includeRecent && recentQuestions.length > 0 ? recentQuestions : [];

  const runSearch = async ({ force = false } = {}) => {
    const trimmedTopic = manualTopic.trim();
    if (trimmedTopic.length > MAX_MANUAL_TOPIC_CHARS) {
      setError(`Manual topic must not exceed ${MAX_MANUAL_TOPIC_CHARS} characters.`);
      setErrorCode("INVALID_INPUT");
      return;
    }
    if (!selectedDocId && !trimmedTopic && effectiveQuestions.length === 0) {
      setError("Select a document, enter a topic, or include recent study questions first.");
      setErrorCode("INVALID_INPUT");
      return;
    }

    const requestBody = {
      filter,
      ...(selectedDocId ? { document_id: selectedDocId } : {}),
      ...(trimmedTopic ? { manual_topic: trimmedTopic } : {}),
      ...(effectiveQuestions.length > 0 ? { recent_questions: effectiveQuestions } : {}),
    };
    const reqKey = JSON.stringify(requestBody);
    if (!force && reqKey === lastRequestKeyRef.current && result) {
      return;
    }
    if (busy) return;

    setBusy(true);
    setError("");
    setErrorCode("");
    try {
      const { data } = await api.post("/recommend", requestBody);
      if (!mountedRef.current) return;
      lastRequestKeyRef.current = reqKey;
      setResult(data?.data || null);
    } catch (err) {
      if (!mountedRef.current) return;
      const errData = err.response?.data?.data || null;
      const code = err.response?.data?.error?.code || "";
      setErrorCode(code);
      setError(extractApiError(err, "Unable to load recommendations right now."));
      if (errData) {
        setResult(errData);
      }
      if (err.response?.status === 404) {
        await loadDocuments();
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    await runSearch({ force: false });
  };

  const ytProvider = result?.providers?.youtube || null;
  const webProvider = result?.providers?.web || null;
  const ytItems = Array.isArray(result?.youtube) ? result.youtube : [];
  const webItems = Array.isArray(result?.web) ? result.web : [];
  const ctx = result?.context_used || null;

  return (
    <div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 12,
          flexWrap: "wrap",
          marginBottom: 14,
        }}
      >
        <h2 style={{ margin: 0 }}>Recommendations</h2>
        <button type="button" className="btn" onClick={loadDocuments} disabled={loadingDocs}>
          {loadingDocs ? "Refreshing…" : "Refresh Documents"}
        </button>
      </div>

      <section
        aria-labelledby="rec-form-heading"
        className="glass"
        style={{ padding: 20, borderRadius: 14, maxWidth: 820, marginBottom: 18 }}
      >
        <h3 id="rec-form-heading" style={{ marginTop: 0, marginBottom: 6, fontSize: 15 }}>
          Find study resources
        </h3>
        <p style={{ color: "var(--muted)", fontSize: 13, marginTop: 0, marginBottom: 14, lineHeight: 1.45 }}>
          Only short, privacy-safe topic terms are sent to YouTube or Web Search — never your full
          documents, excerpts, personal details, or raw chat questions.
        </p>

        {docsError && (
          <div role="alert" style={{ fontSize: 13, color: "#ff9b9b", marginBottom: 12 }}>
            {docsError}{" "}
            <button type="button" className="btn" style={{ marginLeft: 8 }} onClick={loadDocuments}>
              Retry
            </button>
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: 12 }}>
          <div>
            <label
              htmlFor="rec-doc-select"
              style={{ display: "block", fontSize: 12, color: "var(--muted)", marginBottom: 6 }}
            >
              Document context (optional)
            </label>
            <select
              id="rec-doc-select"
              className="input"
              value={selectedDocId}
              disabled={busy || loadingDocs}
              onChange={(e) => {
                setSelectedDocId(e.target.value);
                lastRequestKeyRef.current = "";
              }}
            >
              <option value="">None — use manual topic only</option>
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename} ({d.page_count} page{d.page_count === 1 ? "" : "s"})
                </option>
              ))}
            </select>
            {!loadingDocs && docs.length === 0 && (
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 6 }}>
                No uploaded documents yet. You can still search by manual topic below, or{" "}
                <button
                  type="button"
                  className="btn"
                  style={{ padding: "2px 8px", fontSize: 12 }}
                  onClick={() => nav("/library")}
                >
                  upload a PDF in My Library
                </button>
                .
              </div>
            )}
          </div>

          <div>
            <label
              htmlFor="rec-manual-topic"
              style={{ display: "block", fontSize: 12, color: "var(--muted)", marginBottom: 6 }}
            >
              Manual topic (optional if a document is selected · max {MAX_MANUAL_TOPIC_CHARS} chars)
            </label>
            <input
              id="rec-manual-topic"
              type="text"
              className="input"
              maxLength={MAX_MANUAL_TOPIC_CHARS}
              placeholder="e.g., FAISS vector indexing, Flask REST APIs, dynamic programming"
              aria-describedby={error ? "rec-error-msg" : "rec-topic-count"}
              value={manualTopic}
              disabled={busy}
              onChange={(e) => {
                setManualTopic(e.target.value);
                lastRequestKeyRef.current = "";
                if (error) {
                  setError("");
                  setErrorCode("");
                }
              }}
            />
            <div id="rec-topic-count" style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
              {manualTopic.length}/{MAX_MANUAL_TOPIC_CHARS}
            </div>
          </div>

          <div style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
            <div>
              <label
                htmlFor="rec-filter"
                style={{ fontSize: 12, color: "var(--muted)", marginRight: 8 }}
              >
                Source filter
              </label>
              <select
                id="rec-filter"
                className="input"
                style={{ width: "auto", padding: "8px 12px" }}
                value={filter}
                disabled={busy}
                onChange={(e) => {
                  setFilter(e.target.value);
                  lastRequestKeyRef.current = "";
                }}
              >
                <option value="all">YouTube & Web</option>
                <option value="video">YouTube only</option>
                <option value="web">Web only</option>
              </select>
            </div>

            {recentQuestions.length > 0 && (
              <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={includeRecent}
                  disabled={busy}
                  onChange={(e) => {
                    setIncludeRecent(e.target.checked);
                    lastRequestKeyRef.current = "";
                  }}
                />
                Use {recentQuestions.length} recent session question(s) (keywords derived server-side)
              </label>
            )}
          </div>

          <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Searching…" : "Get Recommendations"}
            </button>
          </div>
        </form>

        {busy && (
          <div role="status" aria-live="polite" style={{ marginTop: 12, fontSize: 13, color: "var(--muted)" }}>
            Extracting safe topics and checking configured sources…
          </div>
        )}

        {error && (
          <div
            id="rec-error-msg"
            role="alert"
            style={{
              marginTop: 12,
              padding: 12,
              borderRadius: 10,
              background: "rgba(255,80,80,0.12)",
              border: "1px solid rgba(255,80,80,0.35)",
              fontSize: 13,
              color: "#ff9b9b",
            }}
          >
            <div style={{ marginBottom: errorCode !== "INVALID_INPUT" ? 8 : 0 }}>{error}</div>
            {errorCode !== "INVALID_INPUT" && !busy && (
              <button type="button" className="btn" onClick={() => runSearch({ force: true })}>
                Retry
              </button>
            )}
          </div>
        )}
      </section>

      {result && (
        <div role="status" aria-live="polite" style={{ display: "grid", gap: 18, maxWidth: 820 }}>
          {ctx && (
            <section className="glass" style={{ padding: 14, borderRadius: 12, fontSize: 13 }}>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>Context used</div>
              <div style={{ color: "var(--muted)", lineHeight: 1.5 }}>
                {ctx.document_filename && <div>Document: {ctx.document_filename}</div>}
                {Array.isArray(ctx.document_topics) && ctx.document_topics.length > 0 && (
                  <div>Document topics: {ctx.document_topics.join(", ")}</div>
                )}
                {Array.isArray(ctx.question_topics) && ctx.question_topics.length > 0 && (
                  <div>Recent question topics: {ctx.question_topics.join(", ")}</div>
                )}
                {ctx.manual_topic && <div>Manual topic: {ctx.manual_topic}</div>}
                {Array.isArray(ctx.query_terms) && ctx.query_terms.length > 0 && (
                  <div>Search terms sent: {ctx.query_terms.join(", ")}</div>
                )}
              </div>
            </section>
          )}

          {result.overall_status === "not_configured" && (
            <section className="glass" style={{ padding: 18, borderRadius: 12, fontSize: 14 }}>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>
                External recommendation sources are not configured
              </div>
              <div style={{ color: "var(--muted)", lineHeight: 1.5 }}>
                Neither YouTube nor Web Search is configured on the server yet. Ask the server
                administrator to configure the backend environment variables and restart the backend.
              </div>
            </section>
          )}

          {result.overall_status === "partial" && (
            <div
              style={{
                padding: 12,
                borderRadius: 10,
                background: "rgba(251,191,36,0.10)",
                border: "1px solid rgba(251,191,36,0.35)",
                color: "#fbbf24",
                fontSize: 13,
              }}
            >
              Showing partial results — one source is unavailable or not configured.
            </div>
          )}

          {result.overall_status !== "not_configured" && (
            <>
              {(filter === "all" || filter === "video") && (
                <section aria-labelledby="rec-yt-heading" style={{ display: "grid", gap: 10 }}>
                  <h3 id="rec-yt-heading" style={{ margin: 0, fontSize: 16 }}>
                    YouTube Videos ({ytItems.length})
                    {ytProvider?.cached ? " · cached" : ""}
                  </h3>
                  {formatProviderNotice("YouTube", ytProvider) && (
                    <div style={{ fontSize: 13, color: "var(--muted)" }}>
                      {formatProviderNotice("YouTube", ytProvider)}
                    </div>
                  )}
                  {ytItems.length > 0 && (
                    <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 10 }}>
                      {ytItems.map((item) => (
                        <ResourceCard key={item.url} item={item} />
                      ))}
                    </ul>
                  )}
                </section>
              )}

              {(filter === "all" || filter === "web") && (
                <section aria-labelledby="rec-web-heading" style={{ display: "grid", gap: 10 }}>
                  <h3 id="rec-web-heading" style={{ margin: 0, fontSize: 16 }}>
                    Web Resources ({webItems.length})
                    {webProvider?.cached ? " · cached" : ""}
                  </h3>
                  {formatProviderNotice("Web Search", webProvider) && (
                    <div style={{ fontSize: 13, color: "var(--muted)" }}>
                      {formatProviderNotice("Web Search", webProvider)}
                    </div>
                  )}
                  {webItems.length > 0 && (
                    <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 10 }}>
                      {webItems.map((item) => (
                        <ResourceCard key={item.url} item={item} />
                      ))}
                    </ul>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
