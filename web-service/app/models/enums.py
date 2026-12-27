"""Enums shared by tables and schemas (member names equal their values, so Python and Postgres agree)."""

from enum import StrEnum


class LocationSharing(StrEnum):
    off = "off"
    during_active_journey = "during_active_journey"


class EscalationPreference(StrEnum):
    sms_only = "sms_only"
    sms_then_call = "sms_then_call"


class ConsentStatus(StrEnum):
    pending = "pending"
    accepted = "accepted"
    declined = "declined"
    expired = "expired"
    revoked = "revoked"
    suspended = "suspended"


class JourneyStatus(StrEnum):
    draft = "draft"
    scheduled = "scheduled"
    active = "active"
    completed = "completed"
    cancelled = "cancelled"
    escalated = "escalated"


class Via(StrEnum):
    """Where a journey or a change came from (journeys.created_via, journey_changes.source)."""

    form = "form"
    voice_web = "voice_web"
    voice_call = "voice_call"


class Provenance(StrEnum):
    user_confirmed = "user_confirmed"
    system_generated = "system_generated"
    user_reported = "user_reported"
    estimated_or_unavailable = "estimated_or_unavailable"


class Actor(StrEnum):
    traveller_web = "traveller_web"
    traveller_voice_web = "traveller_voice_web"
    traveller_voice_call = "traveller_voice_call"
    system = "system"
    calling_service = "calling_service"


class ChangeStatus(StrEnum):
    proposed = "proposed"
    applied = "applied"
    rejected = "rejected"
    reverted = "reverted"
    expired = "expired"


class CheckInStatus(StrEnum):
    pending = "pending"
    claimed = "claimed"
    in_progress = "in_progress"
    confirmed_safe = "confirmed_safe"
    help_requested = "help_requested"
    no_answer = "no_answer"
    unreachable = "unreachable"
    failed = "failed"
    uncertain = "uncertain"
    skipped = "skipped"
    superseded = "superseded"


class VoicePurpose(StrEnum):
    create_journey = "create_journey"
    modify_journey = "modify_journey"


class InvitationStatus(StrEnum):
    open = "open"
    accepted = "accepted"
    declined = "declined"
    unknown_person = "unknown_person"
    superseded = "superseded"
    expired = "expired"


class CodePurpose(StrEnum):
    traveller_phone = "traveller_phone"
    contact_accept = "contact_accept"


class AlertKind(StrEnum):
    missed_checkins = "missed_checkins"
    help = "help"


class SmsKind(StrEnum):
    traveller_code = "traveller_code"
    invitation = "invitation"
    invitation_reminder = "invitation_reminder"
    contact_code = "contact_code"
    welcome = "welcome"
    missed_checkins_alert = "missed_checkins_alert"
    help_alert = "help_alert"
    closing = "closing"
    contact_unavailable = "contact_unavailable"


class SmsStatus(StrEnum):
    queued = "queued"
    sending = "sending"
    sent = "sent"
    delivered = "delivered"
    failed = "failed"
    cancelled = "cancelled"
