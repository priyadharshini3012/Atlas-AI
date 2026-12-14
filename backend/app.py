"""Flask API server and SSE streaming endpoint for ATLAS."""

from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any, Iterator

from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context
from flask_cors import CORS

from backend.agent import AtlasAgent
from backend.config import Config, load_config
from backend.database import Database, DatabaseError
from backend.llm import (
    GeminiClient,
    LLMAuthError,
    LLMError,
    LLMNetworkError,
    LLMRateLimitError,
)
from backend.search import (
    SearchAuthError,
    SearchError,
    SearchNetworkError,
    SearchRateLimitError,
    TavilySearchClient,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def _error_status_and_code(exc: Exception) -> tuple[int, str]:
    if isinstance(exc, ValueError):
        return 400, "VALIDATION_ERROR"
    if isinstance(exc, LookupError):
        return 404, "NOT_FOUND"
    if isinstance(exc, (LLMAuthError, SearchAuthError)):
        return 401, "API_AUTH_ERROR"
    if isinstance(exc, (LLMRateLimitError, SearchRateLimitError)):
        return 429, "RATE_LIMIT_ERROR"
    if isinstance(exc, (LLMNetworkError, SearchNetworkError)):
        return 503, "NETWORK_ERROR"
    if isinstance(exc, DatabaseError):
        return 500, "DATABASE_ERROR"
    if isinstance(exc, (LLMError, SearchError)):
        return 502, "UPSTREAM_API_ERROR"
    return 500, "INTERNAL_ERROR"


def create_app(
    config: Config | None = None,
    llm_client: GeminiClient | None = None,
    search_client: TavilySearchClient | None = None,
) -> Flask:
    """Create and configure the Flask application instance."""
    cfg = config or load_config()
    db = Database(cfg.database_path)

    app = Flask(
        __name__,
        static_folder=str(FRONTEND_DIR),
        static_url_path="",
    )
    CORS(app)

    app.config["ATLAS_CONFIG"] = cfg
    app.config["ATLAS_DB"] = db

    def make_agent() -> AtlasAgent:
        return AtlasAgent(
            config=cfg,
            db=db,
            llm=llm_client,
            search_client=search_client,
        )

    # ------------------------------------------------------------------
    # Frontend Static Routes
    # ------------------------------------------------------------------
    @app.get("/")
    def serve_index() -> Any:
        return send_from_directory(str(FRONTEND_DIR), "index.html")

    # ------------------------------------------------------------------
    # Health & Diagnostics (never exposes secrets)
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def health_check() -> Any:
        return jsonify(
            {
                "status": "ok",
                "gemini_configured": bool(cfg.gemini_api_key),
                "tavily_configured": bool(cfg.tavily_api_key),
                "model": cfg.gemini_model,
                "max_search_iterations": cfg.max_search_iterations,
                "max_queries_per_round": cfg.max_queries_per_round,
            }
        )

    # ------------------------------------------------------------------
    # Conversation Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/conversations")
    def list_conversations() -> Any:
        try:
            conversations = db.list_conversations()
            return jsonify({"conversations": conversations})
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

    @app.post("/api/conversations")
    def create_conversation() -> Any:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify({"error": "Invalid JSON body.", "code": "VALIDATION_ERROR"}), 400
        title = str(payload.get("title") or "New Research").strip()
        try:
            conv = db.create_conversation(title=title)
            return jsonify({"conversation": conv}), 201
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

    @app.get("/api/conversations/<conversation_id>")
    def get_conversation(conversation_id: str) -> Any:
        try:
            conv = db.get_conversation(conversation_id)
            if conv is None:
                return jsonify({"error": "Conversation not found.", "code": "NOT_FOUND"}), 404
            return jsonify({"conversation": conv})
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

    @app.delete("/api/conversations/<conversation_id>")
    def delete_conversation(conversation_id: str) -> Any:
        try:
            deleted = db.delete_conversation(conversation_id)
            if not deleted:
                return jsonify({"error": "Conversation not found.", "code": "NOT_FOUND"}), 404
            return jsonify({"deleted": True, "id": conversation_id})
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

    # ------------------------------------------------------------------
    # Research Session & Evidence Ledger Endpoint
    # ------------------------------------------------------------------
    @app.get("/api/research/<session_id>")
    def get_research_session(session_id: str) -> Any:
        try:
            session = db.get_research_session(session_id)
            if session is None:
                return jsonify({"error": "Research session not found.", "code": "NOT_FOUND"}), 404
            return jsonify({"research_session": session})
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

    # ------------------------------------------------------------------
    # Chat & Adaptive Research Endpoint (JSON + SSE)
    # ------------------------------------------------------------------
    @app.post("/api/chat")
    def chat() -> Any:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be a JSON object.", "code": "VALIDATION_ERROR"}), 400

        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            return jsonify({"error": "Field 'message' must be a non-empty string.", "code": "VALIDATION_ERROR"}), 400
        if len(message) > 6000:
            return jsonify({"error": "Message exceeds maximum length of 6000 characters.", "code": "VALIDATION_ERROR"}), 400

        conversation_id = payload.get("conversation_id")
        if conversation_id is not None and not isinstance(conversation_id, str):
            return jsonify({"error": "Field 'conversation_id' must be a string.", "code": "VALIDATION_ERROR"}), 400

        try:
            if conversation_id:
                existing = db.get_conversation(conversation_id)
                if existing is None:
                    return jsonify({"error": "Conversation not found.", "code": "NOT_FOUND"}), 404
            else:
                created = db.create_conversation(title="New Research")
                conversation_id = created["id"]
        except DatabaseError as exc:
            return jsonify({"error": str(exc), "code": "DATABASE_ERROR"}), 500

        wants_stream = bool(payload.get("stream")) or (
            "text/event-stream" in request.headers.get("Accept", "")
        )

        if wants_stream:
            return _stream_chat_response(make_agent(), conversation_id, message.strip())

        try:
            result = make_agent().run_turn(conversation_id=conversation_id, user_query=message.strip())
            return jsonify(result), 200
        except Exception as exc:
            status_code, code = _error_status_and_code(exc)
            return jsonify({"error": str(exc), "code": code}), status_code

    def _stream_chat_response(
        agent: AtlasAgent,
        conversation_id: str,
        user_query: str,
    ) -> Response:
        event_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

        def on_event(event_type: str, data: dict[str, Any]) -> None:
            event_queue.put((event_type, data))

        def worker() -> None:
            try:
                agent.run_turn(
                    conversation_id=conversation_id,
                    user_query=user_query,
                    on_event=on_event,
                )
            except Exception as exc:
                _, code = _error_status_and_code(exc)
                # Agent emits 'error' for known errors; emit fallback for unexpected ones.
                if code == "INTERNAL_ERROR":
                    event_queue.put(("error", {"error_code": code, "message": str(exc)}))
            finally:
                event_queue.put(None)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        def generate() -> Iterator[str]:
            yield f"event: connected\ndata: {json.dumps({'conversation_id': conversation_id})}\n\n"
            while True:
                item = event_queue.get()
                if item is None:
                    break
                ev_type, ev_data = item
                yield f"event: {ev_type}\ndata: {json.dumps(ev_data)}\n\n"

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
        return Response(stream_with_context(generate()), mimetype="text/event-stream", headers=headers)

    return app


if __name__ == "__main__":
    cfg = load_config()
    flask_app = create_app(cfg)
    flask_app.run(
        host="127.0.0.1",
        port=cfg.flask_port,
        debug=cfg.flask_debug,
        threaded=True,
    )
