from dataclasses import dataclass
from typing import List, Literal, Optional


@dataclass(frozen=True)
class Contact:
    name: str
    phone: str
    provider: str = "sandbox"
    alias: Optional[str] = None


@dataclass(frozen=True)
class ContactLookupResult:
    status: Literal["found", "ambiguous", "not_found"]
    matches: List[Contact]
    message: str

    @property
    def contact(self) -> Optional[Contact]:
        if self.status == "found" and len(self.matches) == 1:
            return self.matches[0]
        return None


class ContactBook:
    """In-memory address book for resolving recipient names to phone numbers."""

    def __init__(self, contacts: Optional[List[Contact]] = None) -> None:
        self._contacts: List[Contact] = list(contacts) if contacts else []

    def add_contact(self, contact: Contact) -> None:
        self._contacts.append(contact)

    def find_by_name(self, query: str) -> ContactLookupResult:
        cleaned = " ".join(query.strip().lower().split())
        if not cleaned:
            return ContactLookupResult(
                status="not_found",
                matches=[],
                message="Jina la mpokeaji halijaingizwa.",
            )

        exact_matches = [
            c
            for c in self._contacts
            if c.name.lower() == cleaned or (c.alias and c.alias.lower() == cleaned)
        ]
        if len(exact_matches) == 1:
            match = exact_matches[0]
            return ContactLookupResult(
                status="found",
                matches=exact_matches,
                message=f"Mpokeaji amepatikana: {match.name} ({match.phone}).",
            )
        if len(exact_matches) > 1:
            return ContactLookupResult(
                status="ambiguous",
                matches=exact_matches,
                message="Wapo watu kadhaa wenye jina hilo. Tafadhali fafanua unamlenga yupi.",
            )

        partial_matches = [
            c
            for c in self._contacts
            if cleaned in c.name.lower() or (c.alias and cleaned in c.alias.lower())
        ]
        if len(partial_matches) == 1:
            match = partial_matches[0]
            return ContactLookupResult(
                status="found",
                matches=partial_matches,
                message=f"Mpokeaji amepatikana: {match.name} ({match.phone}).",
            )
        if len(partial_matches) > 1:
            return ContactLookupResult(
                status="ambiguous",
                matches=partial_matches,
                message="Majina yamefanana. Tafadhali chagua mpokeaji sahihi.",
            )

        return ContactLookupResult(
            status="not_found",
            matches=[],
            message=f"Hakuna namba iliyohifadhiwa kwa jina '{query.strip()}'.",
        )


def build_default_contact_book() -> ContactBook:
    """Default saved contacts for quick testing and conversational lookup."""
    return ContactBook(
        [
            Contact(
                name="Andrew Jovin",
                phone="255712000111",
                provider="mpesa",
                alias="andrew",
            ),
            Contact(
                name="Amina Hassan",
                phone="255754000222",
                provider="airtel",
                alias="amina",
            ),
        ]
    )