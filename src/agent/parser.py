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
