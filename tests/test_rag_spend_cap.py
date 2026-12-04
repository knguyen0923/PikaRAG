from datetime import datetime, timezone

import pytest

from rag.spend_cap import SpendCapExceeded, estimate_cost_usd, month_spend, release, reserve, settle

JAN = datetime(2027, 1, 15, tzinfo=timezone.utc)
FEB = datetime(2027, 2, 1, tzinfo=timezone.utc)


def _db(tmp_path):
    return str(tmp_path / "spend.db")


def test_estimate_cost_uses_per_million_token_prices():
    assert estimate_cost_usd(1_000_000, 500_000, 1.0, 5.0) == pytest.approx(3.5)


def test_a_reservation_counts_toward_the_months_spend(tmp_path):
    db = _db(tmp_path)
    reserve(0.40, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)
    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.40)


def test_a_reservation_that_would_exceed_the_cap_is_refused_and_records_nothing(tmp_path):
    db = _db(tmp_path)
    reserve(0.60, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    with pytest.raises(SpendCapExceeded):
        reserve(0.60, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.60)


def test_a_reservation_exactly_at_the_cap_is_allowed(tmp_path):
    db = _db(tmp_path)
    reserve(1.0, cap_usd=1.0, purpose="eval", model="m", db_path=db, now=JAN)
    assert month_spend(db_path=db, now=JAN) == pytest.approx(1.0)


def test_settle_replaces_the_reserved_worst_case_with_the_actual_cost(tmp_path):
    db = _db(tmp_path)
    rid = reserve(0.50, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    settle(rid, input_tokens=100, output_tokens=20, cost_usd=0.01, db_path=db)

    assert month_spend(db_path=db, now=JAN) == pytest.approx(0.01)


def test_release_frees_the_reservation(tmp_path):
    db = _db(tmp_path)
    rid = reserve(0.50, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    release(rid, db_path=db)

    assert month_spend(db_path=db, now=JAN) == 0.0


def test_spend_is_tracked_per_calendar_month(tmp_path):
    db = _db(tmp_path)
    reserve(0.90, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=JAN)

    assert month_spend(db_path=db, now=FEB) == 0.0
    reserve(0.90, cap_usd=1.0, purpose="fallback", model="m", db_path=db, now=FEB)  # new month, new budget


def test_reserve_rejects_non_finite_cap_or_cost(tmp_path):
    import pytest

    db = str(tmp_path / "s.db")
    for cap, cost in [(float("nan"), 1.0), (float("inf"), 1.0), (5.0, float("nan")), (5.0, float("inf")), (5.0, -1.0)]:
        with pytest.raises(SpendCapExceeded):
            reserve(cost, cap, "t", "m", db_path=db)


def test_concurrent_reserves_only_admit_what_fits_under_the_cap(tmp_path):
    import threading

    db = str(tmp_path / "s.db")
    results = []

    def attempt():
        try:
            reserve(1.0, 3.5, "t", "m", db_path=db)
            results.append("ok")
        except SpendCapExceeded:
            results.append("capped")

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("ok") == 3
    assert results.count("capped") == 7
