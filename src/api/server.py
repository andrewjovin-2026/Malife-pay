import hashlib
import hmac
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, PlainTextResponse

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("malifepay")

WEBHOOK_SECRET = os.getenv("MALIFEPAY_WEBHOOK_SECRET", "change-me-in-production")
PAYMENT_GATEWAY_URL = os.getenv("MALIFEPAY_GATEWAY_URL", "https://sandbox-gateway.malifepay.local/charge")
CLEAN_DATASET_PATH = Path(os.getenv("MALIFEPAY_CLEAN_DATASET_PATH", "/var/log/malifepay/clean_dataset.jsonl"))

app = FastAPI(title="MalifePay")

REGISTERED_LINES: dict[str, dict[str, Any]] = {
    "+255712000111": {"pin": "1234", "name": "Mteja Wa Kwanza", "active": True},
    "255712000111": {"pin": "1234", "name": "Mteja Wa Kwanza", "active": True},
}

ACTIVE_SESSIONS: dict[str, dict[str, Any]] = {}


def log_event(event_type: str, phone: str, status: str, detail: str = "") -> None:
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "session_id": phone or "unknown",
        "status": status,
        "detail": detail,
    }
    logger.info(json.dumps(payload))


def normalize_phone(phone: str) -> str:
    cleaned = re.sub(r"\s+", "", (phone or "").strip())
    if cleaned.startswith("0") and len(cleaned) == 10:
        return "+255" + cleaned[1:]
    if cleaned.startswith("255") and len(cleaned) == 12:
        return "+" + cleaned
    return cleaned


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def phone_fingerprint(phone: str) -> str:
    norm = normalize_phone(phone)
    if not norm:
        return "unknown"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def parse_tuma_kwenda(text: str) -> dict[str, str] | None:
    raw = clean_text(text)
    lower = raw.lower()
    if not lower.startswith("tuma ") or " kwenda " not in lower:
        return None
    after_tuma = raw[5:].strip()
    parts = after_tuma.lower().split(" kwenda ", 1)
    amount_part = clean_text(after_tuma[: len(parts[0])])
    recipient_part = clean_text(after_tuma[len(parts[0]) + len(" kwenda ") :])
    if not amount_part or not recipient_part:
        return None
    return {"command": "tuma", "amount": amount_part, "recipient": recipient_part}


def save_clean_record(
    channel: str,
    event_type: str,
    phone: str,
    stage: str,
    status: str,
    raw_input_text: str = "",
    parsed_transfer: dict[str, str] | None = None,
    is_valid_training_sample: bool = False,
) -> None:
    cleaned_input = clean_text(raw_input_text)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "event_type": event_type,
        "line_hash": phone_fingerprint(phone),
        "stage": stage,
        "status": status,
        "cleaned_text": cleaned_input,
        "parsed_transfer": parsed_transfer,
        "is_valid_training_sample": is_valid_training_sample,
    }
    try:
        CLEAN_DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CLEAN_DATASET_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.info(json.dumps({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": "clean_dataset_write_error",
            "session_id": phone or "unknown",
            "status": "error",
            "detail": str(exc),
        }))


