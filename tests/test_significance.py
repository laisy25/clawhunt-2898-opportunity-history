"""金额变化 ≥20% → significant=true（整数运算：|新值 − 旧值| × 5 ≥ 旧值）。"""

from __future__ import annotations

from app.history_view import list_history
from app.tracked_fields import AMOUNT_FIELD, amount_significance
from tests.helpers import TENANT_ORG, entries_for, make_opportunity, update_fields


def _amount_entry(session, clock, old_fen, new_fen):
    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=old_fen)
    entry = update_fields(
        session, clock, opportunity, expected_first_year_amount_fen=new_fen, reason="客户加预算"
    )
    assert entry is not None
    return opportunity, entry


def test_amount_from_100000_to_120000_is_significant(session, clock):
    """验收 2 前半：100000 → 120000 分标记 significant=true。"""

    opportunity, entry = _amount_entry(session, clock, 100_000, 120_000)
    meta = entry.field_meta[AMOUNT_FIELD]
    assert meta["significant"] is True
    assert meta["delta_fen"] == 20_000
    assert meta["old_fen"] == 100_000
    assert meta["new_fen"] == 120_000

    page = list_history(session, org_id=TENANT_ORG, object_id=opportunity.id, limit=20)
    latest = page["items"][0]
    assert latest["changes"][AMOUNT_FIELD]["significant"] is True
    assert latest["changes"][AMOUNT_FIELD]["delta_fen"] == 20_000


def test_amount_from_100000_to_119999_is_not_significant(session, clock):
    """验收 2 后半：119999 分差 19999×5=99995 < 100000，不标记。"""

    opportunity, entry = _amount_entry(session, clock, 100_000, 119_999)
    meta = entry.field_meta[AMOUNT_FIELD]
    assert meta["significant"] is False
    assert meta["delta_fen"] == 19_999

    page = list_history(session, org_id=TENANT_ORG, object_id=opportunity.id, limit=20)
    assert page["items"][0]["changes"][AMOUNT_FIELD]["significant"] is False


def test_exact_twenty_percent_boundary_is_significant(session, clock):
    """|Δ|×5 == 旧值 也算 ≥20%（整数比较，不四舍五入）。"""

    _, entry = _amount_entry(session, clock, 100_000, 120_000)
    assert entry.field_meta[AMOUNT_FIELD]["significant"] is True

    _, entry2 = _amount_entry(session, clock, 5, 6)
    assert entry2.field_meta[AMOUNT_FIELD]["significant"] is True  # 1*5 >= 5

    _, entry3 = _amount_entry(session, clock, 5, 6)  # 同一基准重复验证幂等口径
    assert entry3.field_meta[AMOUNT_FIELD]["significant"] is True


def test_decrease_of_twenty_percent_is_significant(session, clock):
    _, entry = _amount_entry(session, clock, 100_000, 80_000)
    assert entry.field_meta[AMOUNT_FIELD]["significant"] is True
    assert entry.field_meta[AMOUNT_FIELD]["delta_fen"] == -20_000


def test_decrease_just_under_twenty_percent_is_not_significant(session, clock):
    _, entry = _amount_entry(session, clock, 100_000, 80_001)
    assert entry.field_meta[AMOUNT_FIELD]["significant"] is False
    assert entry.field_meta[AMOUNT_FIELD]["delta_fen"] == -19_999


def test_amount_from_zero_is_significant(session, clock):
    _, entry = _amount_entry(session, clock, 0, 1)
    assert entry.field_meta[AMOUNT_FIELD]["significant"] is True
    assert entry.field_meta[AMOUNT_FIELD]["delta_fen"] == 1


def test_amount_from_null_has_no_baseline(session, clock):
    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=None)
    entry = update_fields(session, clock, opportunity, expected_first_year_amount_fen=500_000)
    assert entry is not None
    meta = entry.field_meta[AMOUNT_FIELD]
    assert meta["significant"] is False
    assert meta["delta_fen"] is None


def test_amount_to_null_has_no_baseline(session, clock):
    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=300_000)
    entry = update_fields(session, clock, opportunity, expected_first_year_amount_fen=None)
    assert entry is not None
    meta = entry.field_meta[AMOUNT_FIELD]
    assert meta["significant"] is False
    assert meta["delta_fen"] is None


def test_non_amount_change_has_no_significance_meta(session, clock):
    opportunity = make_opportunity(session, clock)
    entry = update_fields(session, clock, opportunity, seats_needed=30)
    assert entry is not None
    assert entry.field_meta == {}
    page = list_history(session, org_id=TENANT_ORG, object_id=opportunity.id, limit=20)
    assert "significant" not in page["items"][0]["changes"]["seats_needed"]


def test_significance_is_persisted_at_write_time(session, clock):
    """写入时判定并落库：读侧只解释，不重算（老数据才有现算兜底）。"""

    opportunity, entry = _amount_entry(session, clock, 100_000, 120_000)
    raw = session.get(type(entry), entry.id)
    assert raw is not None
    assert raw.field_meta[AMOUNT_FIELD]["significant"] is True


def test_reader_recomputes_when_meta_is_missing(session, clock):
    """上游工单未写 field_meta 的历史，读侧按同一整数规则兜底，口径一致。"""

    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=100_000)
    entry = update_fields(session, clock, opportunity, expected_first_year_amount_fen=120_000)
    entry.field_meta = {}
    session.flush()

    page = list_history(session, org_id=TENANT_ORG, object_id=opportunity.id, limit=20)
    assert page["items"][0]["changes"][AMOUNT_FIELD]["significant"] is True


def test_significance_helper_matches_persisted_meta(session, clock):
    for old, new in [(100_000, 120_000), (100_000, 119_999), (100_000, 80_000), (0, 1)]:
        _, entry = _amount_entry(session, clock, old, new)
        assert entry.field_meta[AMOUNT_FIELD]["significant"] == amount_significance(old, new)[
            "significant"
        ]


def test_amount_entries_keep_every_change(session, clock):
    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=100_000)
    update_fields(session, clock, opportunity, expected_first_year_amount_fen=120_000)
    update_fields(session, clock, opportunity, expected_first_year_amount_fen=119_999)
    entries = [e for e in entries_for(session, opportunity.id) if AMOUNT_FIELD in (e.after or {})]
    assert [e.after[AMOUNT_FIELD] for e in entries] == [100_000, 120_000, 119_999]
    assert entries[1].field_meta[AMOUNT_FIELD]["significant"] is True
    assert entries[2].field_meta[AMOUNT_FIELD]["significant"] is False  # 120000→119999 差 1 分
