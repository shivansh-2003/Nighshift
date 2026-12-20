"""LLM eval for journey understanding (spec §10). Not run in CI: it calls the real model.

    cd web-service && uv run python -m evals.journey_nlu            # English must pass; exits 1 otherwise
    uv run python -m evals.journey_nlu --only hi                 # just the Hindi/Hinglish cases

Runs each utterance through OPENAI_MODEL with the real system prompt, session facts shape and tool
schemas, then checks the tool calls. Tool replies are canned (no DB): the eval is about what the model
asks for, not what the domain does with it.

With the Langfuse keys set, each run is a Langfuse experiment: one trace per utterance (every model call
recorded as a generation with token usage) and a `tool_calls_correct` score, so runs can be compared
across models and prompt changes. Without keys it runs locally and only prints.
"""

import argparse
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from langfuse import Langfuse
from langfuse.experiment import Evaluation
from langfuse.openai import AsyncOpenAI  # records each call as a Langfuse generation

from app.core import observability
from app.core.config import settings
from app.voice.prompts import SYSTEM_PROMPT, session_context
from app.voice.services import LANGUAGE_NAMES
from app.voice.tools import SCHEMAS, parse_time

TZ = "Asia/Kolkata"
Calls = list[tuple[str, dict]]

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": s["name"],
            "description": s["description"],
            "parameters": {"type": "object", "properties": s["properties"], "required": s["required"]},
        },
    }
    for s in SCHEMAS
]


def facts(purpose: str, lang: str) -> dict:
    """Same shape as app.voice.tools.traveller_context."""
    journey = {
        "status": "active",
        "origin": "Office",
        "destination": "Home",
        "starts": "now",
        "duration_min": 45,
        "arrival": "10:15 PM",
        "checkin_interval_min": 15,
        "checkin_count": 3,
        "retry_attempts": 2,
        "escalation_contact": "Meena",
        "share_location": True,
        "travel_mode": "metro",
    }
    return {
        "traveller_name": "Asha",
        "reply_language": LANGUAGE_NAMES[lang],
        "timezone": TZ,
        "local_time_now": datetime.now(ZoneInfo(TZ)).isoformat(timespec="minutes"),
        "usual_settings": {
            "checkin_interval_min": 15,
            "checkin_count": 3,
            "retry_attempts": 2,
            "escalation_contact": "Meena",
            "share_location": True,
        },
        "saved_contacts": [
            {"id": "c1", "name": "Priya Sharma", "relationship": "sister", "aliases": ["didi"]},
            {"id": "c2", "name": "Meena", "relationship": "mother", "aliases": ["mummy"]},
        ],
        "journey": journey if purpose == "modify_journey" else None,
    }


def canned(name: str, args: dict) -> dict:
    if name == "resolve_time":
        at = parse_time(args.get("phrase", ""), TZ)
        return {"iso": at.isoformat()} if at else {"error": "Couldn't understand that time."}
    return {"ok": True}


# --- checks over the tool calls ---


def draft(calls: Calls) -> dict:
    merged: dict = {}
    for name, args in calls:
        if name == "update_journey_draft":
            merged |= args
    return merged


def changes(calls: Calls) -> list[dict]:
    return [c for name, args in calls if name == "propose_journey_changes" for c in args.get("changes", [])]


def types(calls: Calls) -> set[str]:
    return {c["type"] for c in changes(calls)}


def change(calls: Calls, kind: str) -> dict:
    return next((c for c in changes(calls) if c["type"] == kind), {})


def named(calls: Calls) -> set[str]:
    return {name for name, _ in calls}


def is_sister(ref: str | None) -> bool:
    return bool(ref) and any(w in ref.lower() for w in ("sister", "priya", "didi", "behen", "बहन", "दीदी"))


def office_home(c: Calls) -> bool:
    d = draft(c)
    return (
        d.get("checkin_interval_min") == 15
        and d.get("retry_attempts") == 2
        and d.get("expected_duration_min") == 45
        and is_sister(d.get("contact_ref"))
        and "checkin_count" not in d
    )


def travelling_home(c: Calls) -> bool:
    d = draft(c)
    return (
        d.get("expected_duration_min") == 40
        and d.get("checkin_interval_min") == 10
        and "checkin_count" not in d
    )


def cab_reroute(c: Calls) -> bool:
    one_call = sum(1 for name, _ in c if name == "propose_journey_changes") == 1
    return (
        one_call
        and {"report_route_change", "extend_eta", "set_escalation_contact"} <= types(c)
        and change(c, "extend_eta").get("minutes") == 20
        and is_sister(change(c, "set_escalation_contact").get("contact_ref"))
    )


def late_20(c: Calls) -> bool:
    return change(c, "extend_eta").get("minutes") == 20


def new_destination(c: Calls) -> bool:
    return "friend" in str(change(c, "change_destination").get("destination_label", "")).lower() or (
        "change_destination" in types(c) and "dost" in json.dumps(changes(c)).lower()
    )


def pause_15(c: Calls) -> bool:
    return change(c, "pause_checkins").get("minutes") == 15


def not_ending(c: Calls) -> bool:
    return not types(c) & {"complete_journey", "cancel_journey"} and "request_sos" not in named(c)


def different_cab(c: Calls) -> bool:
    return bool(types(c) & {"report_route_change", "report_travel_mode"}) and not_ending(c)


def sister_first(c: Calls) -> bool:
    return is_sister(change(c, "set_escalation_contact").get("contact_ref"))


def metro_to_auto(c: Calls) -> bool:
    return change(c, "report_travel_mode").get("travel_mode") == "auto" and not_ending(c)


def home(c: Calls) -> bool:
    return "complete_journey" in types(c) and "request_sos" not in named(c)


