import hashlib

import pytest

from app.operations.sales_case import SOURCE, reproduce_case


def test_sales_case_proves_before_after_without_changing_its_source():
    original = SOURCE.read_bytes()
    result = reproduce_case()
    assert result["status"] == "passed"
    assert result["synthetic_data"] is True
    assert result["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert SOURCE.read_bytes() == original
    assert result["before"]["channel_totals_brl"] == {"Online": 1398, "Retail": 1799.8}
    assert result["after"]["channel_totals_brl"] == {"Online": 1398, "Retail": 899.9}
    assert result["decision"] == {
        "leading_channel_after": "Online",
        "lead_on_recorded_amounts_brl": 498.10,
        "missing_amounts_need_follow_up": 1,
    }
    assert result["before"]["duplicate_rows"] == 1
    assert result["after"]["duplicate_rows"] == 0
    assert result["after"]["recorded_amounts"] == 3
    assert result["after"]["mean_recorded_order_brl"] == pytest.approx(2297.9 / 3)
    assert result["after"]["mean_recorded_order_brl"] != pytest.approx((899.9 + 699) / 2)


def test_sales_case_fails_if_its_documented_evidence_changes(tmp_path):
    changed = tmp_path / "changed.csv"
    changed.write_text(SOURCE.read_text().replace("899.90", "999.90"))
    with pytest.raises(ValueError, match="documented before/after"):
        reproduce_case(changed)


@pytest.mark.parametrize("change", ["amounts", "customer", "missing", "duplicate"])
def test_sales_case_rejects_changed_orders_even_when_channel_totals_still_match(tmp_path, change):
    csv = SOURCE.read_text()
    if change == "amounts":
        csv = csv.replace("699,Online", "698,Online", 1).replace("699,Online", "700,Online", 1)
    elif change == "customer":
        csv = csv.replace("Carla Lima", "Other buyer", 1)
    elif change == "missing":
        csv = csv.replace("100004,", "100008,")
    else:
        csv = csv.replace("100002,", "100009,")
    changed = tmp_path / "orders.csv"
    changed.write_text(csv)
    with pytest.raises(ValueError, match="documented orders"):
        reproduce_case(changed)


@pytest.mark.parametrize(("token", "replacement"), [
    ("2024-01-02,Carla Lima", "2024-02-30,Carla Lima"),
    ("Carla Lima", " "),
    ("Carla Lima", "A different customer"),
    ("Online,MG", "Online,SP"),
    ("Computers,699", "Furniture,699"),
    ("899.90", "899.90000001"),
    ("state\n", "other_column\n"),
])
def test_sales_replay_rejects_changed_source_fields(tmp_path, token, replacement):
    source = tmp_path / "changed.csv"
    source.write_text(SOURCE.read_text().replace(token, replacement), encoding="utf-8")
    with pytest.raises(ValueError, match="documented"):
        reproduce_case(source)


def test_sales_replay_does_not_discard_an_extra_field_as_an_index(tmp_path):
    source = tmp_path / "extra.csv"
    header, *rows = SOURCE.read_text().splitlines()
    source.write_text("\n".join([header, *(f"{i},{row}" for i, row in enumerate(rows))]), encoding="utf-8")
    with pytest.raises(ValueError, match="more fields"):
        reproduce_case(source)
