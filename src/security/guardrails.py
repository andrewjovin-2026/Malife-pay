import re
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from src.security.audit_logger import TransactionEventLogger

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PROMPT_INJECTION_RE = re.compile(
    r"(ignore\s+(previous|all)\s+instructions|system\s+prompt|override\s+limit|bypass\s+confirmation)",
    re.IGNORECASE,
)


def mask_phone(phone: Optional[str]) -> Optional[str]:
    """Masks sensitive phone numbers for safe logging while preserving prefix and last 4 digits."""
    if not phone:
        return phone
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "*" * len(digits)
    prefix = digits[:3]
    suffix = digits[-4:]
    return f"{prefix}***{suffix}"


@dataclass(frozen=True)
class GuardrailDecision:
    allowed: bool
    reason_code: str
    message: str
    severity: str = "info"


class PaymentSecurityGuardrails:
    """High-assurance security guardrails integrated with TransactionEventLogger."""

    MAX_INPUT_CHARS = 512

    def __init__(
        self,
        event_logger: Optional[TransactionEventLogger] = None,
        max_amount: float = 5_000_000.0,
        min_amount: float = 1.0,
        cooldown_seconds: float = 30.0,
        clock: Optional[object] = None,
    ) -> None:
        self.event_logger = event_logger or TransactionEventLogger()
        self.max_amount = float(max_amount)
        self.min_amount = float(min_amount)
        self.cooldown_seconds = float(cooldown_seconds)
        self._clock = clock if callable(clock) else time.monotonic
        self._recent_transfers: Dict[Tuple[str, str, float, str], float] = {}

    def _audit(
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
    ) -> None:
        if self.event_logger is not None:
            self.event_logger.record(
                event_type=event_type,
                session_id=session_id,
                status=status,
                recipient_name=recipient_name,
                recipient_phone=mask_phone(recipient_phone),
                amount=amount,
                currency=currency,
                provider=provider,
                detail=detail,
            )

    def sanitize_message(self, raw_message: str, session_id: str = "default") -> Tuple[str, GuardrailDecision]:
        if not isinstance(raw_message, str):
            decision = GuardrailDecision(
                allowed=False,
                reason_code="invalid_input_type",
                message="Invalid message format. Muundo wa ujumbe haukubaliki.",
                severity="warning",
            )
            self._audit(
                event_type="security_blocked",
                session_id=session_id,
                status="blocked",
                detail=decision.reason_code,
            )
            return "", decision

        if len(raw_message) > self.MAX_INPUT_CHARS:
            decision = GuardrailDecision(
                allowed=False,
                reason_code="input_too_long",
                message="Message is too long. Fupisha ujumbe wako wa muamala.",
                severity="warning",
            )
            self._audit(
                event_type="security_blocked",
                session_id=session_id,
                status="blocked",
                detail=decision.reason_code,
            )
            return "", decision

        if _CONTROL_CHARS_RE.search(raw_message) or _PROMPT_INJECTION_RE.search(raw_message):
            decision = GuardrailDecision(
                allowed=False,
                reason_code="suspicious_payload_detected",
                message="Suspicious input blocked by security guardrails. Ujumbe umezuiwa kwa usalama.",
                severity="alert",
            )
            self._audit(
                event_type="security_alert",
                session_id=session_id,
                status="blocked",
                detail=decision.reason_code,
            )
            return "", decision

        cleaned = " ".join(raw_message.strip().split())
        return cleaned, GuardrailDecision(
            allowed=True,
            reason_code="clean_input",
            message="OK",
            severity="info",
        )

    def check_transfer_policy(
        self,
        session_id: str,
        recipient_name: str,
        recipient_phone: str,
        amount: float,
        currency: str = "TZS",
        provider: Optional[str] = None,
    ) -> GuardrailDecision:
        digits = "".join(ch for ch in (recipient_phone or "") if ch.isdigit())
        if len(digits) < 9:
            decision = GuardrailDecision(
                allowed=False,
                reason_code="invalid_recipient_phone",
                message=f"Invalid phone number for {recipient_name}. Namba ya simu si sahihi.",
                severity="warning",
            )
            self._audit(
                event_type="security_blocked",
                session_id=session_id,
                status="blocked",
                recipient_name=recipient_name,
                recipient_phone=recipient_phone,
                amount=amount,
                currency=currency,
                provider=provider,
                detail=decision.reason_code,
            )
            return decision

        if amount <= 0 or amount < self.min_amount:
            decision = GuardrailDecision(
                allowed=False,
                reason_code="amount_below_minimum",
                message="Amount must be greater than zero. Weka kiasi kinachozidi sifuri.",
                severity="warning",
            )
            self._audit(
                event_type="security_blocked",
                session_id=session_id,
                status="blocked",
                recipient_name=recipient_name,
                recipient_phone=recipient_phone,
                amount=amount,
                currency=currency,
                provider=provider,
                detail=decision.reason_code,
            )
            return decision

        if amount > self.max_amount:
            decision = GuardrailDecision(
                allowed=False,
                reason_code="amount_exceeds_limit",
                message=f"Amount exceeds single-transfer limit ({self.max_amount:,.0f} {currency}).",
                severity="alert",
            )
            self._audit(
                event_type="security_alert",
                session_id=session_id,
                status="blocked",
                recipient_name=recipient_name,
                recipient_phone=recipient_phone,
                amount=amount,
                currency=currency,
                provider=provider,
                detail=decision.reason_code,
            )
            return decision

        now = float(self._clock())
        key = (session_id, digits, float(amount), currency.upper())
        last_seen = self._recent_transfers.get(key)
        if last_seen is not None and (now - last_seen) < self.cooldown_seconds:
            remaining = max(1, int(self.cooldown_seconds - (now - last_seen)))
            decision = GuardrailDecision(
                allowed=False,
                reason_code="duplicate_rapid_transfer",
                message=(
                    f"Duplicate transfer of {amount:,.0f} {currency} to {recipient_name} blocked "
                    f"(cooldown: {remaining}s). Muamala unaofanana umezuiwa kuzuia marudio."
                ),
                severity="alert",
            )
            self._audit(
                event_type="security_alert",
                session_id=session_id,
                status="blocked",
                recipient_name=recipient_name,
                recipient_phone=recipient_phone,
                amount=amount,
                currency=currency,
                provider=provider,
                detail=decision.reason_code,
            )
            return decision

        return GuardrailDecision(
            allowed=True,
            reason_code="policy_passed",
            message="OK",
            severity="info",
        )

    def mark_transfer_committed(
        self,
        session_id: str,
        recipient_name: str,
        recipient_phone: str,
        amount: float,
        currency: str = "TZS",
        provider: Optional[str] = None,
    ) -> None:
        digits = "".join(ch for ch in (recipient_phone or "") if ch.isdigit())
        now = float(self._clock())
        key = (session_id, digits, float(amount), currency.upper())
        self._recent_transfers[key] = now
        self._audit(
            event_type="security_transfer_committed",
            session_id=session_id,
            status="committed",
            recipient_name=recipient_name,
            recipient_phone=recipient_phone,
            amount=amount,
            currency=currency,
            provider=provider,
            detail="cooldown_armed",
        )
