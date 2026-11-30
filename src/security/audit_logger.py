import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class PaymentAuditEvent:
    timestamp: str
    event_type: str
    session_id: str
    status: str
    recipient_name: Optional[str] = None
    recipient_phone: Optional[str] = None
    amount: Optional[float] = None
    currency: str = "TZS"
    provider: Optional[str] = None
    detail: Optional[str] = None


class TransactionEventLogger:
    """Structured JSON event logger for MalifePay payment flows and audit trails."""

    def __init__(
        self,
        log_file: Optional[str] = None,
        logger_name: str = "malifepay.audit",
    ) -> None:
        self.log_path: Optional[Path] = Path(log_file) if log_file else None
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)

        self._logger = logging.getLogger(logger_name)
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False

        if not self._logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)

        self._events: list[Dict[str, Any]] = []

    def record(
        self,
        event_type: str,
        session_id: str,
        status: str,
        recipient_name: Optional[str] = None,
        recipient_phone: Optional[str] = None,
        amount: Optional[float] = None,
        currency: str = "TZS",
        provider: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> PaymentAuditEvent:
        event = PaymentAuditEvent(
            timestamp=datetime.now(timezone.utc).isoformat(),
            event_type=event_type,
            session_id=session_id,
            status=status,
            recipient_name=recipient_name,
            recipient_phone=recipient_phone,
            amount=amount,
            currency=currency,
            provider=provider,
            detail=detail,
        )
        payload = asdict(event)
        self._events.append(payload)
        line = json.dumps(payload, ensure_ascii=False)
        self._logger.info(line)

        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

        return event

    def events(self) -> list[Dict[str, Any]]:
        return list(self._events)