def verify_signature(raw_body: bytes, sig_header: str | None) -> bool:
    if not sig_header:
        return False
    expected_hex = hmac.new(WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = sig_header.strip()
    if provided.startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    return hmac.compare_digest(expected_hex, provided)


def parse_form_body(raw_body: bytes) -> dict[str, str]:
    parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def trigger_payment_gateway(phone: str, transfer: dict[str, str]) -> dict[str, Any]:
    return {
        "gateway_endpoint": PAYMENT_GATEWAY_URL,
        "sender_line": phone,
        "command": transfer["command"],
        "amount": transfer["amount"],
        "recipient_kwenda": transfer["recipient"],
        "gateway_status": "queued_for_execution",
    }


def verify_line_and_pin(phone: str, pin_code: str) -> tuple[bool, str]:
    line_record = REGISTERED_LINES.get(phone)
    if not line_record or not line_record.get("active"):
        ACTIVE_SESSIONS.pop(phone, None)
        return False, "Line haijasajiliwa. Session closed, anza upya."

    submitted_pin = (pin_code or "").strip()
    if submitted_pin != str(line_record["pin"]):
        ACTIVE_SESSIONS.pop(phone, None)
        return False, "PIN si sahihi. Session closed, anza upya."

    return True, f"Imethibitishwa. Karibu {line_record['name']}."


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/voice-webhook", response_class=PlainTextResponse)
async def voice_webhook(
    request: Request,
    x_signature_256: str | None = Header(default=None, alias="X-Signature-256"),
) -> PlainTextResponse:
    raw_body = await request.body()
    form_data = parse_form_body(raw_body)
    callerNumber = form_data.get("callerNumber", "")
    dtmfDigits = form_data.get("dtmfDigits", "")
    speechText = form_data.get("speechText", "")

    phone = normalize_phone(callerNumber)

    if not verify_signature(raw_body, x_signature_256):
        log_event("signature_rejected", phone, "unauthorized", "invalid X-Signature-256")
        return PlainTextResponse(
            content='<?xml version="1.0" encoding="UTF-8"?><Response><Say>Unauthorized request.</Say><Reject/></Response>',
            status_code=401,
            media_type="application/xml",
        )

    if not phone or phone not in REGISTERED_LINES:
        ACTIVE_SESSIONS.pop(phone, None)
        log_event("line_rejected", phone, "session_closed", "unregistered line")
        save_clean_record("voice", "line_rejected", phone, "init", "session_closed", speechText, None, False)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            "<Say>Line haijasajiliwa. Session closed, anza upya.</Say>"
            "<Reject/>"
            "</Response>"
        )
        return PlainTextResponse(content=xml, media_type="application/xml")

    session = ACTIVE_SESSIONS.get(phone)

    if session is None:
        ACTIVE_SESSIONS[phone] = {"stage": "await_pin"}
        log_event("pin_requested", phone, "await_pin", "line auto-detected")
        save_clean_record("voice", "pin_requested", phone, "await_pin", "active", speechText, None, False)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            "<Say>Karibu MalifePay. Weka PIN yako ya tarakimu nne kisha bonyeza pound.</Say>"
            '<GetDigits timeout="8" finishOnKey="#" numDigits="4" callbackUrl="http://64.177.61.166/api/v1/voice-webhook">'
            "<Say>Enter your PIN now.</Say>"
            "</GetDigits>"
            "</Response>"
        )
        return PlainTextResponse(content=xml, media_type="application/xml")

    if session.get("stage") == "await_pin":
        is_valid, status_msg = verify_line_and_pin(phone, dtmfDigits)
        if not is_valid:
            log_event("pin_failed", phone, "session_closed", "immediate exit on wrong PIN")
            save_clean_record("voice", "pin_failed", phone, "await_pin", "session_closed", speechText, None, False)
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                "<Response>"
                f"<Say>{status_msg}</Say>"
                "<Reject/>"
                "</Response>"
            )
            return PlainTextResponse(content=xml, media_type="application/xml")

        ACTIVE_SESSIONS[phone] = {"stage": "await_transfer"}
        log_event("pin_verified", phone, "await_transfer", "ready for tuma and kwenda")
        save_clean_record("voice", "pin_verified", phone, "await_transfer", "verified", speechText, None, False)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f"<Say>{status_msg} Sema au weka maagizo ya tuma na kwenda sasa.</Say>"
            "</Response>"
        )
        return PlainTextResponse(content=xml, media_type="application/xml")

    if session.get("stage") == "await_transfer":
        transfer = parse_tuma_kwenda(speechText)
        if not transfer:
            ACTIVE_SESSIONS.pop(phone, None)
            log_event("transfer_invalid", phone, "session_closed", "invalid tuma/kwenda format")
            save_clean_record("voice", "transfer_invalid", phone, "await_transfer", "session_closed", speechText, None, False)
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                "<Response>"
                "<Say>Muundo wa tuma na kwenda si sahihi. Session closed, anza upya.</Say>"
                "<Reject/>"
                "</Response>"
            )
            return PlainTextResponse(content=xml, media_type="application/xml")

        gw_result = trigger_payment_gateway(phone, transfer)
        ACTIVE_SESSIONS.pop(phone, None)
        log_event("payment_dispatched", phone, gw_result["gateway_status"], json.dumps(transfer))
        save_clean_record(
            "voice",
            "payment_dispatched",
            phone,
            "completed",
            gw_result["gateway_status"],
            speechText,
            transfer,
            True,
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            f"<Say>Agizo la tuma {transfer['amount']} kwenda {transfer['recipient']} limepokelewa na kutumwa kwenye payment gateway.</Say>"
            "</Response>"
        )
        return PlainTextResponse(content=xml, media_type="application/xml")

    ACTIVE_SESSIONS.pop(phone, None)
    log_event("session_reset", phone, "session_closed", "unexpected state")
    save_clean_record("voice", "session_reset", phone, "reset", "session_closed", speechText, None, False)
    return PlainTextResponse(
        content='<?xml version="1.0" encoding="UTF-8"?><Response><Say>Session ended. Anza upya.</Say><Reject/></Response>',
        media_type="application/xml",
    )


