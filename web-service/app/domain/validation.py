"""Input normalisation shared by profiles and contacts."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import phonenumbers

from app.core.errors import Invalid


def normalize_phone(raw: str) -> str:
    """Return E.164 or raise Invalid. Numbers must include the country code (+91…)."""
    try:
        number = phonenumbers.parse(raw, None)
    except phonenumbers.NumberParseException as e:
        raise Invalid(
            "Enter the phone number with its country code, e.g. +91 98765 43210.", field="phone"
        ) from e
    if not phonenumbers.is_valid_number(number):
        raise Invalid("That phone number isn't valid. Check the digits and country code.", field="phone")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def validate_timezone(tz: str) -> str:
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise Invalid(f"Unknown timezone {tz!r}.", field="timezone") from e
    return tz
