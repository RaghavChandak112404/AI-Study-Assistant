from pathlib import Path
from typing import Any, Mapping
import sqlite3

from flask import Flask, current_app, jsonify, request, send_file
from flask_cors import CORS
from flask_jwt_extended import (
    JWTManager,
    create_access_token,
    get_jwt_identity,
    jwt_required,
)
import requests
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from auth_service import GoogleAuthError, verify_google_id_token
from chat_service import ChatServiceError, answer_document_question
from config import AppConfig, load_config
from db import (
    clear_chat_history_by_owner,
    close_db,
    get_db,
    get_document_pages_by_owner,
    get_user_by_sub,
    init_db,
    list_chat_messages_by_owner,
    list_documents_by_owner,
    upsert_google_user,
)
from document_service import (
    DocumentServiceError,
    build_document_warnings,
    delete_owner_document,
    get_owner_document,
    get_owner_pdf_for_download,
    ingest_pdf_document,
    serialize_public_document,
)
from gemini_client import GeminiClient
from recommend_service import (
    RecommendationCache,
    RecommendServiceError,
    UserRateLimiter,
    generate_recommendations,
    normalize_manual_topic,
    validate_recent_questions,
)

# Outer multipart limit slightly above 10 MB PDF cap to account for form boundaries.
MAX_REQUEST_CONTENT_LENGTH = 11 * 1024 * 1024


def _error_response(code: str, message: str, status_code: int):
    return jsonify({"success": False, "error": {"code": code, "message": message}}), status_code


def _success_response(data: dict[str, Any], status_code: int = 200):
    return jsonify({"success": True, "data": data}), status_code


def _public_user_profile(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "google_sub": user["google_sub"],
        "email": user["email"],
        "name": user["name"],
        "picture": user["picture"],
    }


def _get_gemini_client(app: Flask):
    client = app.config.get("GEMINI_CLIENT")
    if client is not None:
        return client
    client = GeminiClient(
        api_key=app.config.get("GEMINI_API_KEY"),
        model=app.config["GEMINI_MODEL"],
        timeout_seconds=app.config["GEMINI_TIMEOUT_SECONDS"],
        max_output_tokens=app.config["CHAT_MAX_OUTPUT_TOKENS"],
    )
    app.config["GEMINI_CLIENT"] = client
    return client


def _get_recommend_cache(app: Flask) -> RecommendationCache:
    cache = app.config.get("RECOMMEND_CACHE")
    if cache is None:
        cache = RecommendationCache(
            ttl_seconds=int(app.config["RECOMMEND_CACHE_TTL_SECONDS"]),
            max_entries=int(app.config["RECOMMEND_CACHE_MAX_ENTRIES"]),
        )
        app.config["RECOMMEND_CACHE"] = cache
    return cache


def _get_recommend_rate_limiter(app: Flask) -> UserRateLimiter:
    limiter = app.config.get("RECOMMEND_RATE_LIMITER")
    if limiter is None:
        limiter = UserRateLimiter(
            max_requests=int(app.config["RECOMMEND_RATE_LIMIT_REQUESTS"]),
            window_seconds=int(app.config["RECOMMEND_RATE_LIMIT_WINDOW_SECONDS"]),
        )
        app.config["RECOMMEND_RATE_LIMITER"] = limiter
    return limiter


