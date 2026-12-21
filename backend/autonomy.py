"""Only autonomous tasks use this adapter. Manual controls and the sandbox do not."""
from services.illumination import AutonomyBlocked, assess_frame_illumination, require_visible


class AutonomousControl:
    def __init__(self, ctrl_fn, frame_fn):
        self._ctrl = ctrl_fn
        self._read = frame_fn
        self.last_manipulation = None

    def frame(self):
        try:
            jpg = self._read()
            illumination = assess_frame_illumination(jpg)
        except Exception as exc:
            raise AutonomyBlocked() from exc
        require_visible(illumination)
        return jpg

    def command(self, path, method="GET", body=None, **kwargs):
        if path in ("/move", "/arm", "/grab") and not (
            path == "/grab" and (body or {}).get("action") == "pause"
        ):
            # Inference or the previous motion may have taken seconds. Re-check now.
            self.frame()
            body = {**(body or {}), "autonomous": True}
        response = self._ctrl(path, method, body, **kwargs)
        if path in ("/arm", "/grab"):
            self.last_manipulation = {"path": path, **body}
        return response
