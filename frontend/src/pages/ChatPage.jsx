import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowUp,
  BookMarked,
  FileText,
  FolderOpen,
  PanelLeft,
  PanelRight,
  RefreshCw,
  UploadCloud,
  X,
} from "lucide-react";
import api, {
  CHAT_MAX_QUESTION_CHARS,
  describeDocumentReadiness,
  extractApiError,
} from "../api";
import { normalizeCitations } from "../utils/citations";
import MarkdownAnswer from "../components/MarkdownAnswer.jsx";
import StatusBadge from "../components/StatusBadge.jsx";
import EmptyState from "../components/EmptyState.jsx";
import { SkeletonAnswer, SkeletonDocumentRows } from "../components/Skeleton.jsx";

const SUGGESTED_QUESTIONS = [
  "What are the main topics covered in this document?",
  "Summarize the key findings with citations.",
  "List the important terms or concepts defined here.",
];

const EXCERPT_CLAMP_THRESHOLD = 220;

export default function ChatPage({ onQuestionAsked }) {
  const nav = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedDocId = searchParams.get("doc") || "";

  const mountedRef = useRef(true);
  const streamEndRef = useRef(null);
  const sourceRefs = useRef({});
  const railTriggerRef = useRef(null);
  const sourcesTriggerRef = useRef(null);

  const [allDocs, setAllDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");
  const [selectedDocId, setSelectedDocId] = useState("");

  // In-session conversation turns for the active document (not persisted server-side).
  const [turns, setTurns] = useState([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);

  // Citation & source panel state
  const [activeTurnId, setActiveTurnId] = useState(null);
  const [activeCitationId, setActiveCitationId] = useState(null);
  const [expandedExcerpts, setExpandedExcerpts] = useState({});

  // Desktop collapse + Mobile/tablet slide-over drawers
  const [railCollapsed, setRailCollapsed] = useState(false);
  const [sourcesCollapsed, setSourcesCollapsed] = useState(false);
  const [railSheetOpen, setRailSheetOpen] = useState(false);
  const [sourcesSheetOpen, setSourcesSheetOpen] = useState(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Close mobile sheets on Escape and restore focus
  useEffect(() => {
    if (!railSheetOpen && !sourcesSheetOpen) return;
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        if (sourcesSheetOpen) {
          setSourcesSheetOpen(false);
          sourcesTriggerRef.current?.focus();
        } else if (railSheetOpen) {
          setRailSheetOpen(false);
          railTriggerRef.current?.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [railSheetOpen, sourcesSheetOpen]);

  const loadDocuments = useCallback(async (preferredId = "") => {
    setLoadingDocs(true);
    setDocsError("");
    try {
      const { data } = await api.get("/documents");
      if (!mountedRef.current) return;
      const docs = Array.isArray(data?.data?.documents) ? data.data.documents : [];
      const ready = docs.filter((d) => describeDocumentReadiness(d).readyForChat);
      setAllDocs(docs);
      setSelectedDocId((prev) => {
        if (preferredId && ready.some((d) => d.id === preferredId)) return preferredId;
        if (prev && ready.some((d) => d.id === prev)) return prev;
        return ready[0]?.id || "";
      });
    } catch (err) {
      if (!mountedRef.current) return;
      setDocsError(extractApiError(err, "Unable to load your documents."));
    } finally {
      if (mountedRef.current) setLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    loadDocuments(requestedDocId);
  }, [loadDocuments, requestedDocId]);

  const readyDocs = allDocs.filter((d) => describeDocumentReadiness(d).readyForChat);
  const unavailableDocs = allDocs.filter((d) => !describeDocumentReadiness(d).readyForChat);
  const selectedDoc = readyDocs.find((d) => d.id === selectedDocId) || null;

  const selectDocument = (docId) => {
    if (docId === selectedDocId) {
      setRailSheetOpen(false);
      return;
    }
    setSelectedDocId(docId);
    setTurns([]);
    setActiveTurnId(null);
    setActiveCitationId(null);
    setRailSheetOpen(false);
    setSearchParams({ doc: docId }, { replace: true });
  };

  const activeTurn =
    turns.find((t) => t.id === activeTurnId) ||
    [...turns].reverse().find((t) => t.citations?.length > 0) ||
    null;
  const activeSources = activeTurn?.citations || [];
  const hasAnswers = turns.length > 0;

  const handleSelectCitation = useCallback(
    (turnId, citationId) => {
      const normalizedId = String(citationId || "").toUpperCase();
      setActiveTurnId(turnId);
      setActiveCitationId(normalizedId);
      setSourcesCollapsed(false);
      if (window.innerWidth <= 980) {
        setSourcesSheetOpen(true);
      }
      window.requestAnimationFrame(() => {
        const key = `${turnId}:${normalizedId}`;
        const el = sourceRefs.current[key];
        if (el && typeof el.scrollIntoView === "function") {
          el.scrollIntoView({ behavior: "smooth", block: "nearest" });
          if (typeof el.focus === "function") el.focus({ preventScroll: true });
        }
      });
    },
    []
  );

  const submitQuestion = async (rawText) => {
    const trimmed = String(rawText ?? question).trim();
    if (!selectedDocId || !selectedDoc) return;
    if (!trimmed) return;
    if (trimmed.length > CHAT_MAX_QUESTION_CHARS) return;
    if (busy) return;

    const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setBusy(true);
    setQuestion("");

    // Append pending turn immediately for responsive feedback
    setTurns((prev) => [
      ...prev,
      { id: turnId, question: trimmed, status: "loading", citations: [] },
    ]);

    if (onQuestionAsked) {
      onQuestionAsked(trimmed, { id: selectedDoc.id, filename: selectedDoc.filename });
    }

    window.requestAnimationFrame(() => {
      streamEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    });

    try {
      const { data } = await api.post(`/documents/${selectedDocId}/chat`, {
        question: trimmed,
      });
      if (!mountedRef.current) return;
      const payload = data?.data || null;
      if (!payload || typeof payload.answer !== "string") {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === turnId
              ? {
                  ...t,
                  status: "error",
                  error: "Received an unexpected response from the server. Please try again.",
                }
              : t
          )
        );
        return;
      }

      const citations = normalizeCitations(payload.citations);
      // Enforce abstention honesty: never show an answer as grounded without valid citations.
      const isAbstained =
        Boolean(payload.abstained) ||
        (!payload.grounded && citations.length === 0) ||
        citations.length === 0;

      const updatedTurn = {
        id: turnId,
        question: trimmed,
        status: isAbstained ? "abstained" : "grounded",
        answer:
          isAbstained && !payload.abstained
            ? "I could not find sufficient information to answer that question in this document."
            : payload.answer,
        citations: isAbstained ? [] : citations,
      };

      setTurns((prev) => prev.map((t) => (t.id === turnId ? updatedTurn : t)));
      if (!isAbstained && citations.length > 0) {
        setActiveTurnId(turnId);
        setActiveCitationId(citations[0].citation_id.toUpperCase());
      }
    } catch (err) {
      if (!mountedRef.current) return;
      const status = err.response?.status;
      const code = err.response?.data?.error?.code;
      const msg = extractApiError(err, "Unable to answer right now. Please try again.");
      setTurns((prev) =>
        prev.map((t) =>
          t.id === turnId ? { ...t, status: "error", error: msg } : t
        )
      );
      if (status === 404 || code === "INDEX_UNAVAILABLE") {
        await loadDocuments("");
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    submitQuestion(question);
  };

  const handleKeyDown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      submitQuestion(question);
    }
  };

  // Loading / Error / Empty states before workspace mounts
  if (loadingDocs) {
    return (
      <div style={{ padding: "var(--space-8)", maxWidth: 820, margin: "0 auto", width: "100%" }}>
        <SkeletonDocumentRows count={3} />
      </div>
    );
  }

  if (docsError) {
    return (
      <div style={{ padding: "var(--space-8)", maxWidth: 680, margin: "0 auto", width: "100%" }}>
        <EmptyState
          tone="error"
          icon={AlertCircle}
          eyebrow="Load error"
          title="Could not open the AI Workspace"
          description={docsError}
          actions={
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => loadDocuments(requestedDocId)}
            >
              Retry
            </button>
          }
        />
      </div>
    );
  }

  if (allDocs.length === 0) {
    return (
      <div style={{ padding: "var(--space-8)", maxWidth: 680, margin: "0 auto", width: "100%" }}>
        <EmptyState
          icon={UploadCloud}
          eyebrow="AI Workspace"
          title="Upload a document to start reading"
          description="The AI Workspace answers strictly from your indexed PDFs with inline citations and source excerpts. Add a PDF in your Library first."
          actions={
            <button type="button" className="btn btn-primary" onClick={() => nav("/library")}>
              <UploadCloud size={15} aria-hidden="true" />
              <span>Go to Library</span>
            </button>
          }
        />
      </div>
    );
  }

  if (readyDocs.length === 0) {
    return (
      <div style={{ padding: "var(--space-8)", maxWidth: 720, margin: "0 auto", width: "100%" }}>
        <EmptyState
          icon={FolderOpen}
          eyebrow="Not ready yet"
          title="No indexed documents available"
          description="Your uploaded PDFs are not indexed for retrieval yet. Inspect their status in Library before opening them here."
          actions={
            <button type="button" className="btn btn-primary" onClick={() => nav("/library")}>
              Open Library
            </button>
          }
        />
        <ul className="library-list" style={{ marginTop: "var(--space-6)" }}>
          {unavailableDocs.map((d) => {
            const info = describeDocumentReadiness(d);
            return (
              <li key={d.id} className="library-row">
                <div className="library-row-main">
                  <span className="library-row-filename">{d.filename}</span>
                  <div className="library-row-note">{info.reason}</div>
                </div>
                <StatusBadge tone="warning" label={`${info.statusLabel} / ${info.indexLabel}`} />
              </li>
            );
          })}
        </ul>
      </div>
    );
  }

  const shellClass = [
    "workspace-shell",
    railCollapsed ? "rail-collapsed" : "",
    !hasAnswers || sourcesCollapsed ? "sources-collapsed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={shellClass}>
      {/* Mobile Drawer Backdrop */}
      <div
        className={`ws-sheet-backdrop ${railSheetOpen || sourcesSheetOpen ? "open" : ""}`}
        aria-hidden="true"
        onClick={() => {
          setRailSheetOpen(false);
          setSourcesSheetOpen(false);
        }}
      />

      {/* Pane 1 — Document Rail */}
      <aside
        className={`ws-rail ${railSheetOpen ? "sheet-open" : ""}`}
        aria-label="Document context rail"
      >
        <div className="ws-pane-head">
          <h2 className="ws-pane-title">Documents</h2>
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            aria-label="Close document rail"
            onClick={() => {
              setRailSheetOpen(false);
              setRailCollapsed(true);
            }}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        <div className="ws-rail-list" role="listbox" aria-label="Select active document">
          {readyDocs.map((d) => {
            const active = d.id === selectedDocId;
            return (
              <button
                key={d.id}
                type="button"
                role="option"
                aria-selected={active}
                className={`ws-doc-btn ${active ? "active" : ""}`}
                title={d.filename}
                onClick={() => selectDocument(d.id)}
              >
                <span className="ws-doc-name">{d.filename}</span>
                <span className="ws-doc-meta">
                  {d.page_count} {d.page_count === 1 ? "p." : "pp."}
                  {d.chunk_count > 0 ? ` · ${d.chunk_count} chunks` : ""}
                </span>
              </button>
            );
          })}

          {unavailableDocs.map((d) => {
            const info = describeDocumentReadiness(d);
            return (
              <button
                key={d.id}
                type="button"
                disabled
                className="ws-doc-btn"
                title={`${d.filename} — ${info.reason}`}
              >
                <span className="ws-doc-name">{d.filename}</span>
                <span className="ws-doc-meta">Unavailable · {info.indexLabel}</span>
              </button>
            );
          })}
        </div>

        <div className="ws-rail-footer">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ width: "100%", justifyContent: "flex-start" }}
            onClick={() => nav("/library")}
          >
            <FolderOpen size={14} aria-hidden="true" />
            <span>Manage in Library</span>
          </button>
        </div>
      </aside>

      {/* Pane 2 — Answer & Conversation Stream */}
      <section className="ws-center" aria-label="Grounded conversation">
        <div className="ws-toolbar">
          <div className="ws-toolbar-left">
            <button
              ref={railTriggerRef}
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              aria-label={railCollapsed ? "Show documents rail" : "Toggle documents rail"}
              onClick={() => {
                if (window.innerWidth <= 980) {
                  setRailSheetOpen((v) => !v);
                } else {
                  setRailCollapsed((v) => !v);
                }
              }}
            >
              <PanelLeft size={15} aria-hidden="true" />
            </button>
            <h1 className="ws-active-doc-heading" title={selectedDoc?.filename}>
              {selectedDoc?.filename || "AI Workspace"}
            </h1>
          </div>

          <div className="ws-toolbar-right">
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              aria-label="Refresh document list"
              onClick={() => loadDocuments(selectedDocId)}
            >
              <RefreshCw size={14} aria-hidden="true" />
            </button>
            {hasAnswers && (
              <button
                ref={sourcesTriggerRef}
                type="button"
                className="btn btn-sm"
                aria-label="Toggle source evidence panel"
                aria-pressed={!sourcesCollapsed || sourcesSheetOpen}
                onClick={() => {
                  if (window.innerWidth <= 980) {
                    setSourcesSheetOpen((v) => !v);
                  } else {
                    setSourcesCollapsed((v) => !v);
                  }
                }}
              >
                <PanelRight size={14} aria-hidden="true" />
                <span>Sources{activeSources.length > 0 ? ` (${activeSources.length})` : ""}</span>
              </button>
            )}
          </div>
        </div>

        <div className={`ws-stream ${turns.length === 0 ? "ws-stream-empty" : ""}`}>
          <div className="ws-stream-inner">
            {turns.length === 0 ? (
              <div className="ws-empty-compact">
                <div className="ws-empty-icon" aria-hidden="true">
                  <FileText size={20} strokeWidth={1.65} />
                </div>
                <div className="empty-state-eyebrow">
                  {selectedDoc
                    ? `${selectedDoc.page_count} ${selectedDoc.page_count === 1 ? "page" : "pages"} indexed`
                    : "Single-document mode"}
                </div>
                <h2 className="ws-empty-title" title={selectedDoc?.filename}>
                  Ask about {selectedDoc?.filename || "this document"}
                </h2>
                <p className="ws-empty-desc">
                  Answers use exact passages from this PDF with clickable inline citations.
                </p>
                <div className="ws-suggested-list" role="group" aria-label="Suggested questions">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      className="ws-suggested-btn"
                      disabled={busy}
                      onClick={() => submitQuestion(q)}
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              turns.map((turn) => (
                <article key={turn.id} className="ws-turn">
                  <div className="ws-turn-question">
                    <span className="ws-turn-label">Question</span>
                    <h2 className="ws-turn-question-text">{turn.question}</h2>
                  </div>

                  {turn.status === "loading" && <SkeletonAnswer />}

                  {turn.status === "error" && (
                    <div className="banner banner-error" role="alert">
                      <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
                      <div className="banner-body">
                        <div className="banner-title">Request failed</div>
                        <div className="banner-text">{turn.error}</div>
                        <div className="banner-actions">
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={busy}
                            onClick={() => submitQuestion(turn.question)}
                          >
                            Retry question
                          </button>
                        </div>
                      </div>
                    </div>
                  )}

                  {turn.status === "abstained" && (
                    <div className="banner banner-warning" role="status" aria-live="polite">
                      <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
                      <div className="banner-body">
                        <div className="banner-title">
                          Insufficient evidence in this document
                        </div>
                        <div className="banner-text">{turn.answer}</div>
                      </div>
                    </div>
                  )}

                  {turn.status === "grounded" && (
                    <>
                      <div className="ws-answer-status">
                        <StatusBadge tone="success" label="Grounded answer" />
                        <button
                          type="button"
                          className="ws-source-count-btn"
                          onClick={() =>
                            handleSelectCitation(turn.id, turn.citations[0]?.citation_id)
                          }
                        >
                          <BookMarked size={12} aria-hidden="true" />
                          <span>
                            {turn.citations.length}{" "}
                            {turn.citations.length === 1 ? "source" : "sources"}
                          </span>
                        </button>
                      </div>

                      <MarkdownAnswer
                        content={turn.answer}
                        citations={turn.citations}
                        activeCitationId={activeTurnId === turn.id ? activeCitationId : null}
                        onSelectCitation={(cid) => handleSelectCitation(turn.id, cid)}
                      />
                    </>
                  )}
                </article>
              ))
            )}
            <div ref={streamEndRef} />
          </div>
        </div>

        {/* Question Composer */}
        <div className="ws-composer-wrap">
          <form className="ws-composer-inner" onSubmit={handleSubmit}>
            <div className="ws-composer-box">
              <label htmlFor="chat-question-input" className="sr-only">
                Ask a question about {selectedDoc?.filename}
              </label>
              <textarea
                id="chat-question-input"
                className="ws-composer-textarea"
                rows={2}
                maxLength={CHAT_MAX_QUESTION_CHARS}
                placeholder={`Ask a question grounded in ${selectedDoc?.filename || "this document"}…`}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={busy}
              />
              <div className="ws-composer-bar">
                <span className="ws-composer-hint">
                  Ctrl+Enter to ask · {question.length}/{CHAT_MAX_QUESTION_CHARS} · Session-only view
                </span>
                <button
                  type="submit"
                  className="btn btn-primary btn-sm"
                  disabled={busy || !question.trim()}
                >
                  <ArrowUp size={14} aria-hidden="true" />
                  <span>{busy ? "Answering…" : "Ask"}</span>
                </button>
              </div>
            </div>
          </form>
        </div>
      </section>

      {/* Pane 3 — Source Evidence Panel (hidden until first answer exists) */}
      {hasAnswers && (
        <aside
          className={`ws-sources ${sourcesSheetOpen ? "sheet-open" : ""}`}
          aria-label="Source excerpts and citations"
        >
          <div className="ws-pane-head">
            <h2 className="ws-pane-title">
              Sources{activeSources.length > 0 ? ` (${activeSources.length})` : ""}
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              aria-label="Close source panel"
              onClick={() => {
                setSourcesSheetOpen(false);
                setSourcesCollapsed(true);
              }}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>

          <div className="ws-sources-list">
            {activeSources.length === 0 ? (
              <div className="source-empty">
                Click any inline citation marker (such as{" "}
                <span className="mono">[C1]</span>) to inspect its excerpt and page number here.
              </div>
            ) : (
              activeSources.map((c) => {
                const cidUpper = c.citation_id.toUpperCase();
                const isSelected =
                  activeTurn?.id === activeTurnId &&
                  activeCitationId?.toUpperCase() === cidUpper;
                const refKey = `${activeTurn.id}:${cidUpper}`;
                const isLong = Boolean(c.excerpt && c.excerpt.length > EXCERPT_CLAMP_THRESHOLD);
                const isExpanded = Boolean(expandedExcerpts[refKey]);

                return (
                  <div
                    key={refKey}
                    ref={(node) => {
                      if (node) sourceRefs.current[refKey] = node;
                    }}
                    tabIndex={-1}
                    className={`source-card ${isSelected ? "active" : ""}`}
                  >
                    <button
                      type="button"
                      className="source-card-select"
                      aria-pressed={isSelected}
                      onClick={() => {
                        setActiveTurnId(activeTurn.id);
                        setActiveCitationId(cidUpper);
                      }}
                    >
                      <div className="source-card-head">
                        <span className="source-card-id">[{c.citation_id}]</span>
                        <span className="source-card-page">Page {c.page_number}</span>
                      </div>
                      <div className="source-card-file" title={c.filename}>
                        {c.filename}
                      </div>
                      {c.excerpt ? (
                        <p
                          className={`source-card-excerpt ${
                            isLong && !isExpanded ? "clamped" : ""
                          }`}
                        >
                          {c.excerpt}
                        </p>
                      ) : (
                        <p
                          className="source-card-excerpt"
                          style={{ color: "var(--color-text-muted)" }}
                        >
                          No excerpt returned for this source.
                        </p>
                      )}
                    </button>

                    {isLong && (
                      <button
                        type="button"
                        className="source-excerpt-toggle"
                        aria-expanded={isExpanded}
                        onClick={() =>
                          setExpandedExcerpts((prev) => ({
                            ...prev,
                            [refKey]: !prev[refKey],
                          }))
                        }
                      >
                        {isExpanded ? "Show less" : "Show full excerpt"}
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