def _register_jwt_handlers(jwt: JWTManager) -> None:
    @jwt.unauthorized_loader
    def _handle_missing_token(_reason: str):
        return _error_response(
            "MISSING_TOKEN",
            "Authorization token is required.",
            401,
        )

    @jwt.invalid_token_loader
    def _handle_invalid_token(_reason: str):
        return _error_response(
            "INVALID_TOKEN",
            "Authorization token is invalid.",
            401,
        )

    @jwt.expired_token_loader
    def _handle_expired_token(_jwt_header, _jwt_payload):
        return _error_response(
            "TOKEN_EXPIRED",
            "Authorization token has expired.",
            401,
        )

    @jwt.revoked_token_loader
    def _handle_revoked_token(_jwt_header, _jwt_payload):
        return _error_response(
            "TOKEN_REVOKED",
            "Authorization token has been revoked.",
            401,
        )


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(RequestEntityTooLarge)
    def _handle_413(_err):
        return _error_response(
            "file_too_large",
            "PDF exceeds the maximum supported file size of 10 MB.",
            413,
        )

    @app.errorhandler(404)
    def _handle_404(_err):
        return _error_response("NOT_FOUND", "Endpoint not found.", 404)

    @app.errorhandler(405)
    def _handle_405(_err):
        return _error_response("METHOD_NOT_ALLOWED", "Method not allowed.", 405)

    @app.errorhandler(500)
    def _handle_500(_err):
        return _error_response("INTERNAL_ERROR", "An unexpected server error occurred.", 500)


def _get_embedder(app: Flask):
    embedder = app.config.get("EMBEDDER")
    if embedder is not None:
        return embedder
    if not app.config.get("AUTO_INDEX_ON_UPLOAD", True):
        return None
    from retrieval.embedder import SentenceTransformerEmbedder

    embedder = SentenceTransformerEmbedder()
    app.config["EMBEDDER"] = embedder
    return embedder


