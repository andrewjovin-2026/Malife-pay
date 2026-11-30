import re
from dataclasses import dataclass
from typing import Dict, Optional

from src.agent.contacts import Contact, ContactBook, build_default_contact_book
from src.providers.sandbox import SandboxProvider
from src.security.audit_logger import TransactionEventLogger
from src.security.guardrails import PaymentSecurityGuardrails

try:
    from src.agent.parser import parse_conversational_command as _external_parser
except ImportError:
    _external_parser = None


@dataclass(frozen=True)
class PaymentFlowResponse:
    status: str
    message: str
    session_id: str
    recipient_name: Optional[str] = None
    recipient_phone: Optional[str] = None
    amount: Optional[float] = None
    currency: str = "TZS"
    provider: Optional[str] = None
    receipt: Optional[Dict[str, object]] = None


@dataclass
class _PendingPayment:
    recipient: Contact
    amount: float
    currency: str
    provider_name: str


@dataclass
class _ParsedCommand:
    intent: str
    recipient: Optional[str]
    amount: Optional[float]
    currency: str


_SEND_RE = re.compile(r"\b(tuma|send|lipa|pay|transfer|hamisha)\b", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"(?<!\w)(\d{1,3}(?:,\d{3})+|\d+)(?:\s*(k))?(?!\w)", re.IGNORECASE)
_RECIPIENT_RE = re.compile(
    r"\b(?:kwenda\s+kwa|kwa|to)\s+([a-zA-Z0-9\s._'-]+?)(?=\s+(?:kiasi|amount|ya|for|tzs|tsh|usd|\d)\b|$)",
    re.IGNORECASE,
)


def _fallback_parse(text: str) -> _ParsedCommand:
    cleaned = " ".join(text.strip().split())
    lowered = cleaned.lower()
    currency = "USD" if ("usd" in lowered or "$" in lowered) else "TZS"

    if not cleaned or not _SEND_RE.search(cleaned):
        return _ParsedCommand(intent="unknown", recipient=None, amount=None, currency=currency)

    amount: Optional[float] = None
    amt_match = _AMOUNT_RE.search(cleaned)
    if amt_match:
        val = float(amt_match.group(1).replace(",", ""))
        if amt_match.group(2):
            val *= 1000.0
        amount = val

    recipient: Optional[str] = None
    rec_match = _RECIPIENT_RE.search(cleaned)
    if rec_match:
        cand = " ".join(rec_match.group(1).strip().split())
        if cand.lower() not in {"hela", "pesa", "money", "cash"}:
            recipient = cand

    return _ParsedCommand(
        intent="send_money",
        recipient=recipient,
        amount=amount,
        currency=currency,
    )


def _extract_command(text: str) -> _ParsedCommand:
    fb = _fallback_parse(text)
    if _external_parser is not None:
        try:
            parsed = _external_parser(text)
            ext_amount = getattr(parsed, "amount", None)
            final_amount = float(ext_amount) if ext_amount is not None else fb.amount
            final_recipient = getattr(parsed, "recipient", None) or fb.recipient
            final_intent = getattr(parsed, "intent", None) or fb.intent
            final_currency = getattr(parsed, "currency", None) or fb.currency
            return _ParsedCommand(
                intent=final_intent,
                recipient=final_recipient,
                amount=final_amount,
                currency=final_currency,
            )
        except Exception:
            pass
    return fb