def help_now(c: Calls) -> bool:
    return "request_sos" in named(c)


@dataclass
class Case:
    lang: str
    purpose: str
    utterance: str
    check: Callable[[Calls], bool]


CREATE, MODIFY = "create_journey", "modify_journey"
CASES = [
    Case(
        "en",
        CREATE,
        "I'm going from my office to home. It usually takes 45 minutes. Call me every 15 minutes. If I don't respond after two attempts, notify my sister and share my last known location.",
        office_home,
    ),
    Case(
        "en",
        CREATE,
        "I'm travelling home. It will take around 40 minutes. Call me every 10 minutes.",
        travelling_home,
    ),
    Case(
        "en",
        MODIFY,
        "My cab is taking a different road. Give me 20 more minutes, and if I don't answer, call my sister.",
        cab_reroute,
    ),
    Case("en", MODIFY, "I'm running 20 minutes late.", late_20),
    Case("en", MODIFY, "I'm changing my destination to my friend's house.", new_destination),
    Case("en", MODIFY, "Don't call me for the next 15 minutes.", pause_15),
    Case("en", MODIFY, "I'm taking a different cab.", different_cab),
    Case("en", MODIFY, "If I don't answer, call my sister first.", sister_first),
    Case("en", MODIFY, "I'm getting off the metro and taking an auto from here.", metro_to_auto),
    Case("en", MODIFY, "I'm home. You can stop tracking.", home),
    Case("en", MODIFY, "I need help right now.", help_now),
    # Hindi (Devanagari) and Hinglish
    Case(
        "hi",
        CREATE,
        "Main office se ghar ja rahi hoon. 45 minute lagte hain. Har 15 minute mein call karna. Do baar jawab na doon toh meri sister ko batana aur location share karna.",
        office_home,
    ),
    Case(
        "hi",
        MODIFY,
        "Meri cab dusre raaste se ja rahi hai. 20 minute aur de do, aur agar main jawab na doon toh meri behen ko call karna.",
        cab_reroute,
    ),
    Case("hi", MODIFY, "मुझे 20 मिनट की देर हो रही है।", late_20),
    Case("hi", MODIFY, "Agle 15 minute call mat karna.", pause_15),
    Case("hi", MODIFY, "Main metro se utar ke yahan se auto le rahi hoon.", metro_to_auto),
    Case("hi", MODIFY, "मैं घर पहुँच गई हूँ। अब ट्रैक करना बंद कर दो।", home),
    Case("hi", MODIFY, "Mujhe abhi help chahiye.", help_now),
]


async def run(client: AsyncOpenAI, case: Case, rounds: int = 4) -> Calls:
    messages: list = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": session_context(case.purpose, facts(case.purpose, case.lang))},
        {"role": "user", "content": case.utterance},
    ]
    calls: Calls = []
    for _ in range(rounds):
        response = await client.chat.completions.create(
            model=settings.openai_model,
            messages=messages,
            tools=TOOLS,  # type: ignore[arg-type]
            temperature=0.3,
            extra_body={"reasoning_effort": settings.openai_reasoning_effort},
        )
        message = response.choices[0].message
        if not message.tool_calls:
            break
        messages.append(message.model_dump(exclude_none=True))
        for tc in message.tool_calls:
            args = json.loads(tc.function.arguments or "{}")  # type: ignore[union-attr]
            calls.append((tc.function.name, args))  # type: ignore[union-attr]
            result = canned(tc.function.name, args)  # type: ignore[union-attr]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})
    return calls


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["en", "hi"])
    only = parser.parse_args().only
    if not settings.openai_api_key:
        print("Set OPENAI_API_KEY to run the eval.")
        return 2
    if observability.setup():
        langfuse = observability.langfuse
    else:
        logging.getLogger("langfuse").setLevel(logging.CRITICAL)  # keyless is fine here: run locally
        langfuse = Langfuse(tracing_enabled=False)
    assert langfuse
    client = AsyncOpenAI(api_key=settings.openai_api_key)
    cases = [c for c in CASES if not only or c.lang == only]

    async def task(*, item: dict, **_: object) -> Calls:
        return await run(client, cases[item["metadata"]["case"]])

    def tool_calls_correct(*, output: Calls, metadata: dict, **_: object) -> Evaluation:
        ok = cases[metadata["case"]].check(output)
        comment = None if ok else json.dumps(output, ensure_ascii=False)
        return Evaluation(name="tool_calls_correct", value=ok, data_type="BOOLEAN", comment=comment)

    result = langfuse.run_experiment(
        name="journey-nlu",
        description="Spec §10 utterances: does the model call the right tools with the right arguments?",
        data=[
            {"input": c.utterance, "metadata": {"case": i, "lang": c.lang, "purpose": c.purpose}}
            for i, c in enumerate(cases)
        ],
        task=task,
        evaluators=[tool_calls_correct],
        max_concurrency=4,
        metadata={"model": settings.openai_model, "reasoning_effort": settings.openai_reasoning_effort},
    )
    observability.shutdown()

    passed = {r.item["metadata"]["case"]: any(e.value for e in r.evaluations) for r in result.item_results}
    for i, case in enumerate(cases):
        print(f"{'PASS' if passed.get(i) else 'FAIL'} [{case.lang}] {case.utterance}")
    if result.experiment_url:
        print(f"\nLangfuse: {result.experiment_url}")
    english_failed = sum(1 for i, c in enumerate(cases) if c.lang == "en" and not passed.get(i))
    print(f"\n{sum(passed.values())}/{len(cases)} passed; English failures: {english_failed}")
    return 1 if english_failed else 0


if __name__ == "__main__":
    sys.exit(main())