def create_app(
    config: AppConfig | None = None,
    env: Mapping[str, str] | None = None,
    load_dotenv_file: bool = True,
    overrides: Mapping[str, Any] | None = None,
) -> Flask:
    cfg = config if config is not None else load_config(env=env, load_dotenv_file=load_dotenv_file)

    app = Flask(__name__)
    app.config["SECRET_KEY"] = cfg.jwt_secret
    app.config["JWT_SECRET_KEY"] = cfg.jwt_secret
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = cfg.jwt_access_token_expires
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_CONTENT_LENGTH
    app.config["GOOGLE_CLIENT_ID"] = cfg.google_client_id
    app.config["DATA_DIR"] = str(cfg.data_dir)
    app.config["DB_PATH"] = str(cfg.db_path)
    app.config["CORS_ORIGINS"] = list(cfg.cors_origins)
    app.config["DEBUG"] = cfg.debug
    app.config["TRUST_PROXY_COUNT"] = cfg.trust_proxy_count
    app.config["GEMINI_API_KEY"] = cfg.gemini_api_key
    app.config["GEMINI_MODEL"] = cfg.gemini_model
    app.config["GEMINI_TIMEOUT_SECONDS"] = cfg.gemini_timeout_seconds
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = cfg.retrieval_similarity_threshold
    app.config["RETRIEVAL_LEXICAL_MIN_BM25"] = cfg.retrieval_lexical_min_bm25
    app.config["RETRIEVAL_LEXICAL_MIN_COVERAGE"] = cfg.retrieval_lexical_min_coverage
    app.config["RETRIEVAL_RRF_K"] = cfg.retrieval_rrf_k
    app.config["RETRIEVAL_DENSE_WEIGHT"] = cfg.retrieval_dense_weight
    app.config["RETRIEVAL_LEXICAL_WEIGHT"] = cfg.retrieval_lexical_weight
    app.config["CHAT_TOP_K_DEFAULT"] = cfg.chat_top_k_default
    app.config["CHAT_TOP_K_MAX"] = cfg.chat_top_k_max
    app.config["CHAT_MAX_QUESTION_CHARS"] = cfg.chat_max_question_chars
    app.config["CHAT_MAX_EXCERPT_CHARS"] = cfg.chat_max_excerpt_chars
    app.config["CHAT_MAX_CONTEXT_CHARS"] = cfg.chat_max_context_chars
    app.config["CHAT_MAX_OUTPUT_TOKENS"] = cfg.chat_max_output_tokens
    app.config["CHAT_STUDY_MAX_CONTEXT_CHARS"] = cfg.chat_study_max_context_chars
    app.config["CHAT_STUDY_MAX_OUTPUT_TOKENS"] = cfg.chat_study_max_output_tokens
    app.config["CHAT_HISTORY_CONTEXT_MESSAGES"] = cfg.chat_history_context_messages
    app.config["CHAT_HISTORY_MAX_PAGE_SIZE"] = cfg.chat_history_max_page_size
    app.config["CHAT_MAX_MESSAGES_PER_CONVERSATION"] = cfg.chat_max_messages_per_conversation
    app.config["YOUTUBE_API_KEY"] = cfg.youtube_api_key
    app.config["TAVILY_API_KEY"] = cfg.tavily_api_key
    app.config["RECOMMEND_MAX_RESULTS_PER_PROVIDER"] = cfg.recommend_max_results
    app.config["RECOMMEND_CACHE_TTL_SECONDS"] = cfg.recommend_cache_ttl_seconds
    app.config["RECOMMEND_CACHE_MAX_ENTRIES"] = cfg.recommend_cache_max_entries
    app.config["RECOMMEND_RATE_LIMIT_REQUESTS"] = cfg.recommend_rate_limit_requests
    app.config["RECOMMEND_RATE_LIMIT_WINDOW_SECONDS"] = cfg.recommend_rate_limit_window_seconds
    app.config["RECOMMEND_PROVIDER_TIMEOUT_SECONDS"] = cfg.recommend_provider_timeout_seconds

    if overrides:
        app.config.update(overrides)

    trust_proxy_count = int(app.config.get("TRUST_PROXY_COUNT", 0) or 0)
    if trust_proxy_count > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=trust_proxy_count,
            x_proto=trust_proxy_count,
            x_host=trust_proxy_count,
        )

    CORS(
        app,
        resources={r"/*": {"origins": list(app.config["CORS_ORIGINS"])}},
        supports_credentials=False,
    )

    jwt = JWTManager(app)
    _register_jwt_handlers(jwt)
    _register_error_handlers(app)

    with app.app_context():
        init_db()
    app.teardown_appcontext(close_db)

    # ---------- Health Check (Unauthenticated, Secret-Free) ----------
    @app.route("/health", methods=["GET"])
    def health():
        try:
            get_db().execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return jsonify({"status": "error"}), 503
        return jsonify({"status": "ok"}), 200

    # ---------- Google-Only Auth ----------
    @app.route("/auth/google", methods=["POST"])
    def auth_google():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error_response(
                "MISSING_CREDENTIAL",
                "A JSON body containing a Google ID token credential is required.",
                400,
            )

        credential = data.get("credential")
        try:
            claims = verify_google_id_token(
                credential=credential,
                client_id=app.config["GOOGLE_CLIENT_ID"],
                verifier=app.config.get("GOOGLE_TOKEN_VERIFIER"),
                request_factory=app.config.get("GOOGLE_REQUEST_FACTORY"),
            )
        except GoogleAuthError as err:
            return _error_response(err.code, err.message, err.status_code)

        try:
            user = upsert_google_user(
                google_sub=claims["google_sub"],
                email=claims["email"],
                name=claims["name"],
                picture=claims["picture"],
            )
        except sqlite3.Error:
            return _error_response(
                "DATABASE_ERROR",
                "Unable to persist user profile.",
                500,
            )

        expires_delta = app.config["JWT_ACCESS_TOKEN_EXPIRES"]
        access_token = create_access_token(
            identity=user["google_sub"],
            expires_delta=expires_delta,
        )
        return (
            jsonify(
                {
                    "access_token": access_token,
                    "token_type": "Bearer",
                    "expires_in": int(expires_delta.total_seconds()),
                    "user": _public_user_profile(user),
                }
            ),
            200,
        )

    @app.route("/me", methods=["GET"])
    @jwt_required()
    def me():
        google_sub = get_jwt_identity()
        try:
            user = get_user_by_sub(google_sub)
        except sqlite3.Error:
            return _error_response("DATABASE_ERROR", "Unable to load user profile.", 500)
        if user is None:
            return _error_response("INVALID_TOKEN", "User session is no longer valid.", 401)
        return jsonify({"user": _public_user_profile(user)}), 200

    # ---------- Documents API (Owner-Scoped) ----------
    @app.route("/documents", methods=["POST"])
    @jwt_required()
    def upload_document():
        if "file" not in request.files:
            return _error_response("missing_file", "A PDF file field named 'file' is required.", 400)

        file_storage = request.files["file"]
        if file_storage is None or file_storage.filename is None or not file_storage.filename.strip():
            return _error_response("missing_file", "Please select a PDF file to upload.", 400)

        owner_google_sub = get_jwt_identity()
        data_dir = Path(app.config["DATA_DIR"])
        try:
            result = ingest_pdf_document(
                owner_google_sub=owner_google_sub,
                file_storage=file_storage,
                data_dir=data_dir,
                embedder=_get_embedder(app),
                chunk_config=app.config.get("CHUNK_CONFIG"),
            )
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        return _success_response(
            {
                "document": result.document,
                "duplicate": result.duplicate,
                "warnings": result.warnings,
            },
            result.status_code,
        )

    @app.route("/documents", methods=["GET"])
    @jwt_required()
    def list_documents():
        owner_google_sub = get_jwt_identity()
        try:
            docs = list_documents_by_owner(owner_google_sub)
        except sqlite3.Error:
            return _error_response("storage_error", "Unable to load documents.", 500)

        return _success_response(
            {
                "documents": [serialize_public_document(d) for d in docs],
            },
            200,
        )

    @app.route("/documents/<document_id>", methods=["GET"])
    @jwt_required()
    def get_document(document_id: str):
        owner_google_sub = get_jwt_identity()
        try:
            doc = get_owner_document(owner_google_sub, document_id)
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)
        except sqlite3.Error:
            return _error_response("storage_error", "Unable to load document.", 500)

        return _success_response(
            {
                "document": serialize_public_document(doc),
                "warnings": build_document_warnings(doc),
            },
            200,
        )

    @app.route("/documents/<document_id>/download", methods=["GET"])
    @jwt_required()
    def download_document(document_id: str):
        owner_google_sub = get_jwt_identity()
        data_dir = Path(app.config["DATA_DIR"])
        try:
            pdf_path, download_name = get_owner_pdf_for_download(
                owner_google_sub, document_id, data_dir
            )
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)
        except sqlite3.Error:
            return _error_response("storage_error", "Unable to access document.", 500)

        response = send_file(
            pdf_path,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=download_name,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/documents/<document_id>", methods=["DELETE"])
    @jwt_required()
    def delete_document(document_id: str):
        owner_google_sub = get_jwt_identity()
        data_dir = Path(app.config["DATA_DIR"])
        try:
            delete_owner_document(owner_google_sub, document_id, data_dir)
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        return _success_response({"deleted": True, "id": document_id}, 200)

    # ---------- Single-Document Grounded Chat (Phase 4) ----------
    @app.route("/documents/<document_id>/chat", methods=["POST"])
    @jwt_required()
    def chat_with_document(document_id: str):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error_response("INVALID_REQUEST", "A JSON request body is required.", 400)

        raw_question = data.get("question")
        if not isinstance(raw_question, str):
            return _error_response("INVALID_QUESTION", "Please provide a valid question.", 400)
        question = raw_question.strip()
        if not question:
            return _error_response("INVALID_QUESTION", "Question must not be empty.", 400)
        max_q_len = int(app.config["CHAT_MAX_QUESTION_CHARS"])
        if len(question) > max_q_len:
            return _error_response(
                "INVALID_QUESTION",
                f"Question must not exceed {max_q_len} characters.",
                400,
            )

        raw_top_k = data.get("top_k")
        max_k = int(app.config["CHAT_TOP_K_MAX"])
        if raw_top_k is None:
            top_k = int(app.config["CHAT_TOP_K_DEFAULT"])
        elif isinstance(raw_top_k, bool) or not isinstance(raw_top_k, int):
            return _error_response("INVALID_TOP_K", f"top_k must be an integer between 1 and {max_k}.", 400)
        elif raw_top_k < 1 or raw_top_k > max_k:
            return _error_response("INVALID_TOP_K", f"top_k must be between 1 and {max_k}.", 400)
        else:
            top_k = raw_top_k

        raw_client_request_id = data.get("client_request_id")
        client_request_id = None
        if raw_client_request_id is not None:
            if not isinstance(raw_client_request_id, str) or len(raw_client_request_id.strip()) > 64:
                return _error_response(
                    "INVALID_REQUEST",
                    "client_request_id must be a string of at most 64 characters.",
                    400,
                )
            client_request_id = raw_client_request_id.strip() or None

        owner_google_sub = get_jwt_identity()
        embedder = _get_embedder(app)
        if embedder is None:
            return _error_response(
                "INDEX_UNAVAILABLE",
                "Search indexing is not available on this server.",
                503,
            )
        try:
            payload = answer_document_question(
                owner_google_sub=owner_google_sub,
                document_id=document_id,
                question=question,
                top_k=top_k,
                data_dir=Path(app.config["DATA_DIR"]),
                embedder=embedder,
                gemini_client=_get_gemini_client(app),
                similarity_threshold=float(app.config["RETRIEVAL_SIMILARITY_THRESHOLD"]),
                max_excerpt_chars=int(app.config["CHAT_MAX_EXCERPT_CHARS"]),
                max_context_chars=int(app.config["CHAT_MAX_CONTEXT_CHARS"]),
                chunk_config=app.config.get("CHUNK_CONFIG"),
                lexical_min_bm25=float(app.config["RETRIEVAL_LEXICAL_MIN_BM25"]),
                lexical_min_coverage=float(app.config["RETRIEVAL_LEXICAL_MIN_COVERAGE"]),
                rrf_k=int(app.config["RETRIEVAL_RRF_K"]),
                dense_weight=float(app.config["RETRIEVAL_DENSE_WEIGHT"]),
                lexical_weight=float(app.config["RETRIEVAL_LEXICAL_WEIGHT"]),
                study_max_context_chars=int(app.config["CHAT_STUDY_MAX_CONTEXT_CHARS"]),
                study_max_output_tokens=int(app.config["CHAT_STUDY_MAX_OUTPUT_TOKENS"]),
                history_context_messages=int(app.config["CHAT_HISTORY_CONTEXT_MESSAGES"]),
                max_messages_per_conversation=int(app.config["CHAT_MAX_MESSAGES_PER_CONVERSATION"]),
                client_request_id=client_request_id,
            )
        except ChatServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        return _success_response(payload, 200)

    @app.route("/documents/<document_id>/chat/history", methods=["GET"])
    @jwt_required()
    def get_chat_history(document_id: str):
        owner_google_sub = get_jwt_identity()
        try:
            get_owner_document(owner_google_sub, document_id)
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        max_page_size = int(app.config["CHAT_HISTORY_MAX_PAGE_SIZE"])
        raw_limit = request.args.get("limit")
        if raw_limit is None or raw_limit == "":
            limit = min(50, max_page_size)
        else:
            try:
                limit = int(raw_limit)
            except ValueError:
                return _error_response("INVALID_REQUEST", "limit must be a positive integer.", 400)
            if limit < 1 or limit > max_page_size:
                return _error_response(
                    "INVALID_REQUEST",
                    f"limit must be between 1 and {max_page_size}.",
                    400,
                )

        raw_before = request.args.get("before_seq")
        before_seq = None
        if raw_before is not None and raw_before != "":
            try:
                before_seq = int(raw_before)
            except ValueError:
                return _error_response("INVALID_REQUEST", "before_seq must be a positive integer.", 400)
            if before_seq < 1:
                return _error_response("INVALID_REQUEST", "before_seq must be a positive integer.", 400)

        try:
            history = list_chat_messages_by_owner(
                owner_google_sub,
                document_id,
                limit=limit,
                before_seq=before_seq,
            )
        except sqlite3.Error:
            return _error_response("storage_error", "Unable to load chat history.", 500)

        return _success_response(history, 200)

    @app.route("/documents/<document_id>/chat/history", methods=["DELETE"])
    @jwt_required()
    def clear_chat_history(document_id: str):
        owner_google_sub = get_jwt_identity()
        try:
            get_owner_document(owner_google_sub, document_id)
        except DocumentServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        try:
            deleted_count = clear_chat_history_by_owner(owner_google_sub, document_id)
        except sqlite3.Error:
            return _error_response("storage_error", "Unable to clear chat history.", 500)

        return _success_response({"cleared": True, "deleted_messages": deleted_count}, 200)

    # ---------- Deprecated Legacy Endpoints ----------
    @app.route("/upload_pdf", methods=["POST"])
    @jwt_required()
    def upload_pdf():
        return _error_response(
            "deprecated_endpoint",
            "Use POST /documents for PDF uploads.",
            410,
        )

    @app.route("/ask", methods=["POST"])
    @jwt_required()
    def ask():
        return _error_response(
            "deprecated_endpoint",
            "Legacy whole-text /ask is disabled. Use POST /documents/<document_id>/chat for grounded single-document Q&A.",
            410,
        )

    # ---------- Enhanced Recommendations (Phase 5.5) ----------
    @app.route("/recommend", methods=["POST"])
    @jwt_required()
    def recommend():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _error_response("INVALID_INPUT", "A JSON request body is required.", 400)

        owner_google_sub = get_jwt_identity()

        raw_manual = data.get("manual_topic")
        if raw_manual is None and "keywords" in data:
            raw_manual = data.get("keywords")
        try:
            manual_topic = normalize_manual_topic(raw_manual)
            recent_questions = validate_recent_questions(data.get("recent_questions"))
        except RecommendServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        raw_filter = data.get("filter", "all")
        if not isinstance(raw_filter, str):
            return _error_response("INVALID_INPUT", "filter must be one of: all, video, web.", 400)
        content_filter = raw_filter.strip().lower() or "all"

        raw_doc_id = data.get("document_id")
        document = None
        document_pages = None
        if raw_doc_id is not None and raw_doc_id != "":
            if not isinstance(raw_doc_id, str):
                return _error_response("INVALID_INPUT", "document_id must be a valid string.", 400)
            doc_id = raw_doc_id.strip()
            if doc_id:
                try:
                    document = get_owner_document(owner_google_sub, doc_id)
                except DocumentServiceError as err:
                    return _error_response(err.code, err.message, err.status_code)
                if document.get("status") != "ready":
                    return _error_response(
                        "INVALID_INPUT",
                        "Selected document is not ready for topic extraction yet.",
                        409,
                    )
                try:
                    document_pages = get_document_pages_by_owner(doc_id, owner_google_sub)
                except sqlite3.Error:
                    return _error_response("INTERNAL_ERROR", "Unable to read document topics.", 500)

        try:
            body, status_code = generate_recommendations(
                owner_google_sub=owner_google_sub,
                manual_topic=manual_topic,
                recent_questions=recent_questions,
                document=document,
                document_pages=document_pages,
                content_filter=content_filter,
                youtube_api_key=app.config.get("YOUTUBE_API_KEY"),
                tavily_api_key=app.config.get("TAVILY_API_KEY"),
                max_results_per_provider=int(app.config["RECOMMEND_MAX_RESULTS_PER_PROVIDER"]),
                timeout_seconds=float(app.config["RECOMMEND_PROVIDER_TIMEOUT_SECONDS"]),
                cache=_get_recommend_cache(app),
                rate_limiter=_get_recommend_rate_limiter(app),
                http_get=app.config.get("RECOMMEND_HTTP_GET"),
                http_post=app.config.get("RECOMMEND_HTTP_POST"),
            )
        except RecommendServiceError as err:
            return _error_response(err.code, err.message, err.status_code)

        return jsonify(body), status_code

    return app


if __name__ == "__main__":
    cfg = load_config()
    application = create_app(config=cfg)
    application.run(host=cfg.host, port=cfg.port, debug=cfg.debug)
