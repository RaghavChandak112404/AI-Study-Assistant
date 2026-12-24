from typing import Any, Mapping
import sqlite3

from flask import Flask, current_app, jsonify, request
from flask_cors import CORS
from flask_jwt_extended import (
    JWTManager,
    create_access_token,
    get_jwt_identity,
    jwt_required,
)
import fitz  # PyMuPDF
import google.generativeai as genai
import requests

from auth_service import GoogleAuthError, verify_google_id_token
from config import AppConfig, load_config
from db import close_db, get_user_by_sub, init_db, upsert_google_user

MODEL_NAME = "gemini-2.5-flash"


def _error_response(code: str, message: str, status_code: int):
    return jsonify({"error": {"code": code, "message": message}}), status_code


def _public_user_profile(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "google_sub": user["google_sub"],
        "email": user["email"],
        "name": user["name"],
        "picture": user["picture"],
    }


def _get_gemini_model():
    api_key = current_app.config.get("GEMINI_API_KEY")
    if not api_key:
        return None
    genai.configure(api_key=api_key)
    return genai.GenerativeModel(MODEL_NAME)


def extract_text_from_pdf_stream(buf: bytes) -> str:
    doc = fitz.open(stream=buf, filetype="pdf")
    return "\n".join([p.get_text("text") for p in doc])


def ai_summarize(text: str) -> str:
    model = _get_gemini_model()
    if model is None:
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    prompt = f"Summarize into clean bullet points. No markdown syntax like ** or *.\n\n{text[:15000]}"
    return model.generate_content(prompt).text.strip()


def ai_keywords(text: str) -> str:
    model = _get_gemini_model()
    if model is None:
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    prompt = f"Give 10 comma-separated keywords only:\n\n{text[:8000]}"
    return model.generate_content(prompt).text.strip()


def youtube_search(q, api_key, n=5):
    r = requests.get(
        "https://www.googleapis.com/youtube/v3/search",
        params={"part": "snippet", "q": q, "type": "video", "key": api_key, "maxResults": n},
    ).json()
    out = []
    for it in r.get("items", []):
        vid = it.get("id", {}).get("videoId")
        sn = it.get("snippet", {})
        if vid:
            out.append(
                {
                    "source": "YouTube",
                    "title": sn.get("title"),
                    "snippet": sn.get("description"),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                }
            )
    return out


def web_search(q, cse_key, cse_cx, n=5):
    r = requests.get(
        "https://www.googleapis.com/customsearch/v1",
        params={"key": cse_key, "cx": cse_cx, "q": q, "num": n},
    ).json()
    return [
        {"source": "Web", "title": i.get("title"), "snippet": i.get("snippet"), "url": i.get("link")}
        for i in r.get("items", [])
    ]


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
    @app.errorhandler(404)
    def _handle_404(_err):
        return _error_response("NOT_FOUND", "Endpoint not found.", 404)

    @app.errorhandler(405)
    def _handle_405(_err):
        return _error_response("METHOD_NOT_ALLOWED", "Method not allowed.", 405)

    @app.errorhandler(500)
    def _handle_500(_err):
        return _error_response("INTERNAL_ERROR", "An unexpected server error occurred.", 500)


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
    app.config["GOOGLE_CLIENT_ID"] = cfg.google_client_id
    app.config["DATA_DIR"] = str(cfg.data_dir)
    app.config["DB_PATH"] = str(cfg.db_path)
    app.config["CORS_ORIGINS"] = list(cfg.cors_origins)
    app.config["DEBUG"] = cfg.debug
    app.config["GEMINI_API_KEY"] = cfg.gemini_api_key
    app.config["YOUTUBE_API_KEY"] = cfg.youtube_api_key
    app.config["GOOGLE_CSE_KEY"] = cfg.google_cse_key
    app.config["GOOGLE_CSE_CX"] = cfg.google_cse_cx

    if overrides:
        app.config.update(overrides)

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

    # ---------- PDF Upload (legacy, unchanged scope beyond JWT protection) ----------
    @app.route("/upload_pdf", methods=["POST"])
    @jwt_required()
    def upload_pdf():
        if "file" not in request.files:
            return _error_response("FILE_REQUIRED", "No PDF file provided.", 400)
        f = request.files["file"]
        pdf_bytes = f.read()
        try:
            text = extract_text_from_pdf_stream(pdf_bytes)
        except Exception:
            return _error_response("PDF_EXTRACT_FAILED", "Failed to extract text from PDF.", 500)

        try:
            summary = ai_summarize(text)
            keywords = ai_keywords(text)
        except RuntimeError:
            return _error_response("LLM_NOT_CONFIGURED", "AI service is not configured.", 503)

        return jsonify(
            {
                "summary": summary,
                "keywords": keywords,
                "raw_text": text[:20000],
            }
        )

    # ---------- Ask AI (legacy, unchanged scope beyond JWT protection) ----------
    @app.route("/ask", methods=["POST"])
    @jwt_required()
    def ask():
        data = request.get_json(silent=True) or {}
        context = data.get("context", "")
        question = data.get("question", "")
        model = _get_gemini_model()
        if model is None:
            return _error_response("LLM_NOT_CONFIGURED", "AI service is not configured.", 503)
        prompt = (
            "Answer concisely using the given context. "
            "Use plain text bullets (•) if needed. No markdown bold.\n\n"
            f"Context:\n{context[:15000]}\n\nQuestion: {question}"
        )
        ans = model.generate_content(prompt).text.strip()
        return jsonify({"answer": ans})

    # ---------- Recommend (kept outside MVP scope) ----------
    @app.route("/recommend", methods=["POST"])
    @jwt_required()
    def recommend():
        data = request.get_json(silent=True) or {}
        q = data.get("keywords", "")
        yt_key = app.config.get("YOUTUBE_API_KEY")
        cse_key = app.config.get("GOOGLE_CSE_KEY")
        cse_cx = app.config.get("GOOGLE_CSE_CX")

        yt = youtube_search(q, yt_key, 6)
        web = web_search(q, cse_key, cse_cx, 6)

        coursera = web_search(f"{q} course site:coursera.org", cse_key, cse_cx, 5)
        for c in coursera:
            c["source"] = "Coursera"

        udemy = web_search(f"{q} course site:udemy.com", cse_key, cse_cx, 5)
        for u in udemy:
            u["source"] = "Udemy"

        results = yt + coursera + udemy + web
        return jsonify({"results": results})

    return app


if __name__ == "__main__":
    cfg = load_config()
    application = create_app(config=cfg)
    application.run(host=cfg.host, port=cfg.port, debug=cfg.debug)
