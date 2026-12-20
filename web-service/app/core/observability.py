"""Langfuse observability. One client, created at startup when the Langfuse keys are set.

The Langfuse SDK registers the OpenTelemetry tracer provider itself, so Pipecat's voice spans
(conversation, turns, STT, LLM, TTS with TTFB) and any Langfuse observations land in one project.
Callers group spans into traces with `langfuse.propagate_attributes`.

Phone numbers never reach Langfuse: every exported span is masked first (spec: no phone numbers in
traces). If masking ever fails, Langfuse drops the batch rather than sending it unmasked.
"""

import phonenumbers
from langfuse import Langfuse, is_default_export_span
from langfuse.types import AttributeValue, MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch
from opentelemetry.sdk.trace import ReadableSpan

from app.core.config import settings

PHONE_MASK = "[phone]"
DEFAULT_REGION = "IN"  # how numbers without a country code are read; NightShift launches in India

langfuse: Langfuse | None = None


def redact_phone_numbers(text: str) -> str:
    """Replace every valid phone number, in any common format. UUIDs, timestamps and durations survive.
    ponytail: numbers spoken as words ("nine eight seven…") aren't caught."""
    matches = phonenumbers.PhoneNumberMatcher(text, DEFAULT_REGION, leniency=phonenumbers.Leniency.VALID)
    for m in reversed(list(matches)):
        text = text[: m.start] + PHONE_MASK + text[m.end :]
    return text


def _masked(value: AttributeValue) -> AttributeValue:
    if isinstance(value, str):
        return redact_phone_numbers(value)
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
        return tuple(redact_phone_numbers(v) for v in value)
    return value


def mask_phone_numbers(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult:
    patches = {}
    for span_id, span in params.spans.items():
        changed: dict[str, AttributeValue] = {}
        for key, value in span.attributes.items():
            masked = _masked(value)
            if masked != (tuple(value) if isinstance(value, list) else value):
                changed[key] = masked
        if changed:
            patches[span_id] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches)


def should_export_span(span: ReadableSpan) -> bool:
    """Langfuse's default (its own and LLM spans) plus every Pipecat span. Pipecat isn't on Langfuse's
    list of known instrumentations, so without this its turn and STT/TTS spans would be dropped."""
    scope = span.instrumentation_scope.name if span.instrumentation_scope else ""
    return is_default_export_span(span) or scope == "pipecat" or scope.startswith("pipecat.")


def setup() -> bool:
    """Create the client once at startup. Without keys nothing is traced and nothing is sent."""
    global langfuse
    if langfuse is None and settings.langfuse_public_key and settings.langfuse_secret_key:
        langfuse = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            base_url=settings.langfuse_base_url,
            environment=settings.app_env,
            should_export_span=should_export_span,
            mask_otel_spans=mask_phone_numbers,
        )
    return langfuse is not None


def shutdown() -> None:
    """Flush buffered spans before the process exits."""
    if langfuse:
        langfuse.shutdown()
