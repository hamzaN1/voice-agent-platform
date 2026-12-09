"""Prompt compiler: snapshot per role, determinism, and skill gating.

Snapshots live in tests/snapshots/. After an intended prompt change, run
``UPDATE_SNAPSHOTS=1 pytest tests/test_compiler.py`` and review the diff.
"""

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from vap.employees.compiler import compile_employee, is_open, runtime_context
from vap.employees.config import EmployeeConfig, TransferTarget
from vap.employees.presets import preset_profile
from vap.employees.profile import BusinessProfile
from vap.employees.templates import TEMPLATES

SNAP = Path(__file__).parent / "snapshots"
PRESET_FOR_ROLE = {
    "receptionist": "dental",
    "appointment_setter": "dental",
    "lead_qualifier": "home_services",
    "after_hours": "home_services",
    "support": "salon",
}


def _render(role: str) -> str:
    config = TEMPLATES[role].default_config()
    transfer = config.skill("transfer")
    if transfer:
        transfer.targets = [TransferTarget(label="Front desk", number="6002")]
    compiled = compile_employee(config, preset_profile(PRESET_FOR_ROLE[role]), "Acme Co")
    tools = json.dumps(compiled.tools_dict(), indent=2, sort_keys=True)
    return f"GREETING: {compiled.greeting}\n\n{compiled.system_prompt}\nTOOLS:\n{tools}\n"


@pytest.mark.parametrize("role", sorted(TEMPLATES))
def test_role_snapshot(role):
    out = _render(role)
    path = SNAP / f"prompt_{role}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.write_text(out)
    assert out == path.read_text(), f"prompt for {role} changed; see {path}"


def test_deterministic():
    assert _render("appointment_setter") == _render("appointment_setter")


def test_tools_follow_skills():
    profile = preset_profile("dental")
    base = TEMPLATES["appointment_setter"].default_config()
    names = {t.name for t in compile_employee(base, profile, "X").tools}
    assert {"check_availability", "book_appointment", "cancel_appointment"} <= names

    no_cancel = base.model_copy(deep=True)
    no_cancel.skill("booking").allow_cancel = False
    names = {t.name for t in compile_employee(no_cancel, profile, "X").tools}
    assert "cancel_appointment" not in names and "book_appointment" in names

    bare = EmployeeConfig(role="receptionist")
    compiled = compile_employee(bare, profile, "X")
    assert [t.name for t in compiled.tools] == ["end_call"]
    assert "You cannot book" in compiled.system_prompt


def test_booking_limited_to_selected_services():
    config = TEMPLATES["appointment_setter"].default_config()
    config.skill("booking").services = ["Cleaning", "Checkup"]
    tools = {t.name: t for t in compile_employee(config, preset_profile("dental"), "X").tools}
    assert tools["book_appointment"].properties["service"]["enum"] == ["Cleaning", "Checkup"]


def test_rules_are_phrased_once():
    config = EmployeeConfig(
        role="receptionist",
        rules={
            "never": ["Never quote prices.", "discuss competitors"],
            "always": ["Always confirm spelling of names"],
            "escalate_when": ["the caller is angry"],
        },
    )
    prompt = compile_employee(config, BusinessProfile(), "X").system_prompt
    assert "- Never quote prices." in prompt
    assert "- Never discuss competitors." in prompt
    assert "- Always confirm spelling of names." in prompt
    assert "Never never" not in prompt and "Always always" not in prompt
    assert "If the caller is angry, tell them a person will need to help." in prompt


def test_publish_validation():
    profile = preset_profile("dental")
    ok = TEMPLATES["appointment_setter"].default_config()
    assert ok.validate_for_publish(profile) == []
    assert ok.validate_for_publish(BusinessProfile())  # no services, no hours
    rec = TEMPLATES["receptionist"].default_config()  # transfer with no targets
    assert any("transfer" in p.lower() for p in rec.validate_for_publish(profile))


def test_runtime_context_open_closed_and_dates():
    profile = preset_profile("dental")
    tue_10 = datetime(2026, 12, 8, 10, 0)  # Tuesday
    sun = datetime(2026, 12, 13, 10, 0)
    assert is_open(profile, tue_10) and not is_open(profile, sun)
    ctx = runtime_context(profile, tue_10, caller_number="5550101", caller_name="Ana")
    assert "Tuesday December 8, 2026, 10:00" in ctx
    assert "open right now" in ctx and "returning caller on file as Ana" in ctx
    assert "- Monday December 14 = 2026-12-14" in ctx