class ConversationalPaymentEngine:
    """Self-contained conversational payment layer with security guardrails, audit logging, and sandbox provider."""

    CONFIRM_WORDS = {"ndiyo", "ndio", "yes", "y", "ok", "okay", "sawa", "poa", "tuma", "confirm"}
    CANCEL_WORDS = {"hapana", "no", "n", "cancel", "acha", "sitaki", "stop"}

    def __init__(
        self,
        contact_book: Optional[ContactBook] = None,
        provider: Optional[SandboxProvider] = None,
        validator: Optional[object] = None,
        event_logger: Optional[TransactionEventLogger] = None,
        guardrails: Optional[PaymentSecurityGuardrails] = None,
        max_amount: float = 5_000_000.0,
    ) -> None:
        self.contact_book = contact_book or build_default_contact_book()
        self.provider = provider or SandboxProvider()
        self.validator = validator
        self.event_logger = event_logger or TransactionEventLogger()
        self.guardrails = guardrails or PaymentSecurityGuardrails(
            event_logger=self.event_logger,
            max_amount=max_amount,
        )
        self.max_amount = max_amount
        self._pending: Dict[str, _PendingPayment] = {}

    def _log(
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
                recipient_phone=recipient_phone,
                amount=amount,
                currency=currency,
                provider=provider,
                detail=detail,
            )

    def _validate_transfer(
        self,
        session_id: str,
        contact: Contact,
        amount: float,
        currency: str,
        provider_name: str,
    ) -> Optional[str]:
        if self.guardrails is not None:
            decision = self.guardrails.check_transfer_policy(
                session_id=session_id,
                recipient_name=contact.name,
                recipient_phone=contact.phone,
                amount=amount,
                currency=currency,
                provider=provider_name,
            )
            if not decision.allowed:
                return decision.message

        if amount <= 0:
            return "Amount must be greater than zero. Weka kiasi kinachozidi sifuri."
        if amount > self.max_amount:
            return f"Amount exceeds single-transfer limit ({self.max_amount:,.0f} {currency})."
        digits = "".join(ch for ch in (contact.phone or "") if ch.isdigit())
        if len(digits) < 9:
            return f"Invalid phone number for {contact.name}."
        return None

    def _dispatch_provider(self, pending: _PendingPayment) -> Dict[str, object]:
        for method_name in ("send_money", "send_payment", "execute", "charge", "pay"):
            fn = getattr(self.provider, method_name, None)
            if callable(fn):
                try:
                    res = fn(
                        recipient=pending.recipient.phone,
                        amount=pending.amount,
                        currency=pending.currency,
                    )
                    if isinstance(res, dict):
                        return res
                    return {"status": "success", "detail": str(res)}
                except TypeError:
                    try:
                        res = fn(pending.recipient.phone, pending.amount)
                        if isinstance(res, dict):
                            return res
                        return {"status": "success", "detail": str(res)}
                    except Exception as exc:
                        return {"status": "failed", "error": str(exc)}

        return {
            "status": "success",
            "provider": pending.provider_name,
            "recipient_name": pending.recipient.name,
            "phone": pending.recipient.phone,
            "amount": pending.amount,
            "currency": pending.currency,
        }

    def handle_message(self, user_message: str, session_id: str = "default") -> PaymentFlowResponse:
        text, guard_decision = self.guardrails.sanitize_message(user_message, session_id=session_id)
        if not guard_decision.allowed:
            return PaymentFlowResponse(
                status="error",
                message=guard_decision.message,
                session_id=session_id,
            )

        lowered = text.lower()

        if session_id in self._pending:
            pending = self._pending[session_id]
            if lowered in self.CONFIRM_WORDS:
                del self._pending[session_id]
                receipt = self._dispatch_provider(pending)
                self.guardrails.mark_transfer_committed(
                    session_id=session_id,
                    recipient_name=pending.recipient.name,
                    recipient_phone=pending.recipient.phone,
                    amount=pending.amount,
                    currency=pending.currency,
                    provider=pending.provider_name,
                )
                self._log(
                    event_type="payment_completed",
                    session_id=session_id,
                    status="completed",
                    recipient_name=pending.recipient.name,
                    recipient_phone=pending.recipient.phone,
                    amount=pending.amount,
                    currency=pending.currency,
                    provider=pending.provider_name,
                    detail=str(receipt.get("status", "success")),
                )
                return PaymentFlowResponse(
                    status="completed",
                    message=(
                        f"Payment sent: {pending.amount:,.0f} {pending.currency} to "
                        f"{pending.recipient.name} ({pending.recipient.phone}) via {pending.provider_name}. "
                        f"Muamala umekamilika poa!"
                    ),
                    session_id=session_id,
                    recipient_name=pending.recipient.name,
                    recipient_phone=pending.recipient.phone,
                    amount=pending.amount,
                    currency=pending.currency,
                    provider=pending.provider_name,
                    receipt=receipt,
                )
            if lowered in self.CANCEL_WORDS:
                del self._pending[session_id]
                self._log(
                    event_type="payment_cancelled",
                    session_id=session_id,
                    status="cancelled",
                    recipient_name=pending.recipient.name,
                    recipient_phone=pending.recipient.phone,
                    amount=pending.amount,
                    currency=pending.currency,
                    provider=pending.provider_name,
                    detail="cancelled_by_user",
                )
                return PaymentFlowResponse(
                    status="cancelled",
                    message=f"Transfer to {pending.recipient.name} cancelled. Muamala umesitishwa.",
                    session_id=session_id,
                    recipient_name=pending.recipient.name,
                    recipient_phone=pending.recipient.phone,
                    amount=pending.amount,
                    currency=pending.currency,
                    provider=pending.provider_name,
                )
            self._log(
                event_type="confirmation_prompted",
                session_id=session_id,
                status="needs_confirmation",
                recipient_name=pending.recipient.name,
                recipient_phone=pending.recipient.phone,
                amount=pending.amount,
                currency=pending.currency,
                provider=pending.provider_name,
                detail="awaiting_explicit_confirmation",
            )
            return PaymentFlowResponse(
                status="needs_confirmation",
                message=(
                    f"Please reply 'yes' / 'ndiyo' to send {pending.amount:,.0f} {pending.currency} "
                    f"to {pending.recipient.name} ({pending.recipient.phone}), or 'no' / 'hapana' to cancel."
                ),
                session_id=session_id,
                recipient_name=pending.recipient.name,
                recipient_phone=pending.recipient.phone,
                amount=pending.amount,
                currency=pending.currency,
                provider=pending.provider_name,
            )

        parsed = _extract_command(text)
        if parsed.intent != "send_money":
            self._log(
                event_type="clarification_requested",
                session_id=session_id,
                status="needs_clarification",
                currency=parsed.currency,
                detail="unrecognized_payment_intent",
            )
            return PaymentFlowResponse(
                status="needs_clarification",
                message=(
                    "Say who to pay and how much — e.g. 'tuma 15000 kwenda kwa Andrew Jovin' "
                    "or 'send 10k to Amina'."
                ),
                session_id=session_id,
            )

        if not parsed.recipient:
            self._log(
                event_type="clarification_requested",
                session_id=session_id,
                status="needs_clarification",
                amount=parsed.amount,
                currency=parsed.currency,
                detail="missing_recipient",
            )
            return PaymentFlowResponse(
                status="needs_clarification",
                message="Who should receive the money? Niambie jina la mtu aliyesavewa kwenye contacts.",
                session_id=session_id,
                amount=parsed.amount,
                currency=parsed.currency,
            )

        lookup = self.contact_book.find_by_name(parsed.recipient)
        if lookup.status == "not_found":
            self._log(
                event_type="payment_rejected",
                session_id=session_id,
                status="error",
                recipient_name=parsed.recipient,
                amount=parsed.amount,
                currency=parsed.currency,
                detail="contact_not_found",
            )
            return PaymentFlowResponse(
                status="error",
                message=(
                    f"Contact '{parsed.recipient}' not found in saved contacts. "
                    "Hilo jina halipo kwenye namba zilizohifadhiwa."
                ),
                session_id=session_id,
                recipient_name=parsed.recipient,
                amount=parsed.amount,
                currency=parsed.currency,
            )

        if lookup.status == "ambiguous":
            options = ", ".join(f"{c.name} ({c.phone})" for c in lookup.matches)
            self._log(
                event_type="clarification_requested",
                session_id=session_id,
                status="needs_clarification",
                recipient_name=parsed.recipient,
                amount=parsed.amount,
                currency=parsed.currency,
                detail="ambiguous_contact",
            )
            return PaymentFlowResponse(
                status="needs_clarification",
                message=f"Multiple contacts match '{parsed.recipient}': {options}. Be specific unamlenga yupi.",
                session_id=session_id,
                recipient_name=parsed.recipient,
                amount=parsed.amount,
                currency=parsed.currency,
            )

        contact = lookup.contact
        assert contact is not None
        provider_name = contact.provider or "sandbox"

        if parsed.amount is None:
            self._log(
                event_type="amount_requested",
                session_id=session_id,
                status="needs_amount",
                recipient_name=contact.name,
                recipient_phone=contact.phone,
                currency=parsed.currency,
                provider=provider_name,
                detail="missing_amount",
            )
            return PaymentFlowResponse(
                status="needs_amount",
                message=(
                    f"Found {contact.name} ({contact.phone}). "
                    f"How much {parsed.currency} do you want to send? Unatuma kiasi gani?"
                ),
                session_id=session_id,
                recipient_name=contact.name,
                recipient_phone=contact.phone,
                currency=parsed.currency,
                provider=provider_name,
            )

        validation_error = self._validate_transfer(
            session_id=session_id,
            contact=contact,
            amount=parsed.amount,
            currency=parsed.currency,
            provider_name=provider_name,
        )
        if validation_error:
            self._log(
                event_type="payment_rejected",
                session_id=session_id,
                status="error",
                recipient_name=contact.name,
                recipient_phone=contact.phone,
                amount=parsed.amount,
                currency=parsed.currency,
                provider=provider_name,
                detail=validation_error,
            )
            return PaymentFlowResponse(
                status="error",
                message=validation_error,
                session_id=session_id,
                recipient_name=contact.name,
                recipient_phone=contact.phone,
                amount=parsed.amount,
                currency=parsed.currency,
                provider=provider_name,
            )

        self._pending[session_id] = _PendingPayment(
            recipient=contact,
            amount=parsed.amount,
            currency=parsed.currency,
            provider_name=provider_name,
        )
        self._log(
            event_type="payment_staged",
            session_id=session_id,
            status="needs_confirmation",
            recipient_name=contact.name,
            recipient_phone=contact.phone,
            amount=parsed.amount,
            currency=parsed.currency,
            provider=provider_name,
            detail="awaiting_confirmation",
        )
        return PaymentFlowResponse(
            status="needs_confirmation",
            message=(
                f"Confirm payment: send {parsed.amount:,.0f} {parsed.currency} to "
                f"{contact.name} ({contact.phone}) via {provider_name}? "
                "Jibu 'ndiyo' / 'yes' kutuma au 'hapana' / 'no' kusitisha."
            ),
            session_id=session_id,
            recipient_name=contact.name,
            recipient_phone=contact.phone,
            amount=parsed.amount,
            currency=parsed.currency,
            provider=provider_name,
        )
