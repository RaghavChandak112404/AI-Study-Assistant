import axios from "axios";

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:5000").replace(/\/+$/, "");

let unauthorizedHandler = null;

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = typeof handler === "function" ? handler : null;
}

const api = axios.create({
  baseURL: apiBaseUrl,
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error.response?.status;
    const reqUrl = String(error.config?.url || "");
    const isAuthEndpoint = reqUrl.includes("/auth/google");
    if (status === 401 && !isAuthEndpoint && unauthorizedHandler) {
      unauthorizedHandler(error.response?.data?.error?.code || "UNAUTHORIZED");
    }
    return Promise.reject(error);
  }
);

export function clearAuthSession() {
  localStorage.removeItem("token");
  localStorage.removeItem("user");
  localStorage.removeItem("userEmail");
  if (window.google?.accounts?.id?.disableAutoSelect) {
    window.google.accounts.id.disableAutoSelect();
  }
}

export function getStoredUser() {
  try {
    const raw = localStorage.getItem("user");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function extractApiError(err, fallback = "Something went wrong. Please try again.") {
  if (!err?.response) {
    return "Network error — could not reach the server. Check that the backend is running and try again.";
  }
  const apiMessage = err.response?.data?.error?.message;
  if (typeof apiMessage === "string" && apiMessage.trim()) {
    return apiMessage.trim();
  }
  return fallback;
}

export function describeDocumentReadiness(doc) {
  if (!doc) {
    return { readyForChat: false, statusLabel: "Unknown", indexLabel: "Unknown", reason: "Document unavailable." };
  }
  const status = doc.status || "unknown";
  const indexStatus = doc.index_status || "pending";

  if (status === "deleting") {
    return { readyForChat: false, statusLabel: "Deleting", indexLabel: indexStatus, reason: "Deletion is in progress or needs retry." };
  }
  if (status === "uploading") {
    return { readyForChat: false, statusLabel: "Uploading", indexLabel: indexStatus, reason: "Upload is still in progress." };
  }
  if (status === "processing") {
    return { readyForChat: false, statusLabel: "Processing", indexLabel: indexStatus, reason: "Text extraction is still in progress." };
  }
  if (status === "failed") {
    return { readyForChat: false, statusLabel: "Failed", indexLabel: indexStatus, reason: doc.error_message || "Document processing failed." };
  }
  if (status === "ready" && indexStatus === "ready") {
    return { readyForChat: true, statusLabel: "Ready", indexLabel: "Indexed", reason: "" };
  }
  if (status === "ready" && indexStatus === "indexing") {
    return { readyForChat: false, statusLabel: "Ready", indexLabel: "Indexing", reason: "Search indexing is still in progress." };
  }
  if (status === "ready" && indexStatus === "failed") {
    return {
      readyForChat: false,
      statusLabel: "Ready (not indexed)",
      indexLabel: "Failed",
      reason: doc.index_error_message || "Search indexing failed. PDF is stored but not chat-ready.",
    };
  }
  return {
    readyForChat: false,
    statusLabel: status === "ready" ? "Ready (not indexed)" : status,
    indexLabel: indexStatus,
    reason: "Document is not indexed for chat yet.",
  };
}

export const PDF_MAX_SIZE_BYTES = 10 * 1024 * 1024;
export const PDF_MAX_PAGES = 100;
export const CHAT_MAX_QUESTION_CHARS = 1000;

export function validatePdfFileClient(file) {
  if (!file) {
    return "Please select a PDF file first.";
  }
  const name = typeof file.name === "string" ? file.name.toLowerCase() : "";
  const type = typeof file.type === "string" ? file.type.toLowerCase() : "";
  if (!name.endsWith(".pdf") && type !== "application/pdf") {
    return "Only PDF files (.pdf) are supported.";
  }
  if (file.size === 0) {
    return "The selected file is empty.";
  }
  if (file.size > PDF_MAX_SIZE_BYTES) {
    return "PDF exceeds the maximum supported file size of 10 MB.";
  }
  return "";
}

export default api;
