import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import api, {
  describeDocumentReadiness,
  extractApiError,
  validatePdfFileClient,
} from "../api";

function formatFileSize(bytes) {
  if (typeof bytes !== "number" || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

export default function LibraryPage() {
  const nav = useNavigate();
  const fileInputRef = useRef(null);
  const mountedRef = useRef(true);

  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [statusNotice, setStatusNotice] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  const [busyId, setBusyId] = useState(null);

  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");
  const [uploadWarnings, setUploadWarnings] = useState([]);
  const [uploadError, setUploadError] = useState("");

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const fetchDocuments = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const { data } = await api.get("/documents");
      if (!mountedRef.current) return;
      setDocs(Array.isArray(data?.data?.documents) ? data.data.documents : []);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(extractApiError(err, "Unable to load your documents."));
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  const handleFileChange = (candidate) => {
    setUploadMsg("");
    setUploadWarnings([]);
    if (!candidate) {
      setFile(null);
      setUploadError("");
      return;
    }
    const validationError = validatePdfFileClient(candidate);
    if (validationError) {
      setFile(null);
      setUploadError(validationError);
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setFile(candidate);
    setUploadError("");
  };

  const handleUpload = async () => {
    const validationError = validatePdfFileClient(file);
    if (validationError) {
      setUploadError(validationError);
      return;
    }
    if (uploading) return;

    setUploading(true);
    setUploadError("");
    setUploadMsg("");
    setUploadWarnings([]);
    setStatusNotice("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/documents", fd);
      if (!mountedRef.current) return;
      const payload = data?.data;
      const readiness = describeDocumentReadiness(payload?.document);
      if (payload?.duplicate) {
        setUploadMsg("This PDF is already in your Library (no duplicate created).");
      } else if (readiness.readyForChat) {
        setUploadMsg("PDF uploaded, extracted, and indexed for chat.");
      } else {
        setUploadMsg("PDF uploaded, but search indexing is not ready yet.");
      }
      setUploadWarnings(Array.isArray(payload?.warnings) ? payload.warnings : []);
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await fetchDocuments();
    } catch (err) {
      if (!mountedRef.current) return;
      setUploadError(extractApiError(err, "Upload failed. Please try again."));
    } finally {
      if (mountedRef.current) setUploading(false);
    }
  };

  const handleDelete = async (doc) => {
    if (busyId) return;
    setBusyId(doc.id);
    setError("");
    setStatusNotice("");
    try {
      await api.delete(`/documents/${doc.id}`);
      if (!mountedRef.current) return;
      setConfirmDeleteId(null);
      setStatusNotice(`Deleted "${doc.filename}".`);
      await fetchDocuments();
    } catch (err) {
      if (!mountedRef.current) return;
      setConfirmDeleteId(null);
      if (err.response?.status === 404) {
        setStatusNotice(`"${doc.filename}" was already deleted or is no longer available.`);
        await fetchDocuments();
      } else {
        setError(extractApiError(err, "Failed to delete document. Please try again."));
      }
    } finally {
      if (mountedRef.current) setBusyId(null);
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
        <h2 style={{ margin: 0 }}>My Library</h2>
        <button type="button" className="btn" onClick={fetchDocuments} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh Library"}
        </button>
      </div>

      <section
        aria-labelledby="library-upload-heading"
        className="glass"
        style={{ padding: 16, borderRadius: 14, marginBottom: 18 }}
      >
        <h3 id="library-upload-heading" style={{ marginTop: 0, marginBottom: 8, fontSize: 15 }}>
          Upload PDF
        </h3>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <label
            htmlFor="library-pdf-input"
            style={{ fontSize: 13, color: "var(--muted)" }}
          >
            Choose PDF file:
          </label>
          <input
            id="library-pdf-input"
            ref={fileInputRef}
            type="file"
            accept="application/pdf,.pdf"
            aria-describedby={uploadError ? "library-upload-error" : "library-upload-hint"}
            disabled={uploading}
            onChange={(e) => handleFileChange(e.target.files?.[0] || null)}
          />
          <button type="button" className="btn btn-primary" onClick={handleUpload} disabled={uploading}>
            {uploading ? "Uploading & Indexing…" : "Upload PDF"}
          </button>
        </div>
        <div id="library-upload-hint" style={{ fontSize: 12, color: "var(--muted)", marginTop: 6 }}>
          PDF only · Max 10 MB · Max 100 pages · Selectable text required (no OCR)
        </div>
        {uploadError && (
          <div
            id="library-upload-error"
            role="alert"
            style={{ fontSize: 13, color: "#ff9b9b", marginTop: 8 }}
          >
            {uploadError}
          </div>
        )}
        {uploadMsg && (
          <div
            role="status"
            aria-live="polite"
            style={{ fontSize: 13, color: "#86efac", marginTop: 8 }}
          >
            {uploadMsg}
          </div>
        )}
        {uploadWarnings.length > 0 && (
          <div role="status" style={{ fontSize: 12, color: "#fbbf24", marginTop: 4 }}>
            {uploadWarnings.map((w, idx) => (
              <div key={idx}>{w.message}</div>
            ))}
          </div>
        )}
      </section>

      {statusNotice && (
        <div
          role="status"
          aria-live="polite"
          style={{ fontSize: 13, color: "#86efac", marginBottom: 12 }}
        >
          {statusNotice}
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="glass"
          style={{ padding: 14, fontSize: 13, color: "#ff9b9b", marginBottom: 12 }}
        >
          <div style={{ marginBottom: 8 }}>{error}</div>
          <button type="button" className="btn" onClick={fetchDocuments}>
            Retry
          </button>
        </div>
      )}

      {loading ? (
        <div role="status" style={{ color: "var(--muted)" }}>
          Loading documents…
        </div>
      ) : docs.length === 0 ? (
        <div className="glass" style={{ padding: 18, color: "var(--muted)", fontSize: 14 }}>
          No uploaded documents yet. Upload a PDF with selectable text above to get started.
        </div>
      ) : (
        <ul
          aria-label="Uploaded documents"
          style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 12 }}
        >
          {docs.map((doc) => {
            const info = describeDocumentReadiness(doc);
            const isDeleting = busyId === doc.id;
            const confirming = confirmDeleteId === doc.id;

            return (
              <li key={doc.id} className="glass" style={{ padding: 16, borderRadius: 14 }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 12,
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ minWidth: 220, flex: 1 }}>
                    <div style={{ fontSize: 14, fontWeight: 600 }}>{doc.filename}</div>
                    <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
                      {doc.page_count} page(s) · {formatFileSize(doc.file_size)} · Status:{" "}
                      <strong>{info.statusLabel}</strong> · Index: <strong>{info.indexLabel}</strong>
                      {doc.chunk_count > 0 ? ` (${doc.chunk_count} chunks)` : ""} ·{" "}
                      {formatDate(doc.created_at)}
                    </div>
                    {!info.readyForChat && info.reason && (
                      <div style={{ fontSize: 12, color: "#fbbf24", marginTop: 4 }}>
                        Not chat-ready: {info.reason}
                      </div>
                    )}
                    {doc.empty_page_count > 0 && (
                      <div style={{ fontSize: 12, color: "#fbbf24", marginTop: 4 }}>
                        {doc.empty_page_count} empty page(s) preserved (page{" "}
                        {(doc.empty_page_numbers || []).join(", ")})
                      </div>
                    )}
                    {doc.error_message && (
                      <div style={{ fontSize: 12, color: "#ff9b9b", marginTop: 4 }}>
                        {doc.error_message}
                      </div>
                    )}
                  </div>

                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    {info.readyForChat && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => nav(`/chat?doc=${encodeURIComponent(doc.id)}`)}
                      >
                        Ask AI
                      </button>
                    )}

                    {confirming ? (
                      <>
                        <button
                          type="button"
                          className="btn"
                          style={{
                            background: "rgba(255,80,80,.35)",
                            borderColor: "rgba(255,80,80,.55)",
                          }}
                          disabled={isDeleting}
                          onClick={() => handleDelete(doc)}
                        >
                          {isDeleting ? "Deleting…" : "Confirm Delete"}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          disabled={isDeleting}
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="btn"
                        style={{
                          background: "rgba(255,80,80,.25)",
                          borderColor: "rgba(255,80,80,.4)",
                        }}
                        disabled={Boolean(busyId)}
                        aria-label={`Delete ${doc.filename}`}
                        onClick={() => setConfirmDeleteId(doc.id)}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
