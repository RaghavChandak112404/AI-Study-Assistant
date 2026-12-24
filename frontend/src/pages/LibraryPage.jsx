import React, { useCallback, useEffect, useState } from "react";
import api from "../api";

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
  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState(null);

  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");
  const [uploadWarnings, setUploadWarnings] = useState([]);
  const [uploadError, setUploadError] = useState("");

  const fetchDocuments = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const { data } = await api.get("/documents");
      setDocs(data?.data?.documents || []);
    } catch (err) {
      setError(
        err.response?.data?.error?.message || "Unable to load your documents."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  const handleUpload = async () => {
    if (!file) {
      setUploadError("Please select a PDF file first.");
      return;
    }
    setUploading(true);
    setUploadError("");
    setUploadMsg("");
    setUploadWarnings([]);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/documents", fd);
      const payload = data?.data;
      if (payload?.duplicate) {
        setUploadMsg("This PDF is already in your Library (no duplicate created).");
      } else {
        setUploadMsg("PDF uploaded and processed.");
      }
      setUploadWarnings(payload?.warnings || []);
      setFile(null);
      await fetchDocuments();
    } catch (err) {
      setUploadError(
        err.response?.data?.error?.message || "Upload failed. Please try again."
      );
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id) => {
    setBusyId(id);
    setError("");
    try {
      await api.delete(`/documents/${id}`);
      await fetchDocuments();
    } catch (err) {
      setError(
        err.response?.data?.error?.message || "Failed to delete document."
      );
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <h2 style={{ marginTop: 0 }}>My Library</h2>

      <div className="glass" style={{ padding: 16, borderRadius: 14, marginBottom: 18 }}>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => {
              setFile(e.target.files?.[0] || null);
              setUploadError("");
              setUploadMsg("");
              setUploadWarnings([]);
            }}
          />
          <button className="btn" onClick={handleUpload} disabled={uploading}>
            {uploading ? "Uploading…" : "Upload PDF"}
          </button>
        </div>
        <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 6 }}>
          PDF only · Max 10 MB · Max 100 pages · Selectable text required (no OCR yet)
        </div>
        {uploadError && (
          <div style={{ fontSize: 13, color: "#ff9b9b", marginTop: 8 }}>{uploadError}</div>
        )}
        {uploadMsg && (
          <div style={{ fontSize: 13, color: "#86efac", marginTop: 8 }}>{uploadMsg}</div>
        )}
        {uploadWarnings.length > 0 && (
          <div style={{ fontSize: 12, color: "#fbbf24", marginTop: 4 }}>
            {uploadWarnings.map((w, idx) => (
              <div key={idx}>{w.message}</div>
            ))}
          </div>
        )}
      </div>

      {error && (
        <div style={{ fontSize: 13, color: "#ff9b9b", marginBottom: 12 }}>{error}</div>
      )}

      {loading ? (
        <div style={{ color: "var(--muted)" }}>Loading documents…</div>
      ) : docs.length === 0 ? (
        <div style={{ color: "var(--muted)" }}>No uploaded documents yet.</div>
      ) : (
        <div style={{ display: "grid", gap: 12 }}>
          {docs.map((doc) => (
            <div key={doc.id} className="glass" style={{ padding: 16, borderRadius: 14 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 12,
                  flexWrap: "wrap",
                }}
              >
                <div>
                  <div style={{ fontSize: 14, fontWeight: 600 }}>{doc.filename}</div>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
                    {doc.page_count} page(s) · {formatFileSize(doc.file_size)} · Status:{" "}
                    {doc.status} · Index: {doc.index_status || "pending"}
                    {doc.chunk_count > 0 ? ` (${doc.chunk_count} chunks)` : ""} ·{" "}
                    {formatDate(doc.created_at)}
                  </div>
                  {doc.index_error_message && (
                    <div style={{ fontSize: 12, color: "#fbbf24", marginTop: 4 }}>
                      {doc.index_error_message}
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
                <button
                  className="btn"
                  style={{
                    background: "rgba(255,80,80,.25)",
                    borderColor: "rgba(255,80,80,.4)",
                  }}
                  disabled={busyId === doc.id}
                  onClick={() => handleDelete(doc.id)}
                >
                  {busyId === doc.id ? "Deleting…" : "Delete"}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
