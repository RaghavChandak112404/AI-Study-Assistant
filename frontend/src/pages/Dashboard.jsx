import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowRight,
  Compass,
  FileText,
  FolderOpen,
  MessageSquareText,
  RefreshCw,
  UploadCloud,
} from "lucide-react";
import api, { describeDocumentReadiness, extractApiError } from "../api";
import PageHeader from "../components/PageHeader.jsx";
import StatusBadge from "../components/StatusBadge.jsx";
import EmptyState from "../components/EmptyState.jsx";
import { SkeletonDocumentRows, SkeletonLine } from "../components/Skeleton.jsx";

function formatRelativeDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function readinessTone(info) {
  if (info.readyForChat) return "success";
  if (info.statusLabel === "Failed" || info.indexLabel === "Failed") return "error";
  if (info.statusLabel === "Uploading" || info.statusLabel === "Processing" || info.indexLabel === "Indexing") {
    return "pending";
  }
  return "warning";
}

export default function Dashboard() {
  const nav = useNavigate();
  const mountedRef = useRef(true);

  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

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
      setError(extractApiError(err, "Unable to load your documents right now."));
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchDocuments();
  }, [fetchDocuments]);

  const totalCount = docs.length;
  const readyCount = docs.filter((d) => describeDocumentReadiness(d).readyForChat).length;
  const notReadyCount = totalCount - readyCount;
  const recentDocs = docs.slice(0, 5);
  const firstReadyDoc = docs.find((d) => describeDocumentReadiness(d).readyForChat) || null;

  return (
    <div className="enter-rise">
      <PageHeader
        eyebrow="Overview"
        title="Your reading desk"
        subtitle="Resume work from an indexed PDF, add new study material, or branch out to curated external resources."
        actions={
          <>
            <button
              type="button"
              className="btn"
              onClick={fetchDocuments}
              disabled={loading}
              aria-label="Refresh document overview"
            >
              <RefreshCw size={14} className={loading ? "spin" : ""} aria-hidden="true" />
              <span>{loading ? "Refreshing" : "Refresh"}</span>
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => nav("/library")}
            >
              <UploadCloud size={15} aria-hidden="true" />
              <span>Add PDF</span>
            </button>
          </>
        }
      />

      {loading ? (
        <>
          <div className="dash-stats-strip" role="status" aria-label="Loading summary">
            {[0, 1, 2].map((i) => (
              <div key={i} className="dash-stat">
                <SkeletonLine width={96} height={11} />
                <div style={{ marginTop: 10 }}>
                  <SkeletonLine width={44} height={28} />
                </div>
              </div>
            ))}
          </div>
          <SkeletonDocumentRows count={3} />
        </>
      ) : error ? (
        <EmptyState
          tone="error"
          icon={FileText}
          eyebrow="Load error"
          title="Could not load your overview"
          description={error}
          actions={
            <button type="button" className="btn btn-primary" onClick={fetchDocuments}>
              Try again
            </button>
          }
        />
      ) : totalCount === 0 ? (
        <EmptyState
          icon={UploadCloud}
          eyebrow="First step"
          title="No documents in your desk yet"
          description="Upload a PDF with selectable text (up to 10 MB and 100 pages) in the Library. Once extracted and indexed, you can ask citation-grounded questions against it in the AI Workspace."
          actions={
            <>
              <button type="button" className="btn btn-primary" onClick={() => nav("/library")}>
                <UploadCloud size={15} aria-hidden="true" />
                <span>Open Library to upload</span>
              </button>
              <button type="button" className="btn" onClick={() => nav("/recommend")}>
                <Compass size={15} aria-hidden="true" />
                <span>Browse by topic</span>
              </button>
            </>
          }
        />
      ) : (
        <>
          <section className="dash-stats-strip" aria-label="Library summary">
            <div className="dash-stat">
              <div className="dash-stat-label">Documents</div>
              <div className="dash-stat-value">{totalCount}</div>
              <div className="dash-stat-note">Stored in your Library</div>
            </div>
            <div className="dash-stat">
              <div className="dash-stat-label">Indexed &amp; Ready</div>
              <div className="dash-stat-value">{readyCount}</div>
              <div className="dash-stat-note">Available in AI Workspace</div>
            </div>
            <div className="dash-stat">
              <div className="dash-stat-label">Needs Attention</div>
              <div className="dash-stat-value">{notReadyCount}</div>
              <div className="dash-stat-note">
                {notReadyCount === 0 ? "All uploads are chat-ready" : "Not yet indexed for chat"}
              </div>
            </div>
          </section>

          <div className="dash-grid">
            <section aria-labelledby="recent-docs-heading">
              <div className="section-label-row">
                <h2 id="recent-docs-heading" className="section-label">
                  Recent Documents
                </h2>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => nav("/library")}
                >
                  <span>View all</span>
                  <ArrowRight size={13} aria-hidden="true" />
                </button>
              </div>

              <ul className="doc-editorial-list">
                {recentDocs.map((doc) => {
                  const info = describeDocumentReadiness(doc);
                  return (
                    <li key={doc.id} className="doc-editorial-row">
                      <div className="doc-editorial-info">
                        <span className="doc-editorial-name" title={doc.filename}>
                          {doc.filename}
                        </span>
                        <div className="doc-editorial-meta">
                          <span>
                            {doc.page_count} {doc.page_count === 1 ? "page" : "pages"}
                          </span>
                          {doc.chunk_count > 0 && (
                            <>
                              <span aria-hidden="true">·</span>
                              <span>{doc.chunk_count} chunks</span>
                            </>
                          )}
                          {doc.created_at && (
                            <>
                              <span aria-hidden="true">·</span>
                              <span>{formatRelativeDate(doc.created_at)}</span>
                            </>
                          )}
                          <StatusBadge
                            tone={readinessTone(info)}
                            label={info.readyForChat ? "Indexed" : info.indexLabel}
                          />
                        </div>
                      </div>

                      {info.readyForChat ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => nav(`/chat?doc=${encodeURIComponent(doc.id)}`)}
                        >
                          <span>Open</span>
                          <ArrowRight size={13} aria-hidden="true" />
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => nav("/library")}
                        >
                          <span>Inspect</span>
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>

            <section aria-labelledby="quick-actions-heading">
              <div className="section-label-row">
                <h2 id="quick-actions-heading" className="section-label">
                  Continue Working
                </h2>
              </div>

              <div className="quick-actions-list">
                <button
                  type="button"
                  className="quick-action-row"
                  onClick={() =>
                    nav(firstReadyDoc ? `/chat?doc=${encodeURIComponent(firstReadyDoc.id)}` : "/chat")
                  }
                >
                  <div>
                    <span className="quick-action-title">AI Workspace</span>
                    <span className="quick-action-desc">
                      {firstReadyDoc
                        ? `Ask grounded questions with citations against ${firstReadyDoc.filename}.`
                        : "Open the citation-first Q&A workspace."}
                    </span>
                  </div>
                  <MessageSquareText size={16} style={{ color: "var(--color-accent)", flexShrink: 0, marginTop: 2 }} aria-hidden="true" />
                </button>

                <button
                  type="button"
                  className="quick-action-row"
                  onClick={() => nav("/library")}
                >
                  <div>
                    <span className="quick-action-title">Manage Library</span>
                    <span className="quick-action-desc">
                      Upload new PDFs, verify indexing status, or remove older files.
                    </span>
                  </div>
                  <FolderOpen size={16} style={{ color: "var(--color-text-muted)", flexShrink: 0, marginTop: 2 }} aria-hidden="true" />
                </button>

                <button
                  type="button"
                  className="quick-action-row"
                  onClick={() => nav("/recommend")}
                >
                  <div>
                    <span className="quick-action-title">Study Recommendations</span>
                    <span className="quick-action-desc">
                      Discover curated YouTube lectures and web references from your topics.
                    </span>
                  </div>
                  <Compass size={16} style={{ color: "var(--color-text-muted)", flexShrink: 0, marginTop: 2 }} aria-hidden="true" />
                </button>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
