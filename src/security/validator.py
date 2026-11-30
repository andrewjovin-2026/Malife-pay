import re
from dataclasses import dataclass

@dataclass
class ValidationResult:
    valid: bool
    reason: str = ""

def normalize_tz_phone(phone: str) -> str:
    d = re.sub(r"\D", "", phone or "")
    if d.startswith("255") and len(d) == 12: return d
    if d.startswith("0") and len(d) == 10: return "255" + d[1:]
    if len(d) == 9 and d[0] in ("6", "7"): return "255" + d
    return ""

def validate_transfer(amount: int, phone: str) -> ValidationResult:
    if amount is None or amount < 100: return ValidationResult(False, "Kiasi cha chini ni TZS 100.")
    if amount > 5_000_000: return ValidationResult(False, "Kiasi kimezidi kikomo.")
    if not normalize_tz_phone(phone): return ValidationResult(False, "Namba ya simu si sahihi.")
    return ValidationResult(True, "OK")
