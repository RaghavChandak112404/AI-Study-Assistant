import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import api, {
  CHAT_MAX_QUESTION_CHARS,
  describeDocumentReadiness,
  extractApiError,
} from "../api";

function normalizeCitations(raw) {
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
      citation_id: c.citation_id,
      filename: c.filename,
      page_number: c.page_number,
      excerpt: typeof c.excerpt === "string" ? c.excerpt : "",
    }));
}

export default function ChatPage({ onQuestionAsked }) {
  const nav = useNavigate();
  const [searchParams] = useSearchParams();
  const requestedDocId = searchParams.get("doc") || "";
  const mountedRef = useRef(true);

  const [allDocs, setAllDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");
  const [selectedDocId, setSelectedDocId] = useState("");

  const [question, setQuestion] = useState("");
  const [lastAsked, setLastAsked] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadDocuments = useCallback(
    async (preferredId = "") => {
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
    },
    []
  );

  useEffect(() => {
    loadDocuments(requestedDocId);
  }, [loadDocuments, requestedDocId]);

  const readyDocs = allDocs.filter((d) => describeDocumentReadiness(d).readyForChat);
  const unavailableDocs = allDocs.filter((d) => !describeDocumentReadiness(d).readyForChat);
  const selectedDoc = readyDocs.find((d) => d.id === selectedDocId) || null;

  const submitQuestion = async (rawText) => {
    const trimmed = String(rawText ?? question).trim();
    if (!selectedDocId || !selectedDoc) {
      setChatError("Please select an indexed, chat-ready document first.");
      return;
    }
    if (!trimmed) {
      setChatError("Please enter a question.");
      return;
    }
    if (trimmed.length > CHAT_MAX_QUESTION_CHARS) {
      setChatError(`Question must not exceed ${CHAT_MAX_QUESTION_CHARS} characters.`);
      return;
    }
    if (busy) return;

    setBusy(true);
    setChatError("");
    setResult(null);
    setLastAsked(trimmed);
    if (onQuestionAsked) onQuestionAsked(trimmed);
    try {
      const { data } = await api.post(`/documents/${selectedDocId}/chat`, {
        question: trimmed,
      });
      if (!mountedRef.current) return;
      const payload = data?.data || null;
      if (!payload || typeof payload.answer !== "string") {
        setChatError("Received an unexpected response from the server. Please try again.");
        return;
      }
      const citations = normalizeCitations(payload.citations);
      // Preserve abstention safety: never present an answer as grounded without valid citations.
      const isAbstained = Boolean(payload.abstained) || (!payload.grounded && citations.length === 0) || citations.length === 0;
      setResult({
        answer: isAbstained && !payload.abstained
          ? "I could not find sufficient information to answer that question in this document."
          : payload.answer,
        abstained: isAbstained,
        grounded: !isAbstained && Boolean(payload.grounded),
        citations: isAbstained ? [] : citations,
      });
    } catch (err) {
      if (!mountedRef.current) return;
      const status = err.response?.status;
      const code = err.response?.data?.error?.code;
      setChatError(extractApiError(err, "Unable to answer right now. Please try again."));
      if (status === 404 || code === "INDEX_UNAVAILABLE") {
        // Selected document was deleted or became unindexed; reconcile document list.
        await loadDocuments("");
      }
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  };

  const handleAsk = async (e) => {
    e.preventDefault();
    await submitQuestion(question);
  };

  const handleKeyDown = (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      submitQuestion(question);
    }
  };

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
        <h2 style={{ margin: 0 }}>Ask AI</h2>
        <button type="button" className="btn" onClick={() => loadDocuments(selectedDocId)} disabled={loadingDocs}>
          {loadingDocs ? "Refreshing…" : "Refresh Documents"}
        </button>
      </div>

      <section className="glass" style={{ padding: 20, borderRadius: 14, maxWidth: 800 }}>
        {loadingDocs ? (
          <div role="status" style={{ color: "var(--muted)", fontSize: 14 }}>
            Loading your documents…
          </div>
        ) : docsError ? (
          <div role="alert" style={{ fontSize: 14 }}>
            <div style={{ color: "#ff9b9b", marginBottom: 10 }}>{docsError}</div>
            <button type="button" className="btn" onClick={() => loadDocuments(requestedDocId)}>
              Retry
            </button>
          </div>
        ) : allDocs.length === 0 ? (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>No documents uploaded yet</div>
            <div style={{ color: "var(--muted)", fontSize: 14, marginBottom: 12 }}>
              Upload a PDF with selectable text in My Library first to ask grounded questions.
            </div>
            <button type="button" className="btn btn-primary" onClick={() => nav("/library")}>
              Go to My Library
            </button>
          </div>
        ) : readyDocs.length === 0 ? (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>
              No indexed documents available for chat
            </div>
            <div style={{ color: "var(--muted)", fontSize: 14, marginBottom: 12 }}>
              Your uploaded documents are not ready for search yet. Check their status in My Library.
            </div>
            <ul style={{ margin: "0 0 12px 18px", padding: 0, fontSize: 13, color: "#fbbf24" }}>
              {unavailableDocs.map((d) => {
                const info = describeDocumentReadiness(d);
                return (
                  <li key={d.id}>
                    {d.filename} — {info.statusLabel} / Index: {info.indexLabel} ({info.reason})
                  </li>
                );
              })}
            </ul>
            <button type="button" className="btn btn-primary" onClick={() => nav("/library")}>
              Open My Library
            </button>
          </div>
        ) : (
          <>
            <div style={{ marginBottom: 14 }}>
              <label
                htmlFor="chat-doc-select"
                style={{ display: "block", fontSize: 12, color: "var(--muted)", marginBottom: 6 }}
              >
                Document (single-document grounded chat)
              </label>
              <select
                id="chat-doc-select"
                className="input"
                value={selectedDocId}
                disabled={busy}
                onChange={(e) => {
                  setSelectedDocId(e.target.value);
                  setResult(null);
                  setLastAsked("");
                  setChatError("");
                }}
              >
                {readyDocs.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename} ({d.page_count} page{d.page_count === 1 ? "" : "s"}) — Ready
                  </option>
                ))}
                {unavailableDocs.map((d) => {
                  const info = describeDocumentReadiness(d);
                  return (
                    <option key={d.id} value={d.id} disabled>
                      {d.filename} — Unavailable ({info.statusLabel} / Index: {info.indexLabel})
                    </option>
                  );
                })}
              </select>
              {unavailableDocs.length > 0 && (
                <div style={{ fontSize: 12, color: "#fbbf24", marginTop: 6 }}>
                  {unavailableDocs.length} document(s) are disabled because they are not fully indexed yet.
                </div>
              )}
            </div>

            <form onSubmit={handleAsk} style={{ display: "grid", gap: 10 }}>
              <label
                htmlFor="chat-question-input"
                style={{ fontSize: 12, color: "var(--muted)" }}
              >
                Your question (max {CHAT_MAX_QUESTION_CHARS} characters · Ctrl+Enter to submit)
              </label>
              <textarea
                id="chat-question-input"
                className="input"
                rows={3}
                maxLength={CHAT_MAX_QUESTION_CHARS}
                style={{ resize: "vertical" }}
                placeholder="Ask a question about the selected document…"
                aria-describedby={chatError ? "chat-error-msg" : "chat-char-count"}
                value={question}
                onChange={(e) => {
                  setQuestion(e.target.value);
                  if (chatError) setChatError("");
                }}
                onKeyDown={handleKeyDown}
                disabled={busy}
              />
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 10,
                  flexWrap: "wrap",
                }}
              >
                <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                  <button type="submit" className="btn btn-primary" disabled={busy}>
                    {busy ? "Searching & Answering…" : "Ask Question"}
                  </button>
                  {selectedDoc && (
                    <span style={{ fontSize: 12, color: "var(--muted)" }}>
                      Grounded in: {selectedDoc.filename}
                    </span>
                  )}
                </div>
                <span id="chat-char-count" style={{ fontSize: 12, color: "var(--muted)" }}>
                  {question.length}/{CHAT_MAX_QUESTION_CHARS}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--muted)" }}>
                Note: Single-turn answers only — chat history is not saved across refreshes.
              </div>
            </form>

            {busy && (
              <div role="status" aria-live="polite" style={{ marginTop: 14, fontSize: 13, color: "var(--muted)" }}>
                Searching relevant passages and verifying citations…
              </div>
            )}

            {chatError && (
              <div
                id="chat-error-msg"
                role="alert"
                style={{
                  marginTop: 14,
                  padding: 12,
                  borderRadius: 10,
                  background: "rgba(255,80,80,0.12)",
                  border: "1px solid rgba(255,80,80,0.35)",
                  fontSize: 13,
                  color: "#ff9b9b",
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Request failed (technical error)</div>
                <div style={{ marginBottom: 8 }}>{chatError}</div>
                {question.trim() && !busy && (
                  <button type="button" className="btn" onClick={() => submitQuestion(question)}>
                    Retry Question
                  </button>
                )}
              </div>
            )}

            {result && (
              <div
                role="status"
                aria-live="polite"
                style={{
                  marginTop: 18,
                  padding: 16,
                  borderRadius: 12,
                  background: result.abstained
                    ? "rgba(251,191,36,0.08)"
                    : "rgba(255,255,255,0.04)",
                  border: result.abstained
                    ? "1px solid rgba(251,191,36,0.35)"
                    : "1px solid var(--glass-border)",
                }}
              >
                {lastAsked && (
                  <div style={{ marginBottom: 12, paddingBottom: 10, borderBottom: "1px solid var(--glass-border)" }}>
                    <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 2 }}>Question</div>
                    <div style={{ fontSize: 14, whiteSpace: "pre-wrap" }}>{lastAsked}</div>
                  </div>
                )}

                <div
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    color: result.abstained ? "#fbbf24" : "#86efac",
                    marginBottom: 8,
                  }}
                >
                  {result.abstained
                    ? "Abstained — insufficient evidence in this document"
                    : `Grounded answer — ${selectedDoc?.filename || "selected document"}`}
                </div>

                <div style={{ whiteSpace: "pre-wrap", fontSize: 14, lineHeight: 1.55 }}>
                  {result.answer}
                </div>

                {result.citations.length > 0 && (
                  <div style={{ marginTop: 14 }}>
                    <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 6 }}>
                      Sources
                    </div>
                    <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
                      {result.citations.map((c) => (
                        <li
                          key={c.citation_id}
                          style={{
                            fontSize: 12,
                            padding: "8px 10px",
                            borderRadius: 8,
                            background: "rgba(106,165,255,0.14)",
                            border: "1px solid rgba(106,165,255,0.28)",
                          }}
                        >
                          <div>
                            <strong>[{c.citation_id}]</strong> {c.filename} — Page {c.page_number}
                          </div>
                          {c.excerpt && (
                            <div
                              style={{
                                marginTop: 4,
                                color: "var(--muted)",
                                whiteSpace: "pre-wrap",
                                lineHeight: 1.4,
                              }}
                            >
                              {c.excerpt}
                            </div>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
