from __future__ import annotations

import atexit
import os
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from .camera.manager import CameraManager, CameraNotFoundError


def create_app(manager: CameraManager | None = None) -> Flask:
    app = Flask(__name__)
    camera_manager = manager or CameraManager()
    app.extensions["camera_manager"] = camera_manager
    if manager is None:
        atexit.register(camera_manager.shutdown)

    @app.after_request
    def disable_api_cache(response: Response) -> Response:
        if request.path.startswith(("/api/", "/stream/")):
            response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/healthz")
    def health() -> tuple[dict[str, str], int]:
        return {"status": "ok"}, 200

    @app.get("/api/cameras")
    def cameras() -> Response:
        return jsonify({"cameras": camera_manager.cameras()})

    @app.post("/api/cameras/refresh")
    def refresh_cameras() -> Response:
        camera_manager.refresh(force=True)
        return jsonify({"cameras": camera_manager.cameras()})

    @app.get("/api/cameras/<camera_id>/status")
    def camera_status(camera_id: str) -> Response:
        return jsonify(camera_manager.status(camera_id))

    @app.put("/api/cameras/<camera_id>/config")
    def configure_camera(camera_id: str) -> Response:
        data: Any = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "request body must be a JSON object"}), 400
        try:
            status = camera_manager.configure(camera_id, data)
        except (OverflowError, TypeError, ValueError) as error:
            return jsonify({"error": str(error)}), 400
        return jsonify(status)

    @app.get("/stream/<camera_id>.mjpg")
    def camera_stream(camera_id: str) -> Response:
        worker = camera_manager.get_worker(camera_id)
        return Response(
            stream_with_context(worker.frames()),
            mimetype="multipart/x-mixed-replace; boundary=frame",
            headers={"X-Accel-Buffering": "no"},
        )

    @app.errorhandler(CameraNotFoundError)
    def camera_not_found(_error: CameraNotFoundError) -> tuple[Response, int]:
        return jsonify({"error": "camera not found"}), 404

    return app


def main() -> None:
    host = os.environ.get("HUMANOID_VIEWER_HOST", "0.0.0.0")
    port = int(os.environ.get("HUMANOID_VIEWER_PORT", "5000"))
    create_app().run(host=host, port=port, threaded=True)
