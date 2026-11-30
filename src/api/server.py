import json
import sys
from dataclasses import asdict, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent.flow import ConversationalPaymentEngine


def _serialize_item(item: Any) -> Any:
    if item is None or isinstance(item, (str, int, float, bool)):
        return item
    if is_dataclass(item) and not isinstance(item, type):
        return asdict(item)
    if isinstance(item, dict):
        return {str(k): _serialize_item(v) for k, v in item.items()}
    if isinstance(item, (list, tuple)):
        return [_serialize_item(x) for x in item]
    if hasattr(item, "__dict__"):
        return {str(k): _serialize_item(v) for k, v in vars(item).items()}
    return str(item)


def _extract_replies_and_meta(raw_reply: Any) -> Tuple[List[str], List[Any]]:
    if raw_reply is None:
        return [], []
    items = list(raw_reply) if isinstance(raw_reply, (list, tuple)) else [raw_reply]

    replies: List[str] = []
    meta_items: List[Any] = []

    for item in items:
        meta_items.append(_serialize_item(item))
        if isinstance(item, dict) and item.get("message") is not None:
            replies.append(str(item["message"]))
        elif getattr(item, "message", None) is not None:
            replies.append(str(getattr(item, "message")))
        else:
            replies.append(str(item))

    return replies, meta_items


def create_handler(engine: ConversationalPaymentEngine):
    class MalifePayAPIHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"status": "ok", "service": "malifepay-api"})
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/api/v1/incoming-message":
                self._send_json(404, {"error": "not_found"})
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "invalid_content_length"})
                return

            body_bytes = self.rfile.read(content_length)
            try:
                data: Dict[str, Any] = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                self._send_json(400, {"error": "invalid_json"})
                return

            text = str(data.get("text") or "").strip()
            if not text:
                self._send_json(400, {"error": "missing_text", "reply": "Weka ujumbe wa malipo tafadhali."})
                return

            session_id = str(data.get("session_id") or "default-session").strip() or "default-session"
            channel = str(data.get("channel") or "simu").strip()

            try:
                raw_reply = engine.handle_message(text, session_id)
            except Exception as exc:
                self._send_json(500, {"error": "engine_error", "detail": str(exc)})
                return

            replies, meta_items = _extract_replies_and_meta(raw_reply)
            self._send_json(
                200,
                {
                    "session_id": session_id,
                    "channel": channel,
                    "messages": replies,
                    "reply_text": "\n".join(replies),
                    "response_data": meta_items,
                },
            )

        def log_message(self, format: str, *args: Any) -> None:
            return

    return MalifePayAPIHandler


def run_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    engine = ConversationalPaymentEngine()
    server = ThreadingHTTPServer((host, port), create_handler(engine))
    print(f"MalifePay API running on http://{host}:{port} (POST /api/v1/incoming-message)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping MalifePay API server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
