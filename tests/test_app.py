from humanoid_status_viewer.app import create_app
from humanoid_status_viewer.camera.manager import CameraNotFoundError


class FakeWorker:
    def frames(self):
        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\njpeg\r\n"


class FakeManager:
    def __init__(self):
        self.config = None

    def cameras(self):
        return [{"id": "test-camera", "name": "Test Camera"}]

    def refresh(self, *, force=False):
        return []

    def status(self, camera_id):
        if camera_id != "test-camera":
            raise CameraNotFoundError(camera_id)
        return {"state": "idle"}

    def configure(self, camera_id, data):
        self.config = data
        return {"state": "idle", "requested_config": data}

    def get_worker(self, camera_id):
        if camera_id != "test-camera":
            raise CameraNotFoundError(camera_id)
        return FakeWorker()


def test_camera_api_and_config():
    manager = FakeManager()
    client = create_app(manager).test_client()

    cameras = client.get("/api/cameras")
    configured = client.put(
        "/api/cameras/test-camera/config",
        json={"width": 640, "height": 480},
    )

    assert cameras.status_code == 200
    assert cameras.json["cameras"][0]["id"] == "test-camera"
    assert configured.status_code == 200
    assert manager.config == {"width": 640, "height": 480}
    assert cameras.headers["Cache-Control"] == "no-store, max-age=0"


def test_dashboard_is_chinese_and_uses_local_bundle():
    client = create_app(FakeManager()).test_client()

    response = client.get("/")

    assert response.status_code == 200
    assert "Humanoid 运维导航控制台" in response.text
    assert 'src="/static/app.js"' in response.text
    assert "cdn.jsdelivr.net" not in response.text


def test_stream_response_and_missing_camera():
    client = create_app(FakeManager()).test_client()

    stream = client.get("/stream/test-camera.mjpg")
    missing = client.get("/api/cameras/missing/status")

    assert stream.status_code == 200
    assert stream.mimetype == "multipart/x-mixed-replace"
    assert b"Content-Type: image/jpeg" in stream.data
    assert missing.status_code == 404


def test_config_requires_json_object():
    client = create_app(FakeManager()).test_client()

    response = client.put(
        "/api/cameras/test-camera/config",
        data="[]",
        content_type="application/json",
    )

    assert response.status_code == 400


def test_missing_stream_returns_json_404():
    client = create_app(FakeManager()).test_client()

    response = client.get("/stream/missing.mjpg")

    assert response.status_code == 404
    assert response.json == {"error": "camera not found"}
