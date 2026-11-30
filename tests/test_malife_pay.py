import unittest
from src.agent.parser import parse_payment_command
from src.providers.sandbox import SandboxProvider
from src.security.validator import validate_transfer

class TestMalifePay(unittest.TestCase):
    def test_flow(self):
        intent = parse_payment_command("Tuma elfu 15 kwa 0784123456 kupitia Airtel Money")
        self.assertEqual(intent.amount, 15000)
        self.assertEqual(intent.recipient, "255784123456")
        self.assertEqual(intent.provider, "AIRTEL_MONEY")
        self.assertTrue(validate_transfer(intent.amount, intent.recipient).valid)
        receipt = SandboxProvider(intent.provider).send_money(intent.amount, intent.recipient)
        self.assertEqual(receipt.status, "PENDING_USER_CONFIRMATION")
        self.assertTrue(receipt.reference.startswith("MLF-"))

if __name__ == "__main__":
    unittest.main()
