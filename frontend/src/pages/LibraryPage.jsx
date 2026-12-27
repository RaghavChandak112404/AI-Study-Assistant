import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Download,
  FileText,
  FolderOpen,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import api, {
  describeDocumentReadiness,
  extractApiError,
  validatePdfFileClient,
} from "../api";
import PageHeader from "../components/PageHeader.jsx";
import StatusBadge from "../components/StatusBadge.jsx";
import EmptyState from "../components/EmptyState.jsx";
import { SkeletonDocumentRows } from "../components/Skeleton.jsx";

function formatFileSize(bytes) {
  if (typeof bytes !== "number" || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function getBadgeProps(info) {
  if (info.readyForChat) return { tone: "success", label: "Ready · Indexed" };
  if (info.statusLabel === "Failed" || info.indexLabel === "Failed") {
    return { tone: "error", label: info.indexLabel === "Failed" ? "Index failed" : "Failed" };
  }
  if (info.statusLabel === "Deleting") return { tone: "warning", label: "Deleting" };
  if (
    info.statusLabel === "Uploading" ||
    info.statusLabel === "Processing" ||
    info.indexLabel === "Indexing"
  ) {
    return { tone: "pending", label: info.indexLabel === "Indexing" ? "Indexing" : info.statusLabel };
  }
  return { tone: "warning", label: info.statusLabel };
}

function parseDownloadFilename(contentDisposition, fallback) {
  if (typeof contentDisposition !== "string" || !contentDisposition) return fallback;
  const utfMatch = contentDisposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (utfMatch && utfMatch[1]) {
    try {
      return decodeURIComponent(utfMatch[1].trim().replace(/^["']|["']$/g, ""));
    } catch {
      // fall through
    }
  }
  const plainMatch = contentDisposition.match(/filename="?([^";]+)"?/i);
  if (plainMatch && plainMatch[1]) {
    return plainMatch[1].trim();
  }
  return fallback;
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
  const [downloadingId, setDownloadingId] = useState(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [readinessFilter, setReadinessFilter] = useState("all");

  // Upload lifecycle: idle | selected | uploading | processing | success | error
  const [drag, setDrag] = useState(false);
  const [file, setFile] = useState(null);
  const [uploadStage, setUploadStage] = useState("idle");
  const [uploadPercent, setUploadPercent] = useState(0);
  const [uploadResult, setUploadResult] = useState(null);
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

  const isUploadBusy = uploadStage === "uploading" || uploadStage === "processing";

  const clearSelectedFile = () => {
    setFile(null);
    setUploadError("");
    setUploadResult(null);
    setUploadPercent(0);
    setUploadStage("idle");
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleSelectCandidate = (candidate) => {
    setUploadResult(null);
    setUploadPercent(0);
    if (!candidate) {
      clearSelectedFile();
      return;
    }
    const validationError = validatePdfFileClient(candidate);
    if (validationError) {
      setFile(null);
      setUploadError(validationError);
      setUploadStage("error");
      if (fileInputRef.current) fileInputRef.current.value = "";
      return;
    }
    setFile(candidate);
    setUploadError("");
    setUploadStage("selected");
  };

  const handleDrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setDrag(false);
    if (isUploadBusy) return;
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) handleSelectCandidate(dropped);
  };

  const handleUpload = async () => {
    const validationError = validatePdfFileClient(file);
    if (validationError) {
      setUploadError(validationError);
      setUploadStage("error");
      return;
    }
    if (isUploadBusy) return;

    setUploadStage("uploading");
    setUploadPercent(0);
    setUploadError("");
    setUploadResult(null);
    setStatusNotice("");

    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/documents", fd, {
        onUploadProgress: (evt) => {
          if (!mountedRef.current || !evt.total) return;
          const pct = Math.min(100, Math.round((evt.loaded / evt.total) * 100));
          setUploadPercent(pct);
          if (pct >= 100) {
            setUploadStage("processing");
          }
        },
      });
      if (!mountedRef.current) return;
      setUploadResult(data?.data || null);
      setUploadStage("success");
      setFile(null);
      setUploadPercent(100);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await fetchDocuments();
    } catch (err) {
      if (!mountedRef.current) return;
      setUploadError(extractApiError(err, "Upload failed. Please try again."));
      setUploadStage("error");
    }
  };

  const handleDownload = async (doc) => {
    if (downloadingId || busyId === doc.id) return;
    setDownloadingId(doc.id);
    setError("");
    setStatusNotice("");
    try {
      const response = await api.get(`/documents/${doc.id}/download`, {
        responseType: "blob",
      });
      if (!mountedRef.current) return;
      const blob = new Blob([response.data], { type: "application/pdf" });
      const filename = parseDownloadFilename(
        response.headers?.["content-disposition"],
        doc.filename || "document.pdf"
      );
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
      setStatusNotice(`Downloaded "${filename}".`);
    } catch (err) {
      if (!mountedRef.current) return;
      let msg = "Unable to download this PDF. Please try again.";
      const data = err?.response?.data;
      if (data instanceof Blob) {
        try {
          const text = await data.text();
          const parsed = JSON.parse(text);
          if (parsed?.error?.message) msg = parsed.error.message;
        } catch {
          // keep fallback message
        }
      } else {
        msg = extractApiError(err, msg);
      }
      setError(msg);
      if (err?.response?.status === 404) {
        await fetchDocuments();
      }
    } finally {
      if (mountedRef.current) setDownloadingId(null);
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

  const readyCount = useMemo(
    () => docs.filter((d) => describeDocumentReadiness(d).readyForChat).length,
    [docs]
  );
  const attentionCount = docs.length - readyCount;

  const filteredDocs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return docs.filter((doc) => {
      const info = describeDocumentReadiness(doc);
      if (readinessFilter === "ready" && !info.readyForChat) return false;
      if (readinessFilter === "attention" && info.readyForChat) return false;
      if (q && !String(doc.filename || "").toLowerCase().includes(q)) return false;
      return true;
    });
  }, [docs, searchQuery, readinessFilter]);

  const uploadedDoc = uploadResult?.document || null;
  const uploadedInfo = uploadedDoc ? describeDocumentReadiness(uploadedDoc) : null;

  return (
    <div className="enter-rise">
      <PageHeader
        eyebrow="Collection"
        title="Library"
        subtitle="Upload PDFs with selectable text, inspect indexing status, and launch documents directly into the AI Workspace."
        actions={
          <button
            type="button"
            className="btn"
            onClick={fetchDocuments}
            disabled={loading}
          >
            <RefreshCw size={14} className={loading ? "spin" : ""} aria-hidden="true" />
            <span>{loading ? "Refreshing" : "Refresh"}</span>
          </button>
        }
      />

      {/* Designed Upload Lifecycle */}
      <section
        aria-label="Upload PDF document"
        className={`upload-zone ${drag ? "drag" : ""}`}
        onDragEnter={(e) => {
          e.preventDefault();
          if (!isUploadBusy) setDrag(true);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          if (!isUploadBusy) setDrag(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          setDrag(false);
        }}
        onDrop={handleDrop}
      >
        <input
          id="library-pdf-input"
          ref={fileInputRef}
          type="file"
          accept="application/pdf,.pdf"
          className="sr-only"
          disabled={isUploadBusy}
          onChange={(e) => handleSelectCandidate(e.target.files?.[0] || null)}
        />

        {!file && !isUploadBusy ? (
          <div className="upload-zone-inner">
            <div className="upload-zone-copy">
              <div className="upload-zone-icon" aria-hidden="true">
                <UploadCloud size={19} strokeWidth={1.7} />
              </div>
              <div>
                <p className="upload-zone-title">
                  {drag ? "Drop your PDF to stage it" : "Drag and drop a PDF, or browse from disk"}
                </p>
                <p className="upload-zone-meta">
                  PDF only · Max 10 MB · Max 100 pages · Selectable text required (no OCR)
                </p>
              </div>
            </div>
            <label
              htmlFor="library-pdf-input"
              className="btn btn-primary"
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
            >
              <UploadCloud size={14} aria-hidden="true" />
              <span>Browse PDF</span>
            </label>
          </div>
        ) : (
          <div>
            <div className="upload-preview-card">
              <div className="upload-preview-file">
                <div className="upload-zone-icon" aria-hidden="true">
                  {isUploadBusy ? (
                    <Loader2 size={18} className="spin" />
                  ) : (
                    <FileText size={18} strokeWidth={1.7} />
                  )}
                </div>
                <div style={{ minWidth: 0 }}>
                  <div className="upload-preview-name">{file?.name}</div>
                  <div className="upload-preview-sub">
                    {formatFileSize(file?.size)}
                    {uploadStage === "uploading" && ` · Uploading (${uploadPercent}%)`}
                    {uploadStage === "processing" && " · Extracting pages & building FAISS index…"}
                    {uploadStage === "selected" && " · Ready to upload & index"}
                  </div>
                </div>
              </div>

              <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleUpload}
                  disabled={isUploadBusy}
                >
                  {uploadStage === "uploading"
                    ? "Uploading…"
                    : uploadStage === "processing"
                    ? "Indexing…"
                    : "Upload & Index"}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  disabled={isUploadBusy}
                  onClick={clearSelectedFile}
                >
                  <X size={14} aria-hidden="true" />
                  <span>Remove</span>
                </button>
              </div>
            </div>

            {isUploadBusy && (
              <div
                className="upload-progress-track"
                role="progressbar"
                aria-label={
                  uploadStage === "uploading"
                    ? "Upload progress"
                    : "Extracting and indexing document"
                }
                aria-valuenow={uploadStage === "uploading" ? uploadPercent : undefined}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className={`upload-progress-fill ${
                    uploadStage === "processing" ? "upload-progress-indeterminate" : ""
                  }`}
                  style={
                    uploadStage === "uploading" ? { width: `${uploadPercent}%` } : undefined
                  }
                />
              </div>
            )}
          </div>
        )}

        {uploadStage === "error" && uploadError && (
          <div className="banner banner-error" role="alert" style={{ marginTop: "var(--space-4)" }}>
            <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
            <div className="banner-body">
              <div className="banner-title">Upload could not be completed</div>
              <div className="banner-text">{uploadError}</div>
              {file && (
                <div className="banner-actions">
                  <button type="button" className="btn btn-sm" onClick={handleUpload}>
                    Retry upload
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {uploadStage === "success" && uploadedDoc && (
          <div
            className={`banner ${uploadedInfo?.readyForChat ? "banner-success" : "banner-warning"}`}
            role="status"
            aria-live="polite"
            style={{ marginTop: "var(--space-4)" }}
          >
            <CheckCircle2 className="banner-icon" size={16} aria-hidden="true" />
            <div className="banner-body">
              <div className="banner-title">
                {uploadResult.duplicate
                  ? "Already in your Library — no duplicate created"
                  : uploadedInfo?.readyForChat
                  ? "Uploaded, extracted, and indexed for chat"
                  : "Uploaded, but search indexing is not ready yet"}
              </div>
              <div className="banner-text">
                {uploadedDoc.filename} · {uploadedDoc.page_count}{" "}
                {uploadedDoc.page_count === 1 ? "page" : "pages"}
              </div>
              {Array.isArray(uploadResult.warnings) && uploadResult.warnings.length > 0 && (
                <div className="banner-muted">
                  {uploadResult.warnings.map((w, idx) => (
                    <div key={idx}>{w.message}</div>
                  ))}
                </div>
              )}
              <div className="banner-actions">
                {uploadedInfo?.readyForChat && (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => nav(`/chat?doc=${encodeURIComponent(uploadedDoc.id)}`)}
                  >
                    <span>Open in AI Workspace</span>
                    <ArrowRight size={13} aria-hidden="true" />
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setUploadStage("idle")}
                >
                  Dismiss
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {statusNotice && (
        <div
          className="banner banner-success"
          role="status"
          aria-live="polite"
          style={{ marginBottom: "var(--space-4)" }}
        >
          <CheckCircle2 className="banner-icon" size={16} aria-hidden="true" />
          <div className="banner-body">{statusNotice}</div>
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            aria-label="Dismiss notice"
            onClick={() => setStatusNotice("")}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}

      {error && (
        <div
          className="banner banner-error"
          role="alert"
          style={{ marginBottom: "var(--space-4)" }}
        >
          <AlertCircle className="banner-icon" size={16} aria-hidden="true" />
          <div className="banner-body">
            <div>{error}</div>
            <div className="banner-actions">
              <button type="button" className="btn btn-sm" onClick={fetchDocuments}>
                Retry
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Search & Filter Toolbar */}
      {!loading && docs.length > 0 && (
        <div className="library-toolbar">
          <div className="library-search-wrap">
            <Search size={14} className="library-search-icon" aria-hidden="true" />
            <label htmlFor="library-search" className="sr-only">
              Filter documents by filename
            </label>
            <input
              id="library-search"
              type="text"
              className="input library-search-input"
              placeholder="Filter by filename…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
          </div>

          <div className="library-filter-pills" role="group" aria-label="Filter by indexing status">
            <button
              type="button"
              className={`filter-pill ${readinessFilter === "all" ? "active" : ""}`}
              aria-pressed={readinessFilter === "all"}
              onClick={() => setReadinessFilter("all")}
            >
              All ({docs.length})
            </button>
            <button
              type="button"
              className={`filter-pill ${readinessFilter === "ready" ? "active" : ""}`}
              aria-pressed={readinessFilter === "ready"}
              onClick={() => setReadinessFilter("ready")}
            >
              Indexed ({readyCount})
            </button>
            <button
              type="button"
              className={`filter-pill ${readinessFilter === "attention" ? "active" : ""}`}
              aria-pressed={readinessFilter === "attention"}
              onClick={() => setReadinessFilter("attention")}
            >
              Needs attention ({attentionCount})
            </button>
          </div>
        </div>
      )}

      {/* List States */}
      {loading ? (
        <SkeletonDocumentRows count={4} />
      ) : docs.length === 0 ? (
        <EmptyState
          icon={FolderOpen}
          eyebrow="Empty library"
          title="No documents uploaded yet"
          description="Drop a PDF above to extract its pages and build a private search index. Scanned image-only PDFs are rejected since OCR is not enabled."
        />
      ) : filteredDocs.length === 0 ? (
        <EmptyState
          icon={Search}
          eyebrow="No matches"
          title="No documents match your filter"
          description="Adjust your filename query or switch the status filter back to view all documents."
          actions={
            <button
              type="button"
              className="btn"
              onClick={() => {
                setSearchQuery("");
                setReadinessFilter("all");
              }}
            >
              Clear filters
            </button>
          }
        />
      ) : (
        <ul className="library-list" aria-label="Uploaded documents">
          {filteredDocs.map((doc) => {
            const info = describeDocumentReadiness(doc);
            const badge = getBadgeProps(info);
            const isDeleting = busyId === doc.id;
            const confirming = confirmDeleteId === doc.id;

            return (
              <li
                key={doc.id}
                className={`library-row ${isDeleting ? "deleting" : ""}`}
              >
                <div className="library-row-main">
                  <div className="library-row-title-line">
                    <span className="library-row-filename">{doc.filename}</span>
                    <StatusBadge tone={badge.tone} label={badge.label} />
                  </div>

                  <div className="library-row-meta">
                    <span>
                      {doc.page_count} {doc.page_count === 1 ? "page" : "pages"}
                    </span>
                    <span aria-hidden="true">·</span>
                    <span>{formatFileSize(doc.file_size)}</span>
                    {doc.chunk_count > 0 && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>{doc.chunk_count} chunks</span>
                      </>
                    )}
                    {doc.created_at && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>{formatDate(doc.created_at)}</span>
                      </>
                    )}
                  </div>

                  {!info.readyForChat && info.reason && (
                    <div className="library-row-note">
                      Not chat-ready: {info.reason}
                    </div>
                  )}
                  {doc.empty_page_count > 0 && (
                    <div className="library-row-note">
                      {doc.empty_page_count} empty {doc.empty_page_count === 1 ? "page" : "pages"} preserved (p.{" "}
                      {(doc.empty_page_numbers || []).join(", ")})
                    </div>
                  )}
                  {doc.error_message && (
                    <div className="library-row-error">{doc.error_message}</div>
                  )}
                </div>

                <div className="library-row-actions">
                  {info.readyForChat && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={isDeleting}
                      onClick={() => nav(`/chat?doc=${encodeURIComponent(doc.id)}`)}
                    >
                      <span>Ask AI</span>
                      <ArrowRight size={13} aria-hidden="true" />
                    </button>
                  )}

                  {doc.status === "ready" && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={isDeleting || Boolean(downloadingId)}
                      aria-label={`Download ${doc.filename}`}
                      onClick={() => handleDownload(doc)}
                    >
                      {downloadingId === doc.id ? (
                        <>
                          <Loader2 size={13} className="spin" aria-hidden="true" />
                          <span>Downloading</span>
                        </>
                      ) : (
                        <>
                          <Download size={13} aria-hidden="true" />
                          <span>Download</span>
                        </>
                      )}
                    </button>
                  )}

                  {confirming ? (
                    <>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={isDeleting}
                        onClick={() => handleDelete(doc)}
                      >
                        {isDeleting ? (
                          <>
                            <Loader2 size={13} className="spin" aria-hidden="true" />
                            <span>Deleting</span>
                          </>
                        ) : (
                          <span>Confirm delete</span>
                        )}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={isDeleting}
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-quiet-danger btn-sm"
                      disabled={Boolean(busyId)}
                      aria-label={`Delete ${doc.filename}`}
                      onClick={() => setConfirmDeleteId(doc.id)}
                    >
                      <Trash2 size={13} aria-hidden="true" />
                      <span>Delete</span>
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
