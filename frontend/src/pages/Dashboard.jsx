import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import api from "../api";

export default function Dashboard() {
  const nav = useNavigate();
  const [drag, setDrag] = useState(false);
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  const onDrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setDrag(false);
    const f = e.dataTransfer.files?.[0];
    if (f) {
      setFile(f);
      setError("");
      setResult(null);
    }
  };

  const onUpload = async () => {
    if (!file) {
      setError("Please select a PDF file first.");
      return;
    }
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/documents", fd);
      setResult(data?.data || null);
      setFile(null);
    } catch (err) {
      setError(
        err.response?.data?.error?.message || "Upload failed. Please try again."
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h2 style={{ marginTop: 0 }}>Dashboard</h2>

      <div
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
          <div style={{ fontWeight: 600, marginBottom: 8 }}>Upload a PDF</div>
          <div style={{ color: "var(--muted)", fontSize: 14, marginBottom: 12 }}>
            Drag & drop here or choose a PDF (max 10 MB, 100 pages)
          </div>
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => {
              setFile(e.target.files?.[0] || null);
              setError("");
              setResult(null);
            }}
          />
          <div style={{ marginTop: 10, fontSize: 12, color: "var(--muted)" }}>
            {file ? `Selected: ${file.name}` : "No file chosen"}
          </div>
          <button
            className="btn"
            style={{ marginTop: 16 }}
            onClick={onUpload}
            disabled={busy}
          >
            {busy ? "Uploading & Extracting…" : "Upload PDF"}
          </button>

          {error && (
            <div style={{ marginTop: 12, fontSize: 13, color: "#ff9b9b" }}>
              {error}
            </div>
          )}

          {result?.document && (
            <div
              style={{
                marginTop: 16,
                padding: 12,
                borderRadius: 10,
                background: "rgba(255,255,255,0.04)",
                textAlign: "left",
                maxWidth: 460,
                marginLeft: "auto",
                marginRight: "auto",
              }}
            >
              <div style={{ fontWeight: 600, fontSize: 14 }}>
                {result.duplicate
                  ? "This PDF is already in your Library."
                  : "PDF uploaded and processed."}
              </div>
              <div style={{ fontSize: 13, color: "var(--muted)", marginTop: 4 }}>
                {result.document.filename} · {result.document.page_count} page(s) ·{" "}
                {result.document.status}
              </div>
              {Array.isArray(result.warnings) && result.warnings.length > 0 && (
                <div style={{ marginTop: 6, fontSize: 12, color: "#fbbf24" }}>
                  {result.warnings.map((w, idx) => (
                    <div key={idx}>{w.message}</div>
                  ))}
                </div>
              )}
              <button
                className="btn"
                style={{ marginTop: 10 }}
                onClick={() => nav("/library")}
              >
                Open Library
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
