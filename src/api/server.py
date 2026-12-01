import json
import sys
from dataclasses import asdict, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import parse_qs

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


def _parse_incoming_payload(headers: Any, body_bytes: bytes) -> Dict[str, Any]:
    content_type = str(headers.get("Content-Type") or "").lower()
    raw_text = body_bytes.decode("utf-8", errors="replace").strip()
    if not raw_text:
        return {}

    if "application/x-www-form-urlencoded" in content_type or (
        "application/json" not in content_type and "=" in raw_text and not raw_text.startswith("{")
    ):
        parsed_qs = parse_qs(raw_text, keep_blank_values=True)
        return {k: v[0] if len(v) == 1 else v for k, v in parsed_qs.items()}

    data = json.loads(raw_text)
    return data if isinstance(data, dict) else {}


def _extract_sender_and_text(data: Dict[str, Any]) -> Tuple[str, str]:
    sender = ""
    for key in ("from", "sender", "msisdn", "phone", "phone_number", "session_id"):
        val = data.get(key)
        if val is not None and str(val).strip():
            sender = str(val).strip()
            break

    text = ""
    for key in ("text", "message", "body", "msg"):
        val = data.get(key)
        if val is not None and str(val).strip():
            text = str(val).strip()
            break

    return sender or "default-session", text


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
            if self.path not in ("/api/v1/incoming-message", "/api/v1/sms-webhook"):
                self._send_json(404, {"error": "not_found"})
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "invalid_content_length"})
                return

            body_bytes = self.rfile.read(content_length)
            try:
                data = _parse_incoming_payload(self.headers, body_bytes)
            except Exception:
                self._send_json(400, {"error": "invalid_payload"})
                return

            session_id, text = _extract_sender_and_text(data)
            if not text:
                self._send_json(400, {"error": "missing_text", "reply": "Weka ujumbe wa malipo tafadhali."})
                return

            channel = str(data.get("channel") or ("sms" if self.path.endswith("/sms-webhook") else "simu")).strip()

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
                    "from": session_id,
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
    print(f"MalifePay API running on http://{host}:{port} (/api/v1/incoming-message, /api/v1/sms-webhook)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping MalifePay API server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
