"""Identity status shared by vendor discovery and pre-qualification."""

from enum import StrEnum


class IdentityStatus(StrEnum):
    # A name alone never exceeds UNVERIFIED.
    UNVERIFIED = "UNVERIFIED"
    REGISTRY_MATCHED = "REGISTRY_MATCHED"
    MULTI_SOURCE_CONFIRMED = "MULTI_SOURCE_CONFIRMED"
    CONFLICT = "CONFLICT"
