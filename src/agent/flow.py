from pathlib import Path
import re
from dataclasses import dataclass
from typing import Dict, Optional

from src.agent.contacts import Contact, ContactBook, build_default_contact_book
from src.providers.sandbox import SandboxProvider
from src.security.audit_logger import TransactionEventLogger
from src.ml.collector import InteractionCollector
from src.ml.intent_model import IntentClassifier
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
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?255|0)[67]\d{8}(?!\d)")
_AMOUNT_RE = re.compile(r"(?<!\w)(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s*(k))?(?!\w)", re.IGNORECASE)
_RECIPIENT_RE = re.compile(
    r"\b(?:kwenda\s+kwa|kwenda|kwa|to)\s+([a-zA-Z0-9\s._'-]+?)(?=\s+(?:kiasi|amount|ya|for|tzs|tsh|usd)\b|$)",
    re.IGNORECASE,
)

_SWAHILI_UNITS = {
    "moja": 1,
    "mbili": 2,
    "tatu": 3,
    "nne": 4,
    "tano": 5,
    "sita": 6,
    "saba": 7,
    "nane": 8,
    "tisa": 9,
    "kumi": 10,
    "ishirini": 20,
    "thelathini": 30,
    "arobaini": 40,
    "hamsini": 50,
    "sitini": 60,
    "sabini": 70,
    "themanini": 80,
    "tisini": 90,
    "mia": 100,
    "laki": 100_000,
    "milioni": 1_000_000,
}


