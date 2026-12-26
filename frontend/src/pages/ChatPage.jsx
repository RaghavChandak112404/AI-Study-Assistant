import React, { useCallback, useEffect, useState } from "react";
import api from "../api";

export default function ChatPage() {
  const [docs, setDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");
  const [selectedDocId, setSelectedDocId] = useState("");

  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatError, setChatError] = useState("");
  const [result, setResult] = useState(null);

  const loadReadyDocuments = useCallback(async () => {
    setLoadingDocs(true);
    setDocsError("");
    try {
      const { data } = await api.get("/documents");
      const all = data?.data?.documents || [];
      const ready = all.filter((d) => d.status === "ready" && d.index_status === "ready");
      setDocs(ready);
      setSelectedDocId((prev) =>
        prev && ready.some((d) => d.id === prev) ? prev : ready[0]?.id || ""
      );
    } catch (err) {
      setDocsError(
        err.response?.data?.error?.message || "Unable to load your indexed documents."
      );
    } finally {
      setLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    loadReadyDocuments();
  }, [loadReadyDocuments]);

  const handleAsk = async (e) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (!selectedDocId) {
      setChatError("Please select an indexed document first.");
      return;
    }
    if (!trimmed) {
      setChatError("Please enter a question.");
      return;
    }
    setBusy(true);
    setChatError("");
    setResult(null);
    try {
      const { data } = await api.post(`/documents/${selectedDocId}/chat`, {
        question: trimmed,
      });
      setResult(data?.data || null);
    } catch (err) {
      setChatError(
        err.response?.data?.error?.message || "Unable to answer right now. Please try again."
      );
    } finally {
      setBusy(false);
    }
  };

  const selectedDoc = docs.find((d) => d.id === selectedDocId) || null;

  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Ask AI</h2>

      <div className="glass" style={{ padding: 20, borderRadius: 14, maxWidth: 780 }}>
        {loadingDocs ? (
          <div style={{ color: "var(--muted)", fontSize: 14 }}>Loading indexed documents…</div>
        ) : docsError ? (
          <div style={{ color: "#ff9b9b", fontSize: 14 }}>{docsError}</div>
        ) : docs.length === 0 ? (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>
              No indexed documents available
            </div>
            <div style={{ color: "var(--muted)", fontSize: 14 }}>
              Upload a PDF with selectable text in My Library and wait for indexing to finish
              before asking questions.
            </div>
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
                onChange={(e) => {
                  setSelectedDocId(e.target.value);
                  setResult(null);
                  setChatError("");
                }}
              >
                {docs.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename} ({d.page_count} page{d.page_count === 1 ? "" : "s"})
                  </option>
                ))}
              </select>
            </div>

            <form onSubmit={handleAsk} style={{ display: "grid", gap: 10 }}>
              <textarea
                className="input"
                rows={3}
                style={{ resize: "vertical" }}
                placeholder="Ask a question about the selected document…"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                disabled={busy}
              />
              <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? "Searching & Answering…" : "Ask Question"}
                </button>
                {selectedDoc && (
                  <span style={{ fontSize: 12, color: "var(--muted)" }}>
                    Grounded in: {selectedDoc.filename}
                  </span>
                )}
              </div>
            </form>

            {chatError && (
              <div style={{ marginTop: 14, fontSize: 13, color: "#ff9b9b" }}>{chatError}</div>
            )}

            {result && (
              <div
                style={{
                  marginTop: 18,
                  padding: 16,
                  borderRadius: 12,
                  background: "rgba(255,255,255,0.04)",
                  border: "1px solid var(--glass-border)",
                }}
              >
                <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 8 }}>
                  {result.abstained
                    ? "Insufficient evidence in this document"
                    : `Grounded in ${selectedDoc?.filename || "selected document"}`}
                </div>

                <div style={{ whiteSpace: "pre-wrap", fontSize: 14, lineHeight: 1.55 }}>
                  {result.answer}
                </div>

                {Array.isArray(result.citations) && result.citations.length > 0 && (
                  <div style={{ marginTop: 14 }}>
                    <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 6 }}>
                      Sources
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      {result.citations.map((c) => (
                        <div
                          key={c.citation_id}
                          style={{
                            fontSize: 12,
                            padding: "6px 10px",
                            borderRadius: 8,
                            background: "rgba(106,165,255,0.14)",
                            border: "1px solid rgba(106,165,255,0.28)",
                          }}
                          title={c.excerpt}
                        >
                          <strong>[{c.citation_id}]</strong> {c.filename} — Page {c.page_number}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
