"""Langfuse wiring: Pipecat's spans are exported with the trace attributes, phone numbers never leave."""

import asyncio

import pytest
from langfuse import Langfuse, propagate_attributes
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import NonRecordingSpan, set_span_in_context

from app.core.observability import mask_phone_numbers, redact_phone_numbers, should_export_span


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("call my brother on 98765 43210 please", "call my brother on [phone] please"),
        ("+919876543210", "[phone]"),
        ('{"phone": "+91 98765 43210", "alt": "+1 415 555 2671"}', '{"phone": "[phone]", "alt": "[phone]"}'),
        # Not phone numbers: ids, timestamps, durations survive untouched.
        ("journey 4262844d-8148-4750-9645-da5b006e6aba", "journey 4262844d-8148-4750-9645-da5b006e6aba"),
        ("2026-12-12T10:41:29.309976+05:30", "2026-12-12T10:41:29.309976+05:30"),
        ("3 check-ins every 15 min, arriving 10:41 PM", "3 check-ins every 15 min, arriving 10:41 PM"),
    ],
)
def test_redact_phone_numbers(text, expected):
    assert redact_phone_numbers(text) == expected


async def test_pipecat_spans_reach_langfuse_tagged_and_masked():
    exported = InMemorySpanExporter()
    provider = TracerProvider()  # local provider: the test leaves the global one alone
    langfuse = Langfuse(
        public_key="pk-lf-test",
        secret_key="sk-lf-test",
        tracer_provider=provider,
        span_exporter=exported,  # no network
        should_export_span=should_export_span,
        mask_otel_spans=mask_phone_numbers,
    )
    pipecat, turn_tracer = provider.get_tracer("pipecat"), provider.get_tracer("pipecat.turn")

    async def voice_session() -> None:
        # Pipecat's pattern: a conversation span, then children parented through contexts it builds
        # with set_span_in_context, from inside the pipeline's own asyncio tasks.
        conversation = pipecat.start_span("conversation")
        parent = set_span_in_context(NonRecordingSpan(conversation.get_span_context()))
        turn = turn_tracer.start_span("turn", context=parent)
        stt = pipecat.start_span(
            "stt", context=set_span_in_context(NonRecordingSpan(turn.get_span_context()))
        )
        stt.set_attribute("transcript", "if I don't answer call 98765 43210")
        stt.set_attribute("gen_ai.system", "sarvam")
        for span in (stt, turn, conversation):
            span.end()
        provider.get_tracer("sqlalchemy").start_span("SELECT").end()  # not ours to send

    with propagate_attributes(
        user_id="user-uuid", session_id="session-uuid", trace_name="web_create_journey", tags=["voice"]
    ):
        await asyncio.create_task(voice_session())  # a task, like Pipecat's pipeline
    langfuse.flush()

    spans = {s.name: s for s in exported.get_finished_spans()}
    assert set(spans) == {"conversation", "turn", "stt"}  # Pipecat kept, unrelated scope dropped
    for span in spans.values():
        assert span.attributes["user.id"] == "user-uuid"
        assert span.attributes["session.id"] == "session-uuid"
        assert span.attributes["langfuse.trace.name"] == "web_create_journey"
    assert spans["stt"].attributes["transcript"] == "if I don't answer call [phone]"
    langfuse.shutdown()
