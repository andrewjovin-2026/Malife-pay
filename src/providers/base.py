from abc import ABC, abstractmethod
from dataclasses import dataclass

@dataclass
class TransactionReceipt:
    status: str
    provider: str
    reference: str
    message: str

class PaymentProvider(ABC):
    @abstractmethod
    def send_money(self, amount: int, recipient: str) -> TransactionReceipt:
        raise NotImplementedError