@app.post("/api/v1/sms-webhook")
async def sms_webhook(
    request: Request,
    x_signature_256: str | None = Header(default=None, alias="X-Signature-256"),
) -> JSONResponse:
    raw_body = await request.body()
    if not verify_signature(raw_body, x_signature_256):
        log_event("sms_signature_rejected", "unknown", "unauthorized", "invalid X-Signature-256")
        return JSONResponse(status_code=401, content={"error": "unauthorized"})

    payload = json.loads(raw_body.decode("utf-8"))
    phone = normalize_phone(str(payload.get("from", "")))
    text = str(payload.get("text", ""))
    pin_code = str(payload.get("pin", ""))

    if not phone or phone not in REGISTERED_LINES:
        ACTIVE_SESSIONS.pop(phone, None)
        log_event("sms_line_rejected", phone, "session_closed", "unregistered line")
        save_clean_record("sms", "sms_line_rejected", phone, "init", "session_closed", text, None, False)
        return JSONResponse(status_code=403, content={"status": "session_closed", "reason": "Line haijasajiliwa. Anza upya."})

    is_valid, status_msg = verify_line_and_pin(phone, pin_code)
    if not is_valid:
        log_event("sms_pin_failed", phone, "session_closed", "wrong PIN")
        save_clean_record("sms", "sms_pin_failed", phone, "pin_check", "session_closed", text, None, False)
        return JSONResponse(status_code=401, content={"status": "session_closed", "reason": status_msg})

    transfer = parse_tuma_kwenda(text)
    if not transfer:
        ACTIVE_SESSIONS.pop(phone, None)
        log_event("sms_transfer_invalid", phone, "session_closed", "invalid tuma/kwenda")
        save_clean_record("sms", "sms_transfer_invalid", phone, "transfer_parse", "session_closed", text, None, False)
        return JSONResponse(status_code=400, content={"status": "session_closed", "reason": "Tumia muundo: tuma <kiasi> kwenda <mpokeaji>. Anza upya."})

    gw_result = trigger_payment_gateway(phone, transfer)
    log_event("sms_payment_dispatched", phone, gw_result["gateway_status"], json.dumps(transfer))
    save_clean_record(
        "sms",
        "sms_payment_dispatched",
        phone,
        "completed",
        gw_result["gateway_status"],
        text,
        transfer,
        True,
    )
    return JSONResponse(status_code=200, content={"status": "accepted", "message": status_msg, "gateway": gw_result})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
