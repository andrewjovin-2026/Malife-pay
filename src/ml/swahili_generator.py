import json
import random
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.security.guardrails import mask_phone


class SwahiliKiuniSynthesizer:
    """
    Generates large-scale Swahili payment & conversational examples (30,000+),
    performs morphological/street ('kiuni') variations, analyzes token/intent coverage,
    and expands its own kiuni lexicon across iterations.
    """

    BASE_VERBS = [
        "tuma",
        "nitumie",
        "mtumie",
        "lipa",
        "mlipe",
        "weka",
        "muwekee",
        "rusha",
        "mrushie",
        "chomeka",
        "sukuma",
        "dondosha",
    ]

    KIUNI_MODIFIERS = [
        "fasta",
        "chap",
        "haraka",
        "sasa hivi",
        "kwa fujo",
        "bila chenga",
        "kiaina",
        "mwanangu",
        "mzee",
        "boss",
    ]

    CONNECTORS = [
        "kwenda",
        "kwa",
        "kwa namba",
        "namba",
        "kwenda namba",
        "kwa akaunti",
        "to",
    ]

    CONTACTS = [
        "Andrew Jovin",
        "Amina",
        "Juma",
        "Neema",
        "Baraka",
        "Salma",
        "Hassan",
        "Zainab",
        "Kelvin",
        "Rehema",
    ]

    PHONES = [
        "0712000111",
        "0724634379",
        "0610476071",
        "0755123456",
        "0688998877",
        "0765432109",
    ]

    AMOUNT_PHRASES = [
        ("5000", 5000.0),
        ("10000", 10000.0),
        ("15000", 15000.0),
        ("20000", 20000.0),
        ("50000", 50000.0),
        ("elfu tano", 5000.0),
        ("elfu kumi", 10000.0),
        ("elfu kumi na tano", 15000.0),
        ("elfu ishirini", 20000.0),
        ("elfu hamsini", 50000.0),
        ("laki moja", 100000.0),
        ("nusu laki", 50000.0),
        ("5k", 5000.0),
        ("10k", 10000.0),
        ("20k", 20000.0),
        ("buku tano", 5000.0),
        ("buku kumi", 10000.0),
        ("buku ishirini", 20000.0),
    ]

    CONFIRM_PHRASES = [
        "ndiyo",
        "ndio",
        "yes",
        "sawa",
        "poa",
        "tuma tu",
        "fanya hivyo",
        "hakika",
        "piga mzigo",
        "enda nalo",
    ]

    CANCEL_PHRASES = [
        "hapana",
        "no",
        "ghairi",
        "sitisha",
        "acha",
        "usitume",
        "cancel",
        "futa",
        "weka kando",
    ]

    def __init__(self, lexicon_path: str = "data/kiuni_lexicon.json", seed: int = 2026) -> None:
        self.lexicon_path = Path(lexicon_path)
        self.rng = random.Random(seed)
        self.learned_kiuni_tokens: List[str] = self._load_lexicon()

    def _load_lexicon(self) -> List[str]:
        if not self.lexicon_path.exists():
            return []
        try:
            data = json.loads(self.lexicon_path.read_text(encoding="utf-8"))
            tokens = data.get("learned_kiuni_tokens", [])
            return [str(t) for t in tokens if isinstance(t, str) and t.strip()]
        except Exception:
            return []

    def _save_lexicon(self) -> None:
        self.lexicon_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "learned_kiuni_tokens": self.learned_kiuni_tokens,
            "total_learned": len(self.learned_kiuni_tokens),
        }
        self.lexicon_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def invent_kiuni_words(self, count: int = 12) -> List[str]:
        """
        Invents ('kubuni') fresh kiuni tokens by combining street prefixes/roots with
        iteration markers and appends them to the evolving lexicon.
        """
        roots = ["rush", "chom", "suk", "dond", "wek", "lip", "tum", "piga"]
        suffixes = ["chap", "kiuni", "mzuka", "fleva", "gonga", "waka"]
        created: List[str] = []
        existing = set(self.learned_kiuni_tokens)

        for idx in range(count):
            r = self.rng.choice(roots)
            s = self.rng.choice(suffixes)
            candidate = f"{r}{s}{len(existing) + idx + 1}"
            if candidate not in existing:
                existing.add(candidate)
                created.append(candidate)

        self.learned_kiuni_tokens.extend(created)
        self._save_lexicon()
        return created

    def _chakachua_text(self, text: str) -> str:
        """Applies light street ('kujichakachua') variation such as casing or extra spacing."""
        mode = self.rng.randint(0, 3)
        if mode == 1:
            return text.upper()
        if mode == 2:
            return text.lower()
        if mode == 3 and self.learned_kiuni_tokens:
            extra = self.rng.choice(self.learned_kiuni_tokens)
            return f"{text} {extra}"
        return text

    def generate_records(
        self,
        total_count: int = 32000,
        invent_new_kiuni_count: int = 15,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        Generates `total_count` (default 32,000+) Swahili payment & conversational records,
        invents new kiuni words, expands lexicon, and returns (records, analysis_report).
        """
        invented = self.invent_kiuni_words(count=invent_new_kiuni_count)
        all_verbs = list(self.BASE_VERBS) + invented

        records: List[Dict[str, Any]] = []
        intent_counter: Counter[str] = Counter()
        token_counter: Counter[str] = Counter()

        for i in range(total_count):
            roll = i % 10
            if roll < 6:
                # 60% send_money commands (mix of phone, contact, kiuni modifiers & invented kiuni)
                verb = self.rng.choice(all_verbs)
                amt_phrase, amt_val = self.rng.choice(self.AMOUNT_PHRASES)
                conn = self.rng.choice(self.CONNECTORS)
                use_phone = (i % 2 == 0)
                if use_phone:
                    raw_phone = self.rng.choice(self.PHONES)
                    target_disp = mask_phone(raw_phone) or "<PHONE>"
                    rec_type = "phone"
                else:
                    target_disp = self.rng.choice(self.CONTACTS)
                    rec_type = "contact"

                mod = f" {self.rng.choice(self.KIUNI_MODIFIERS)}" if (i % 3 == 0) else ""
                raw_cmd = f"{verb} {amt_phrase} {conn} {target_disp}{mod}".strip()
                final_raw = self._chakachua_text(raw_cmd)
                intent = "send_money"
                outcome = "needs_confirmation"
                amount: Optional[float] = amt_val

            elif roll == 6:
                # 10% send_money completed / staged variants
                verb = self.rng.choice(self.BASE_VERBS)
                amt_phrase, amt_val = self.rng.choice(self.AMOUNT_PHRASES)
                target_disp = self.rng.choice(self.CONTACTS)
                final_raw = self._chakachua_text(f"{verb} {amt_phrase} kwa {target_disp}")
                intent = "send_money"
                outcome = "completed"
                rec_type = "contact"
                amount = amt_val

            elif roll == 7:
                # 10% confirmation responses
                final_raw = self._chakachua_text(self.rng.choice(self.CONFIRM_PHRASES))
                intent = "confirm_payment"
                outcome = "completed"
                rec_type = "none"
                amount = None

            elif roll == 8:
                # 10% cancellation responses
                final_raw = self._chakachua_text(self.rng.choice(self.CANCEL_PHRASES))
                intent = "cancel_payment"
                outcome = "cancelled"
                rec_type = "none"
                amount = None

            else:
                # 10% incomplete / clarification prompts (missing amount or ambiguous)
                verb = self.rng.choice(all_verbs)
                target_disp = self.rng.choice(self.CONTACTS)
                final_raw = self._chakachua_text(f"{verb} kwa {target_disp}")
                intent = "clarify_amount"
                outcome = "needs_amount"
                rec_type = "contact"
                amount = None

            norm_text = " ".join(final_raw.lower().split())
            intent_counter[intent] += 1
            for tok in norm_text.split():
                token_counter[tok] += 1

            records.append(
                {
                    "session_id": f"synth-sw-{i // 2}",
                    "raw_text": final_raw,
                    "normalized_text": norm_text,
                    "outcome_status": outcome,
                    "extracted_intent": intent,
                    "extracted_recipient_type": rec_type,
                    "extracted_amount": amount,
                    "currency": "TZS",
                    "provider": "sandbox",
                }
            )

        analysis = {
            "generated_total": len(records),
            "intent_distribution": dict(intent_counter),
            "unique_tokens": len(token_counter),
            "top_tokens": token_counter.most_common(12),
            "newly_invented_kiuni": invented,
            "total_learned_kiuni_lexicon": len(self.learned_kiuni_tokens),
        }
        return records, analysis
