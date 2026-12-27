import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  Compass,
  ExternalLink,
  RefreshCw,
  Search,
  Trash2,
  UploadCloud,
} from "lucide-react";
import api, { extractApiError } from "../api";
import { getEligibleRecentQuestions } from "../utils/recommendations";
import PageHeader from "../components/PageHeader.jsx";
import StatusBadge from "../components/StatusBadge.jsx";
import EmptyState from "../components/EmptyState.jsx";
import { SkeletonRecommendations } from "../components/Skeleton.jsx";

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

function ResourceItem({ item }) {
  const safeUrl = isSafeExternalUrl(item?.url) ? item.url : null;
  const safeThumb = isSafeThumbnailUrl(item?.thumbnail) ? item.thumbnail : null;
  if (!safeUrl) return null;

  return (
    <li className="rec-item">
      {safeThumb && (
        <img
          src={safeThumb}
          alt=""
          referrerPolicy="no-referrer"
          className="rec-thumb"
          loading="lazy"
        />
      )}
      <div className="rec-item-body">
        <a
          href={safeUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="rec-item-title"
        >
          <span>{item.title || "Untitled resource"}</span>
          <ExternalLink size={12} style={{ flexShrink: 0, opacity: 0.7 }} aria-hidden="true" />
        </a>
        <div className="rec-item-source">
          {item.source || (item.provider === "youtube" ? "YouTube" : "Web")}
        </div>
        {item.description && <p className="rec-item-desc">{item.description}</p>}
        {item.why_this && <div className="rec-why">Why this: {item.why_this}</div>}
      </div>
    </li>
  );
}

export default function RecommendPage({
  recentQuestions = [],
  onRemoveRecentQuestion,
}) {
  const nav = useNavigate();
  const mountedRef = useRef(true);
  const lastRequestKeyRef = useRef("");

  const [docs, setDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");

  const [selectedDocId, setSelectedDocId] = useState("");
  const [manualTopic, setManualTopic] = useState("");
  const [filter, setFilter] = useState("all");
  // Deliberate opt-in per eligible recent question (never blindly contaminates doc queries).
  const [selectedQuestionIds, setSelectedQuestionIds] = useState({});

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

  const evaluatedQuestions = useMemo(
    () => getEligibleRecentQuestions(recentQuestions, selectedDocId),
    [recentQuestions, selectedDocId]
  );

  // Only pass explicitly opted-in, document-matching, subject-bearing questions.
  const chosenQuestionTexts = useMemo(
    () =>
      evaluatedQuestions
        .filter((q) => q.eligible && Boolean(selectedQuestionIds[q.id]))
        .map((q) => q.text),
    [evaluatedQuestions, selectedQuestionIds]
  );

  const toggleQuestion = (id) => {
    setSelectedQuestionIds((prev) => ({ ...prev, [id]: !prev[id] }));
    lastRequestKeyRef.current = "";
  };

  const runSearch = async ({ force = false } = {}) => {
    const trimmedTopic = manualTopic.trim();
    if (trimmedTopic.length > MAX_MANUAL_TOPIC_CHARS) {
      setError(`Manual topic must not exceed ${MAX_MANUAL_TOPIC_CHARS} characters.`);
      setErrorCode("INVALID_INPUT");
      return;
    }
    if (!selectedDocId && !trimmedTopic && chosenQuestionTexts.length === 0) {
      setError("Choose a document, enter a manual topic, or opt in to a substantive recent question.");
      setErrorCode("INVALID_INPUT");
      return;
    }

    const requestBody = {
      filter,
      ...(selectedDocId ? { document_id: selectedDocId } : {}),
      ...(trimmedTopic ? { manual_topic: trimmedTopic } : {}),
      ...(chosenQuestionTexts.length > 0 ? { recent_questions: chosenQuestionTexts } : {}),
    };
    const reqKey = JSON.stringify(requestBody);
    if (!force && reqKey === lastRequestKeyRef.current && result) return;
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
      if (errData) setResult(errData);
      if (err.response?.status === 404) await loadDocuments();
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
    <div className="enter-rise">
      <PageHeader
        eyebrow="Discovery"
        title="Recommendations"
        subtitle="Find YouTube lectures and curated web references from short, privacy-safe phrases derived from your active document or a manual topic."
        actions={
          <button
            type="button"
            className="btn"
            onClick={loadDocuments}
            disabled={loadingDocs}
          >
            <RefreshCw size={14} className={loadingDocs ? "spin" : ""} aria-hidden="true" />
            <span>{loadingDocs ? "Refreshing" : "Refresh"}</span>
          </button>
        }
      />

      {/* Search & Context Scoping Form */}
      <section className="panel rec-controls-panel" aria-labelledby="rec-form-heading">
        <h2 id="rec-form-heading" className="sr-only">
          Recommendation search context
        </h2>

        {docsError && (
          <div className="banner banner-error" role="alert" style={{ marginBottom: "var(--space-4)" }}>
            <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
            <div className="banner-body">
              <div>{docsError}</div>
              <div className="banner-actions">
                <button type="button" className="btn btn-sm" onClick={loadDocuments}>
                  Retry
                </button>
              </div>
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit} className="rec-form-grid">
          <div>
            <label htmlFor="rec-doc-select" className="field-label">
              Active Document Context
            </label>
            <select
              id="rec-doc-select"
              className="select"
              value={selectedDocId}
              disabled={busy || loadingDocs}
              onChange={(e) => {
                setSelectedDocId(e.target.value);
                setSelectedQuestionIds({});
                lastRequestKeyRef.current = "";
              }}
            >
              <option value="">None — manual topic only</option>
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename} ({d.page_count} {d.page_count === 1 ? "page" : "pages"})
                </option>
              ))}
            </select>
            {!loadingDocs && docs.length === 0 && (
              <div className="field-hint" style={{ marginTop: 6 }}>
                No uploaded documents yet. Search by manual topic, or{" "}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ padding: "0 4px", minHeight: "auto", textDecoration: "underline" }}
                  onClick={() => nav("/library")}
                >
                  upload a PDF
                </button>
                .
              </div>
            )}
          </div>

          <div>
            <label htmlFor="rec-filter" className="field-label">
              Sources
            </label>
            <select
              id="rec-filter"
              className="select"
              value={filter}
              disabled={busy}
              onChange={(e) => {
                setFilter(e.target.value);
                lastRequestKeyRef.current = "";
              }}
            >
              <option value="all">YouTube &amp; Web</option>
              <option value="video">YouTube only</option>
              <option value="web">Web only</option>
            </select>
          </div>

          <div className="rec-form-full">
            <label htmlFor="rec-manual-topic" className="field-label">
              Manual Topic (overrides inferred document context)
            </label>
            <input
              id="rec-manual-topic"
              type="text"
              className="input"
              maxLength={MAX_MANUAL_TOPIC_CHARS}
              placeholder="e.g., reinforcement learning, collaborative filtering, FAISS indexing"
              aria-describedby={error ? "rec-error-msg" : "rec-topic-hint"}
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
            <div
              id="rec-topic-hint"
              className="field-hint"
              style={{ marginTop: 6, display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}
            >
              <span>
                Only short derived topic phrases leave the server — never PDF text, excerpts, or raw questions.
              </span>
              <span className="mono">{manualTopic.length}/{MAX_MANUAL_TOPIC_CHARS}</span>
            </div>
          </div>

          {evaluatedQuestions.length > 0 && (
            <div className="rec-form-full rec-questions-box">
              <div className="section-label">
                Recent Session Questions (opt-in — generic instructions excluded automatically)
              </div>
              <ul className="rec-q-list">
                {evaluatedQuestions.map((q) => (
                  <li key={q.id} className="rec-q-item">
                    <label
                      className="rec-q-check"
                      style={{ opacity: q.eligible ? 1 : 0.6, cursor: q.eligible ? "pointer" : "not-allowed" }}
                    >
                      <input
                        type="checkbox"
                        disabled={!q.eligible || busy}
                        checked={q.eligible && Boolean(selectedQuestionIds[q.id])}
                        onChange={() => toggleQuestion(q.id)}
                      />
                      <span style={{ minWidth: 0 }}>
                        <span style={{ overflowWrap: "anywhere" }}>{q.text}</span>
                        <span className="rec-q-subject">
                          {!q.matchesDoc
                            ? `From another document (${q.filename || "different PDF"}) — excluded`
                            : !q.hasSubject
                            ? "No standalone study subject detected (instruction-only) — excluded"
                            : `Subject hints: ${q.subjectPreview}`}
                        </span>
                      </span>
                    </label>
                    {onRemoveRecentQuestion && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon btn-sm"
                        aria-label={`Dismiss question: ${q.text}`}
                        onClick={() => {
                          onRemoveRecentQuestion(q);
                          setSelectedQuestionIds((prev) => {
                            const next = { ...prev };
                            delete next[q.id];
                            return next;
                          });
                          lastRequestKeyRef.current = "";
                        }}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="rec-form-full" style={{ display: "flex", alignItems: "center", gap: "var(--space-3)", flexWrap: "wrap" }}>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <Search size={14} aria-hidden="true" />
              <span>{busy ? "Searching…" : "Find resources"}</span>
            </button>
          </div>
        </form>

        {error && (
          <div
            id="rec-error-msg"
            className="banner banner-error"
            role="alert"
            style={{ marginTop: "var(--space-4)" }}
          >
            <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
            <div className="banner-body">
              <div>{error}</div>
              {errorCode !== "INVALID_INPUT" && !busy && (
                <div className="banner-actions">
                  <button type="button" className="btn btn-sm" onClick={() => runSearch({ force: true })}>
                    Retry
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Loading State */}
      {busy && (
        <div className="rec-columns">
          <SkeletonRecommendations count={3} />
          <SkeletonRecommendations count={3} />
        </div>
      )}

      {/* Initial Empty State */}
      {!busy && !result && !error && (
        <EmptyState
          icon={Compass}
          eyebrow="Ready to search"
          title="Select a document or enter a topic"
          description="When you choose an indexed PDF, the server extracts weighted title, heading, and concept phrases (including niche technical terms) and sends only concise topic queries to YouTube and Tavily."
          actions={
            docs.length === 0 ? (
              <button type="button" className="btn" onClick={() => nav("/library")}>
                <UploadCloud size={14} aria-hidden="true" />
                <span>Upload a PDF</span>
              </button>
            ) : null
          }
        />
      )}

      {/* Results */}
      {!busy && result && (
        <div role="status" aria-live="polite">
          {ctx && (
            <section className="rec-context-strip" aria-label="Context used for recommendations">
              {ctx.document_filename && (
                <div className="rec-context-group">
                  <span className="rec-context-label">Document</span>
                  <span style={{ color: "var(--color-text-primary)" }}>{ctx.document_filename}</span>
                </div>
              )}
              {Array.isArray(ctx.document_topics) && ctx.document_topics.length > 0 && (
                <div className="rec-context-group">
                  <span className="rec-context-label">Document Topics</span>
                  <div className="rec-topic-chips">
                    {ctx.document_topics.map((t) => (
                      <StatusBadge key={t} tone="neutral" label={t} showIcon={false} />
                    ))}
                  </div>
                </div>
              )}
              {Array.isArray(ctx.question_topics) && ctx.question_topics.length > 0 && (
                <div className="rec-context-group">
                  <span className="rec-context-label">Question Subjects</span>
                  <div className="rec-topic-chips">
                    {ctx.question_topics.map((t) => (
                      <StatusBadge key={t} tone="accent" label={t} showIcon={false} />
                    ))}
                  </div>
                </div>
              )}
              {ctx.manual_topic && (
                <div className="rec-context-group">
                  <span className="rec-context-label">Manual Override</span>
                  <StatusBadge tone="accent" label={ctx.manual_topic} showIcon={false} />
                </div>
              )}
              {Array.isArray(ctx.query_terms) && ctx.query_terms.length > 0 && (
                <div className="rec-context-group">
                  <span className="rec-context-label">Outbound Query Terms</span>
                  <span className="mono" style={{ color: "var(--color-text-secondary)" }}>
                    {ctx.query_terms.join(" · ")}
                  </span>
                </div>
              )}
            </section>
          )}

          {result.overall_status === "not_configured" && (
            <EmptyState
              icon={AlertCircle}
              eyebrow="Providers unavailable"
              title="External recommendation sources are not configured"
              description="Neither YouTube nor Web Search API keys are configured on the backend server yet. Set YOUTUBE_API_KEY and/or TAVILY_API_KEY in backend/.env and restart the backend."
            />
          )}

          {result.overall_status === "partial" && (
            <div
              className="banner banner-warning"
              style={{ marginBottom: "var(--space-5)" }}
            >
              <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
              <div className="banner-body">
                Showing partial results — one external source is unavailable or not configured.
              </div>
            </div>
          )}

          {result.overall_status !== "not_configured" && (
            <div
              className="rec-columns"
              style={filter !== "all" ? { gridTemplateColumns: "1fr" } : undefined}
            >
              {(filter === "all" || filter === "video") && (
                <section aria-labelledby="rec-yt-heading">
                  <div className="rec-col-head">
                    <h2 id="rec-yt-heading" className="rec-col-title">
                      YouTube Lectures
                    </h2>
                    <span className="rec-col-meta">
                      {ytItems.length} {ytItems.length === 1 ? "result" : "results"}
                      {ytProvider?.cached ? " · cached" : ""}
                    </span>
                  </div>
                  {formatProviderNotice("YouTube", ytProvider) && (
                    <p className="field-hint" style={{ marginTop: "var(--space-3)" }}>
                      {formatProviderNotice("YouTube", ytProvider)}
                    </p>
                  )}
                  {ytItems.length > 0 && (
                    <ul className="rec-list">
                      {ytItems.map((item) => (
                        <ResourceItem key={item.url} item={item} />
                      ))}
                    </ul>
                  )}
                </section>
              )}

              {(filter === "all" || filter === "web") && (
                <section aria-labelledby="rec-web-heading">
                  <div className="rec-col-head">
                    <h2 id="rec-web-heading" className="rec-col-title">
                      Web References
                    </h2>
                    <span className="rec-col-meta">
                      {webItems.length} {webItems.length === 1 ? "result" : "results"}
                      {webProvider?.cached ? " · cached" : ""}
                    </span>
                  </div>
                  {formatProviderNotice("Web Search", webProvider) && (
                    <p className="field-hint" style={{ marginTop: "var(--space-3)" }}>
                      {formatProviderNotice("Web Search", webProvider)}
                    </p>
                  )}
                  {webItems.length > 0 && (
                    <ul className="rec-list">
                      {webItems.map((item) => (
                        <ResourceItem key={item.url} item={item} />
                      ))}
                    </ul>
                  )}
                </section>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
