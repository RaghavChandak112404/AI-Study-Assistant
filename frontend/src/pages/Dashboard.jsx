import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api, {
  describeDocumentReadiness,
  extractApiError,
  validatePdfFileClient,
} from "../api";

export default function Dashboard() {
  const nav = useNavigate();
  const fileInputRef = useRef(null);
  const mountedRef = useRef(true);

  const [docs, setDocs] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(true);
  const [docsError, setDocsError] = useState("");

  const [drag, setDrag] = useState(false);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const fetchDocuments = useCallback(async () => {
    setLoadingDocs(true);
    setDocsError("");
    try {
      const { data } = await api.get("/documents");
      if (!mountedRef.current) return;
      setDocs(Array.isArray(data?.data?.documents) ? data.data.documents : []);
    } catch (err) {
      if (!mountedRef.current) return;
      setDocsError(extractApiError(err, "Unable to load your document summary."));
    } finally {
      if (mountedRef.current) setLoadingDocs(false);
    }
  }, []);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  const selectFile = (candidate) => {
    setResult(null);
    if (!candidate) {
      setFile(null);
      setError("");
      return;
    }
    const validationError = validatePdfFileClient(candidate);
    if (validationError) {
      setFile(null);
      setError(validationError);
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setFile(candidate);
    setError("");
  };

  const onDrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setDrag(false);
    const f = e.dataTransfer.files?.[0];
    if (f) selectFile(f);
  };

  const onUpload = async () => {
    const validationError = validatePdfFileClient(file);
    if (validationError) {
      setError(validationError);
      return;
    }
    if (busy) return;

    setBusy(true);
    setError("");
    setResult(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/documents", fd);
      if (!mountedRef.current) return;
      setResult(data?.data || null);
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await fetchDocuments();
    } catch (err) {
      if (!mountedRef.current) return;
      setError(extractApiError(err, "Upload failed. Please try again."));
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  };

  const totalCount = docs.length;
  const chatReadyCount = docs.filter((d) => describeDocumentReadiness(d).readyForChat).length;
  const notUsableCount = totalCount - chatReadyCount;
  const recentDocs = docs.slice(0, 3);
  const uploadedReadiness = result?.document ? describeDocumentReadiness(result.document) : null;

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <h2 style={{ margin: 0 }}>Dashboard</h2>

      {/* Honest Document Overview from existing GET /documents */}
      <section aria-labelledby="overview-heading" style={{ display: "grid", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
          <h3 id="overview-heading" style={{ margin: 0, fontSize: 15 }}>
            Document Overview
          </h3>
          <button type="button" className="btn" onClick={fetchDocuments} disabled={loadingDocs}>
            {loadingDocs ? "Refreshing…" : "Refresh"}
          </button>
        </div>

        {loadingDocs ? (
          <div className="glass" style={{ padding: 16, color: "var(--muted)", fontSize: 14 }} role="status">
            Loading your documents…
          </div>
        ) : docsError ? (
          <div className="glass" style={{ padding: 16, fontSize: 14 }} role="alert">
            <div style={{ color: "#ff9b9b", marginBottom: 8 }}>{docsError}</div>
            <button type="button" className="btn" onClick={fetchDocuments}>
              Retry
            </button>
          </div>
        ) : (
          <>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
                gap: 12,
              }}
            >
              <div className="glass" style={{ padding: 16 }}>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Total Documents</div>
                <div style={{ fontSize: 26, fontWeight: 700, marginTop: 4 }}>{totalCount}</div>
              </div>
              <div className="glass" style={{ padding: 16 }}>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Ready for Chat (Indexed)</div>
                <div style={{ fontSize: 26, fontWeight: 700, marginTop: 4 }}>{chatReadyCount}</div>
              </div>
              <div className="glass" style={{ padding: 16 }}>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>Not Chat-Ready</div>
                <div style={{ fontSize: 26, fontWeight: 700, marginTop: 4 }}>{notUsableCount}</div>
              </div>
            </div>

            {recentDocs.length > 0 && (
              <div className="glass" style={{ padding: 16 }}>
                <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 10 }}>Recent Documents</div>
                <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
                  {recentDocs.map((doc) => {
                    const info = describeDocumentReadiness(doc);
                    return (
                      <li
                        key={doc.id}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 12,
                          flexWrap: "wrap",
                          fontSize: 13,
                        }}
                      >
                        <div>
                          <span style={{ fontWeight: 600 }}>{doc.filename}</span>{" "}
                          <span style={{ color: "var(--muted)" }}>
                            · {doc.page_count} page{doc.page_count === 1 ? "" : "s"} · {info.statusLabel} /{" "}
                            Index: {info.indexLabel}
                          </span>
                        </div>
                        {info.readyForChat ? (
                          <button
                            type="button"
                            className="btn"
                            onClick={() => nav(`/chat?doc=${encodeURIComponent(doc.id)}`)}
                          >
                            Ask AI
                          </button>
                        ) : (
                          <button type="button" className="btn" onClick={() => nav("/library")}>
                            View in Library
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </>
        )}
      </section>

      {/* PDF Upload */}
      <section
        aria-labelledby="upload-heading"
        className={`glass dropzone ${drag ? "drag" : ""}`}
        onDragEnter={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          setDrag(false);
        }}
        onDrop={onDrop}
      >
        <div style={{ textAlign: "center" }}>
          <h3 id="upload-heading" style={{ fontWeight: 600, marginTop: 0, marginBottom: 8 }}>
            Upload a PDF
          </h3>
          <div style={{ color: "var(--muted)", fontSize: 14, marginBottom: 12 }}>
            Drag & drop here or choose a PDF with selectable text (max 10 MB, max 100 pages, no OCR).
          </div>
          <label
            htmlFor="dashboard-pdf-input"
            style={{ display: "block", fontSize: 12, color: "var(--muted)", marginBottom: 6 }}
          >
            Select PDF file
          </label>
          <input
            id="dashboard-pdf-input"
            ref={fileInputRef}
            type="file"
            accept="application/pdf,.pdf"
            aria-describedby={error ? "dashboard-upload-error" : undefined}
            disabled={busy}
            onChange={(e) => selectFile(e.target.files?.[0] || null)}
          />
          <div style={{ marginTop: 10, fontSize: 12, color: "var(--muted)" }}>
            {file ? `Selected: ${file.name}` : "No file chosen"}
          </div>
          <button
            type="button"
            className="btn btn-primary"
            style={{ marginTop: 16 }}
            onClick={onUpload}
            disabled={busy}
          >
            {busy ? "Uploading & Indexing…" : "Upload PDF"}
          </button>

          {error && (
            <div
              id="dashboard-upload-error"
              role="alert"
              style={{ marginTop: 12, fontSize: 13, color: "#ff9b9b" }}
            >
              {error}
            </div>
          )}

          {result?.document && (
            <div
              role="status"
              aria-live="polite"
              style={{
                marginTop: 16,
                padding: 12,
                borderRadius: 10,
                background: "rgba(255,255,255,0.04)",
                textAlign: "left",
                maxWidth: 500,
                marginLeft: "auto",
                marginRight: "auto",
              }}
            >
              <div style={{ fontWeight: 600, fontSize: 14 }}>
                {result.duplicate
                  ? "This PDF is already in your Library (no duplicate created)."
                  : uploadedReadiness?.readyForChat
                  ? "PDF uploaded, extracted, and indexed for chat."
                  : "PDF uploaded, but search indexing is not ready yet."}
              </div>
              <div style={{ fontSize: 13, color: "var(--muted)", marginTop: 4 }}>
                {result.document.filename} · {result.document.page_count} page(s) · Status:{" "}
                {uploadedReadiness?.statusLabel} · Index: {uploadedReadiness?.indexLabel}
              </div>
              {Array.isArray(result.warnings) && result.warnings.length > 0 && (
                <div style={{ marginTop: 6, fontSize: 12, color: "#fbbf24" }}>
                  {result.warnings.map((w, idx) => (
                    <div key={idx}>{w.message}</div>
                  ))}
                </div>
              )}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
                <button type="button" className="btn" onClick={() => nav("/library")}>
                  Open Library
                </button>
                {uploadedReadiness?.readyForChat && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => nav(`/chat?doc=${encodeURIComponent(result.document.id)}`)}
                  >
                    Ask AI
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