def _normalize_phone(raw_phone: str) -> str:
    digits = "".join(ch for ch in raw_phone if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return "255" + digits[1:]
    return digits


def _parse_swahili_amount(lowered: str) -> Optional[float]:
    # Mfano: "elfu kumi", "elfu tano", "elfu ishirini na tano", "elfu 10"
    elfu_match = re.search(
        r"\belfu\s+([a-z0-9]+(?:\s+(?:na\s+)?[a-z0-9]+)*)",
        lowered,
    )
    if not elfu_match:
        return None

    phrase = elfu_match.group(1)
    # Kata sehemu zinazohusu mpokeaji au sarafu zikijitokeza
    phrase = re.split(r"\b(?:kwenda|kwa|to|tzs|tsh|usd)\b", phrase)[0].strip()
    tokens = [tok for tok in re.split(r"[\s-]+", phrase) if tok and tok != "na"]
    if not tokens:
        return 1000.0

    total = 0.0
    consumed = False
    for tok in tokens:
        if tok.isdigit():
            total += float(tok)
            consumed = True
        elif tok in _SWAHILI_UNITS:
            total += float(_SWAHILI_UNITS[tok])
            consumed = True
        else:
            break

    if not consumed:
        return None
    return total * 1000.0


def _fallback_parse(text: str) -> _ParsedCommand:
    cleaned = " ".join(text.strip().split())
    lowered = cleaned.lower()
    currency = "USD" if ("usd" in lowered or "$" in lowered) else "TZS"

    if not cleaned or not _SEND_RE.search(cleaned):
        return _ParsedCommand(intent="unknown", recipient=None, amount=None, currency=currency)

    phone_match = _PHONE_RE.search(cleaned)
    phone_str = phone_match.group(0) if phone_match else None

    # Ondoa namba ya simu kabla ya kutafuta kiasi ili namba ya simu isichukuliwe kama kiasi
    text_without_phone = _PHONE_RE.sub(" ", cleaned)

    amount: Optional[float] = _parse_swahili_amount(text_without_phone.lower())
    if amount is None:
        amt_match = _AMOUNT_RE.search(text_without_phone)
        if amt_match:
            val = float(amt_match.group(1).replace(",", ""))
            if amt_match.group(2):
                val *= 1000.0
            amount = val

    recipient: Optional[str] = None
    if phone_str:
        recipient = _normalize_phone(phone_str)
    else:
        rec_match = _RECIPIENT_RE.search(text_without_phone)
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
            # Ikiwa parser ya nje ilikosea kuchukua namba ya simu (mfano > 50,000,000 bila neno milioni), tumia fb.amount
            if ext_amount is not None:
                cand_amt = float(ext_amount)
                if fb.amount is not None and cand_amt >= 100_000_000 and "milioni" not in text.lower():
                    final_amount = fb.amount
                else:
                    final_amount = cand_amt
            else:
                final_amount = fb.amount

            ext_recipient = getattr(parsed, "recipient", None)
            if fb.recipient and _PHONE_RE.match(fb.recipient):
                final_recipient = fb.recipient
            else:
                final_recipient = ext_recipient or fb.recipient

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
        collector: Optional[InteractionCollector] = None,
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
        self.collector = collector if collector is not None else InteractionCollector()
        self.max_amount = max_amount
        self._pending: Dict[str, _PendingPayment] = {}
        self.intent_classifier: Optional[IntentClassifier] = None
        model_path = Path("models/intent_model_v1.json")
        if model_path.exists():
            try:
                self.intent_classifier = IntentClassifier.load(str(model_path))
            except Exception:
                self.intent_classifier = None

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
        amt_int = int(pending.amount) if float(pending.amount).is_integer() else pending.amount
        fn = getattr(self.provider, "send_money", None)
        if callable(fn):
            try:
                res = fn(amt_int, pending.recipient.phone)
                if isinstance(res, dict):
                    return res
                ref = getattr(res, "reference", None) or getattr(res, "ref", None)
                summary = getattr(res, "message", None) or str(res)
                return {
                    "status": "success",
                    "provider": getattr(self.provider, "provider_name", pending.provider_name),
                    "reference": ref,
                    "detail": summary,
                }
            except Exception as exc:
                return {"status": "failed", "error": str(exc)}

        for method_name in ("send_payment", "execute", "charge", "pay"):
            m_fn = getattr(self.provider, method_name, None)
            if callable(m_fn):
                try:
                    res = m_fn(
                        recipient=pending.recipient.phone,
                        amount=pending.amount,
                        currency=pending.currency,
                    )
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
                if self.collector is not None:
                    self.collector.record_interaction(
                        raw_text=text,
                        session_id=session_id,
                        outcome_status="completed",
                        extracted_intent="confirm_payment",
                        extracted_recipient=pending.recipient.phone,
                        extracted_amount=pending.amount,
                        currency=pending.currency,
                        provider=pending.provider_name,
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
                if self.collector is not None:
                    self.collector.record_interaction(
                        raw_text=text,
                        session_id=session_id,
                        outcome_status="cancelled",
                        extracted_intent="cancel_payment",
                        extracted_recipient=pending.recipient.phone,
                        extracted_amount=pending.amount,
                        currency=pending.currency,
                        provider=pending.provider_name,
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
        if parsed.intent != "send_money" and self.intent_classifier is not None and self.intent_classifier.is_trained:
            pred = self.intent_classifier.predict(text)
            if pred.intent == "send_money" and pred.confidence >= 0.55:
                parsed = _ParsedCommand(
                    intent="send_money",
                    recipient=parsed.recipient,
                    amount=parsed.amount,
                    currency=parsed.currency,
                )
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
                message="Who should receive the money? Niambie jina la mtu aliyesavewa kwenye contacts au namba ya simu.",
                session_id=session_id,
                amount=parsed.amount,
                currency=parsed.currency,
            )

        lookup = self.contact_book.find_by_name(parsed.recipient)
        if lookup.status == "found" and lookup.contact is not None:
            contact = lookup.contact
        elif lookup.status == "ambiguous":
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
        else:
            normalized_phone = _normalize_phone(parsed.recipient)
            if _PHONE_RE.match(normalized_phone):
                contact = Contact(
                    name=normalized_phone,
                    phone=normalized_phone,
                    provider="sandbox",
                )
            else:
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
        if self.collector is not None:
            self.collector.record_interaction(
                raw_text=text,
                session_id=session_id,
                outcome_status="needs_confirmation",
                extracted_intent=parsed.intent,
                extracted_recipient=contact.phone,
                extracted_amount=parsed.amount,
                currency=parsed.currency,
                provider=provider_name,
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
