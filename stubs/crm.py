from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


@dataclass(frozen=True)
class MemberContact:
    contact_id: str
    enterprise_id: str
    enterprise_short_name: str
    is_membership_active: bool
    is_primary_contact: bool
    bound_openid: str | None = None


class MemberDirectory(Protocol):
    async def find_member_contact_by_phone(self, phone: str) -> MemberContact | None: ...


class InMemoryCrmStub:
    """Inject fictional contacts in tests; replace this adapter when CRM is integrated."""

    def __init__(self, contacts: dict[str, MemberContact] | None = None):
        self._contacts = contacts or {}

    async def find_member_contact_by_phone(self, phone: str) -> MemberContact | None:
        return self._contacts.get(phone)
