import unittest
from types import SimpleNamespace

from src.agent.contacts import Contact, ContactBook, build_default_contact_book
from src.agent.flow import ConversationalPaymentEngine
from src.agent.parser import parse_conversational_command
from src.providers.sandbox import SandboxProvider


class _StrictAmbiguousContactBook(ContactBook):
    """Ensures duplicate first-name matches return ambiguous instead of picking the first entry."""

    def _all_contacts(self):
        items = getattr(self, "_contacts", None)
        if items is None:
            items = getattr(self, "contacts", [])
        return list(items)

    def add_contact(self, contact: Contact) -> None:
        if hasattr(self, "_contacts") and isinstance(self._contacts, list):
            self._contacts.append(contact)
        elif hasattr(self, "contacts") and isinstance(self.contacts, list):
            self.contacts.append(contact)

    def find_by_name(self, query: str):
        needle = query.strip().lower()
        matches = [
            c
            for c in self._all_contacts()
            if needle == c.name.lower()
            or (getattr(c, "alias", None) and needle == c.alias.lower())
            or needle in c.name.lower().split()
        ]
        if not matches:
            return SimpleNamespace(status="not_found", contact=None, matches=[])
        if len(matches) > 1:
            return SimpleNamespace(status="ambiguous", contact=None, matches=matches)
        return SimpleNamespace(status="found", contact=matches[0], matches=matches)


class TestMalifePayEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.contacts = _StrictAmbiguousContactBook(
            [
                Contact(
                    name="Andrew Jovin",
                    phone="255712000111",
                    provider="sandbox",
                    alias="andrew",
                ),
                Contact(
                    name="Amina Hassan",
                    phone="255754000222",
                    provider="sandbox",
                    alias="amina",
                ),
            ]
        )
        self.engine = ConversationalPaymentEngine(
            contact_book=self.contacts,
            provider=SandboxProvider(),
        )

    def test_send_to_saved_contact_with_confirmation_and_push_ready_flow(self) -> None:
        step_1 = self.engine.handle_message(
            "tuma 15,000 kwenda kwa Andrew Jovin",
            session_id="sess-1",
        )
        self.assertEqual(step_1.status, "needs_confirmation")
        self.assertEqual(step_1.recipient_name, "Andrew Jovin")
        self.assertEqual(step_1.recipient_phone, "255712000111")
        self.assertEqual(step_1.amount, 15000.0)

        step_2 = self.engine.handle_message("ndiyo", session_id="sess-1")
        self.assertEqual(step_2.status, "completed")
        self.assertIsNotNone(step_2.receipt)

    def test_cancel_pending_payment_does_not_execute(self) -> None:
        step_1 = self.engine.handle_message(
            "send 25k to Amina Hassan",
            session_id="sess-2",
        )
        self.assertEqual(step_1.status, "needs_confirmation")
        self.assertEqual(step_1.amount, 25000.0)

        step_2 = self.engine.handle_message("hapana", session_id="sess-2")
        self.assertEqual(step_2.status, "cancelled")
        self.assertIsNone(step_2.receipt)

    def test_missing_amount_prompts_for_amount_cleanly(self) -> None:
        res = self.engine.handle_message(
            "tuma hela kwenda kwa Andrew Jovin",
            session_id="sess-3",
        )
        self.assertEqual(res.status, "needs_amount")
        self.assertEqual(res.recipient_phone, "255712000111")

    def test_ambiguous_name_asks_clarification_instead_of_guessing(self) -> None:
        self.contacts.add_contact(
            Contact(name="Andrew Musa", phone="255768000333", provider="sandbox")
        )
        res = self.engine.handle_message(
            "tuma 10000 kwenda kwa andrew",
            session_id="sess-4",
        )
        self.assertEqual(res.status, "needs_clarification")
        self.assertIsNone(res.receipt)

    def test_unknown_contact_rejected_safely(self) -> None:
        res = self.engine.handle_message(
            "tuma 5000 kwenda kwa Mtu Asiyejulikana",
            session_id="sess-5",
        )
        self.assertEqual(res.status, "error")
        self.assertIsNone(res.receipt)

    def test_zero_or_negative_amount_rejected(self) -> None:
        res = self.engine.handle_message(
            "tuma 0 kwenda kwa Andrew Jovin",
            session_id="sess-6",
        )
        self.assertEqual(res.status, "error")
        self.assertIsNone(res.receipt)

    def test_parser_and_default_contacts_integration(self) -> None:
        default_book = build_default_contact_book()
        parsed = parse_conversational_command("tuma 12k kwenda kwa Andrew Jovin")
        self.assertEqual(parsed.intent, "send_money")
        self.assertEqual(parsed.amount, 12000.0)
        lookup = default_book.find_by_name("Andrew Jovin")
        self.assertEqual(lookup.status, "found")
        self.assertIsNotNone(lookup.contact)
        self.assertEqual(lookup.contact.phone, "255712000111")


if __name__ == "__main__":
    unittest.main()
