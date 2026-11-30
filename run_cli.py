import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent.contacts import build_default_contact_book
from src.agent.flow import ConversationalPaymentEngine
from src.providers.sandbox import SandboxProvider
from src.security.audit_logger import TransactionEventLogger
from src.security.guardrails import PaymentSecurityGuardrails


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Interactive CLI runner for testing MalifePay conversational payments."
    )
    parser.add_argument("--session", default="cli-session-1")
    parser.add_argument("--audit-log", default=None)
    parser.add_argument("--max-amount", type=float, default=5_000_000.0)
    parser.add_argument("--cooldown", type=float, default=30.0)
    args = parser.parse_args()

    audit_logger = TransactionEventLogger(
        log_file=args.audit_log,
        logger_name="malifepay.cli.audit",
    )
    guardrails = PaymentSecurityGuardrails(
        event_logger=audit_logger,
        max_amount=args.max_amount,
        cooldown_seconds=args.cooldown,
    )
    engine = ConversationalPaymentEngine(
        contact_book=build_default_contact_book(),
        provider=SandboxProvider(),
        event_logger=audit_logger,
        guardrails=guardrails,
    )

    print("=== MalifePay Interactive Sandbox CLI ===")
    print("Type a payment command (e.g. 'tuma 15000 kwenda kwa Andrew Jovin'), or 'exit' to quit.\n")

    while True:
        try:
            raw = input("You> ")
        except (EOFError, KeyboardInterrupt):
            print("\nExiting MalifePay CLI. Kwaheri!")
            return 0

        command = raw.strip()
        if not command:
            continue
        if command.lower() in {"exit", "quit", "toka"}:
            print("Exiting MalifePay CLI. Kwaheri!")
            return 0

        response = engine.handle_message(command, session_id=args.session)
        print(f"MalifePay [{response.status}]> {response.message}")
        if response.receipt is not None:
            print(f"Receipt> {response.receipt}")


if __name__ == "__main__":
    raise SystemExit(main())
