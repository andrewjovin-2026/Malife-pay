import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.security.guardrails import mask_phone

_PHONE_TOKEN_RE = re.compile(r"(?<!\d)(?:\+?255|0)[67]\d{8}(?!\d)")


def normalize_training_text(text: str) -> str:
    """Normalizes conversational text while masking phone numbers for safe ML data collection."""
    cleaned = " ".join(text.strip().split())
    masked = _PHONE_TOKEN_RE.sub(lambda m: mask_phone(m.group(0)) or "<PHONE>", cleaned)
    return masked.lower()


class InteractionCollector:
    """Collects sanitized, PII-masked interaction records for downstream ML dataset preparation."""

    def __init__(self, log_file: Optional[str] = "data/interactions.jsonl") -> None:
        self.log_file = Path(log_file) if log_file else None
        self._records: List[Dict[str, Any]] = []

    def record_interaction(
        self,
        raw_text: str,
        session_id: str,
        outcome_status: str,
        extracted_intent: Optional[str] = None,
        extracted_recipient: Optional[str] = None,
        extracted_amount: Optional[float] = None,
        currency: str = "TZS",
        provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_raw = " ".join((raw_text or "").strip().split())
        recipient_type = "none"
        if extracted_recipient:
            digits_only = "".join(ch for ch in extracted_recipient if ch.isdigit())
            recipient_type = "phone" if len(digits_only) >= 9 else "contact"

        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "session_id": session_id,
            "raw_text": _PHONE_TOKEN_RE.sub(
                lambda m: mask_phone(m.group(0)) or "<PHONE>",
                clean_raw,
            ),
            "normalized_text": normalize_training_text(clean_raw),
            "outcome_status": outcome_status,
            "extracted_intent": extracted_intent or "unknown",
            "extracted_recipient_type": recipient_type,
            "extracted_amount": extracted_amount,
            "currency": currency,
            "provider": provider,
        }
        self._records.append(payload)

        if self.log_file is not None:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            with self.log_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")

        return payload

    def records(self) -> List[Dict[str, Any]]:
        return list(self._records)
