"""跟踪字段注册表与写入行为。"""

from __future__ import annotations

import uuid

import pytest

from app.errors import InvalidFieldValue, UnknownField
from app.models import CrmChangeLog
from app.opportunity_service import update_opportunity
from app.tracked_fields import (
    AMOUNT_FIELD,
    FIELD_BY_NAME,
    TRACKED_FIELD_NAMES,
    TRACKED_FIELDS,
    amount_significance,
    snapshot,
    validate_payload,
)
from tests.helpers import entries_for, make_opportunity, update_fields

EXPECTED_FIELDS = [
    "name",
    "owner_user_id",
    "stage",
    "win_probability",
    "expected_first_year_amount_fen",
    "membership_tier",
    "space_type",
    "seats_needed",
    "area_sqm",
    "expected_move_in_date",
    "expected_close_date",
    "lost_reason",
    "closed_at",
    "force_reason",
]


def test_registry_has_exactly_the_fourteen_tracked_fields():
    assert list(TRACKED_FIELD_NAMES) == EXPECTED_FIELDS
    assert len(TRACKED_FIELDS) == 14
    assert TRACKED_FIELD_NAMES[0] == "name"
    assert AMOUNT_FIELD == "expected_first_year_amount_fen"


def test_every_registered_field_has_a_type_and_label():
    for spec in TRACKED_FIELDS:
        assert spec.kind in {"text", "stage", "uuid", "int", "bigint", "decimal", "date",
                             "timestamptz"}
        assert spec.label


def test_unknown_field_is_rejected_with_422():
    with pytest.raises(UnknownField) as exc:
        validate_payload({"name": "x", "internal_score": 3})
    assert exc.value.status_code == 422
    assert exc.value.details["fields"] == ["internal_score"]


@pytest.mark.parametrize("stage", ["discovery", "proposal", "negotiation", "won", "lost"])
def test_known_stages_are_accepted(stage: str):
    assert validate_payload({"stage": stage})["stage"] == stage


def test_unknown_stage_is_rejected():
    with pytest.raises(InvalidFieldValue):
        validate_payload({"stage": "signed"})


def test_negative_amount_is_rejected():
    with pytest.raises(InvalidFieldValue) as exc:
        validate_payload({AMOUNT_FIELD: -1})
    assert exc.value.status_code == 422


def test_win_probability_above_100_is_rejected():
    with pytest.raises(InvalidFieldValue):
        validate_payload({"win_probability": 101})


def test_seats_must_be_integer():
    with pytest.raises(InvalidFieldValue):
        validate_payload({"seats_needed": 3.5})


def test_boolean_is_not_an_integer():
    with pytest.raises(InvalidFieldValue):
        validate_payload({"seats_needed": True})


def test_no_change_writes_no_history(session, clock):
    opportunity = make_opportunity(session, clock)
    before = len(entries_for(session, opportunity.id))
    entry = update_opportunity(
        session, opportunity, {"name": opportunity.name}, actor="bob", clock=clock
    )
    assert entry is None
    assert len(entries_for(session, opportunity.id)) == before


def test_setting_a_field_to_none_is_recorded(session, clock):
    opportunity = make_opportunity(session, clock, lost_reason="预算不足")
    entry = update_fields(session, clock, opportunity, lost_reason=None)
    assert entry is not None
    assert entry.after == {"lost_reason": None}
    assert entry.before == {"lost_reason": "预算不足"}


def test_multiple_fields_are_written_in_one_entry(session, clock):
    opportunity = make_opportunity(session, clock)
    entry = update_fields(
        session,
        clock,
        opportunity,
        seats_needed=20,
        membership_tier="platinum",
    )
    assert entry is not None
    assert set(entry.after) == {"seats_needed", "membership_tier"}
    assert entry.after["membership_tier"] == "platinum"


def test_owner_is_normalized_to_a_string_in_history(session, clock):
    opportunity = make_opportunity(session, clock)
    owner = uuid.uuid4()
    entry = update_fields(session, clock, opportunity, owner_user_id=str(owner))
    assert entry is not None
    assert entry.after["owner_user_id"] == str(owner)


def test_snapshot_always_contains_all_tracked_fields(session, clock):
    opportunity = make_opportunity(session, clock)
    snap = snapshot(opportunity)
    assert list(snap) == EXPECTED_FIELDS
    assert snap["name"] == opportunity.name
    assert snap["lost_reason"] is None


def test_create_entry_only_contains_values_that_are_set(session, clock):
    opportunity = make_opportunity(session, clock)
    entries = entries_for(session, opportunity.id)
    assert len(entries) == 1
    create = entries[0]
    assert create.action == "create"
    assert create.after["stage"] == "discovery"
    assert create.after[AMOUNT_FIELD] == 100_000
    assert "lost_reason" not in create.after


def test_amount_significance_uses_integer_arithmetic():
    assert amount_significance(100_000, 120_000)["significant"] is True
    assert amount_significance(100_000, 119_999)["significant"] is False
    assert amount_significance(100_000, 80_000)["significant"] is True
    assert amount_significance(100_000, 80_001)["significant"] is False


def test_field_are_typed_for_the_database():
    payload = validate_payload(
        {
            "win_probability": "35.5",
            "area_sqm": 200,
            "expected_move_in_date": "2026-07-01",
            "closed_at": "2026-08-01T10:00:00+08:00",
        }
    )
    assert str(payload["win_probability"]) == "35.50"
    assert str(payload["area_sqm"]) == "200.00"
    assert payload["expected_move_in_date"].isoformat() == "2026-07-01"
    assert payload["closed_at"].isoformat() == "2026-08-01T02:00:00+00:00"


def test_each_field_has_exactly_one_spec():
    assert set(FIELD_BY_NAME) == set(EXPECTED_FIELDS)


def test_unregistered_field_does_not_produce_history(session, clock):
    """注册表之外的字段连校验都过不去，更不会留痕。"""

    opportunity = make_opportunity(session, clock)
    count = session.query(CrmChangeLog).count()
    with pytest.raises(UnknownField):
        update_fields(session, clock, opportunity, derived_score=1)
    assert session.query(CrmChangeLog).count() == count
