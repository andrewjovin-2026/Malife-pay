import uuid
from src.providers.base import PaymentProvider, TransactionReceipt

class SandboxProvider(PaymentProvider):
    def __init__(self, provider_name: str = "SANDBOX_WALLET"):
        self.provider_name = provider_name

    def send_money(self, amount: int, recipient: str) -> TransactionReceipt:
        ref = f"MLF-{uuid.uuid4().hex[:10].upper()}"
        return TransactionReceipt("PENDING_USER_CONFIRMATION", self.provider_name, ref, f"[MalifePay] TZS {amount:,} -> {recipient} ({self.provider_name}, Ref: {ref})")
