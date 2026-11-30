import re
from dataclasses import dataclass
from typing import Optional

@dataclass
class PaymentIntent:
    action: str
    amount: Optional[int]
    recipient: Optional[str]
    provider: str
    raw_text: str

def detect_provider(text: str) -> str:
    t = text.lower()
    if "airtel" in t: return "AIRTEL_MONEY"
    if "mpesa" in t or "m-pesa" in t or "vodacom" in t: return "MPESA"
    return "SANDBOX_AUTO"

def extract_amount(text: str) -> Optional[int]:
    t = text.lower().replace(",", "")
    m1 = re.search(r"\belfu\s+(\d+)\b", t)
    if m1: return int(m1.group(1)) * 1000
    m2 = re.search(r"\b(\d+)k\b", t)
    if m2: return int(m2.group(1)) * 1000
    m3 = re.search(r"(?<!\d)(\d{3,8})(?!\d)", t)
    return int(m3.group(1)) if m3 else None

def extract_phone(text: str) -> Optional[str]:
    d = re.sub(r"[^\d+]", "", text)
    m = re.search(r"(?:\+?255|0)?([67]\d{8})", d)
    return ("255" + m.group(1)) if m else None

def parse_payment_command(text: str) -> PaymentIntent:
    t = text.lower()
    action = "PAY_BILL" if any(w in t for w in ["lipa", "bili", "luku", "bill", "pay"]) else "SEND_MONEY"
    return PaymentIntent(action, extract_amount(text), extract_phone(text), detect_provider(text), text.strip())
def parse_conversational_command(message: str):
    cleaned = " ".join(message.strip().split())
    lowered = cleaned.lower()
    if "parse_payment_command" in globals():
        intent_obj = globals()["parse_payment_command"](cleaned)
        recipient = getattr(intent_obj, "recipient", None)
        if not recipient:
            import re
            rec_match = re.search(
                r"\b(?:kwenda\s+kwa|kwa|to)\s+([a-zA-Z0-9\s._'-]+?)(?=\s+(?:kiasi|amount|ya|for|tzs|tsh|usd|\d)\b|$)",
                cleaned,
                re.IGNORECASE,
            )
            if rec_match:
                cand = " ".join(rec_match.group(1).strip().split())
                if cand.lower() not in {"hela", "pesa", "money", "cash"}:
                    recipient = cand
        amount = getattr(intent_obj, "amount", None)
        currency = getattr(intent_obj, "currency", None) or ("USD" if ("usd" in lowered or "$" in lowered) else "TZS")
        raw_intent = getattr(intent_obj, "intent", None) or ("send_money" if recipient or amount else "unknown")
        return type(
            "ConversationalPaymentCommand",
            (),
            {
                "intent": raw_intent,
                "recipient": recipient,
                "amount": float(amount) if amount is not None else None,
                "currency": currency,
                "needs_confirmation": bool(raw_intent == "send_money" and recipient),
                "raw_text": message,
            },
        )()
    return type(
        "ConversationalPaymentCommand",
        (),
        {
            "intent": "unknown",
            "recipient": None,
            "amount": None,
            "currency": "TZS",
            "needs_confirmation": False,
            "raw_text": message,
        },
    )()
