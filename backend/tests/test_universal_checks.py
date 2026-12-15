"""Universal data checks: wrong on any dataset, no history needed.

Run from backend/:  pytest tests/test_universal_checks.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
import pandas as pd

from app.services.cleaning import apply_fixes, suggest_fixes
from app.services.parser import build_column_schema


def _suggest(df):
    schema = build_column_schema(df)
    return {f["action"]: f for f in suggest_fixes(df, schema)}, schema


# --- numbers stored as text -------------------------------------------------

def test_numbers_stored_as_text_found_and_converted():
    df = pd.DataFrame({"revenue": ["$1,200", "950", "$3,400.50", "(300)", "12%", "800", "1,050"] * 3})
    fixes, schema = _suggest(df)
    fix = fixes["convert_numeric"]
    assert fix["column"] == "revenue"
    assert fix["preselected"] is True

    cleaned, log, applied = apply_fixes(df, [fix["id"]], schema)
    assert applied == [fix["id"]]
    assert cleaned["revenue"].tolist()[:7] == [1200, 950, 3400.5, -300, 12, 800, 1050]
    assert pd.api.types.is_float_dtype(cleaned["revenue"])


def test_numbers_as_text_with_a_few_words_is_not_preselected():
    values = [str(v) for v in range(1, 20)] + ["pending"]
    df = pd.DataFrame({"qty": values})
    fixes, schema = _suggest(df)
    fix = fixes["convert_numeric"]
    assert fix["preselected"] is False
    assert "1 value" in fix["detail"]

    cleaned, _, _ = apply_fixes(df, [fix["id"]], schema)
    assert cleaned["qty"].isna().sum() == 1
    assert cleaned["qty"].iloc[0] == 1


def test_codes_with_leading_zeros_are_not_numbers():
    df = pd.DataFrame({"store": ["00501", "02134", "10001", "60601", "94105"] * 4})
    fixes, _ = _suggest(df)
    assert "convert_numeric" not in fixes


def test_real_text_is_not_flagged_as_numbers():
    df = pd.DataFrame({"city": ["Paris", "Lyon", "Nice", "Lille", "Metz", "Brest"] * 5})
    fixes, _ = _suggest(df)
    assert "convert_numeric" not in fixes


# --- mixed date formats -----------------------------------------------------

def test_mixed_date_formats_found_and_standardized():
    df = pd.DataFrame({"signed_up": ["2024-01-05", "2024-02-11", "2024-03-09",
                                     "15/04/2024", "22/05/2024", "30/06/2024",
                                     "2024-07-01", "2024-08-19"]})
    fixes, schema = _suggest(df)
    fix = fixes["standardize_dates"]
    assert fix["issue"] == "2 date formats in one column"
    assert fix["preselected"] is False
    assert "day-first" in fix["detail"]

    cleaned, _, applied = apply_fixes(df, [fix["id"]], schema)
    assert applied == [fix["id"]]
    assert cleaned["signed_up"].tolist()[3:6] == ["2024-04-15", "2024-05-22", "2024-06-30"]
    assert cleaned["signed_up"].iloc[0] == "2024-01-05"


def test_ambiguous_slash_dates_warn_about_month_first():
    df = pd.DataFrame({"d": ["2024-01-05", "2024-01-06", "2024-01-07", "03/04/2024", "05/06/2024", "07/08/2024"]})
    fixes, _ = _suggest(df)
    assert "month-first" in fixes["standardize_dates"]["detail"]


def test_one_date_format_with_and_without_time_is_fine():
    df = pd.DataFrame({"at": ["2024-01-05", "2024-01-06 10:30", "2024-01-07", "2024-01-08 09:00:15", "2024-01-09", "2024-01-10"]})
    fixes, _ = _suggest(df)
    assert "standardize_dates" not in fixes


def test_a_single_odd_date_is_not_a_second_format():
    df = pd.DataFrame({"d": ["2024-01-%02d" % d for d in range(1, 21)] + ["5 Jan 2024"]})
    fixes, _ = _suggest(df)
    assert "standardize_dates" not in fixes


# --- category spelling variants ---------------------------------------------

def test_category_spelling_variants_found_and_merged():
    plan = ["Monthly"] * 10 + ["monthly"] * 3 + ["MONTHLY"] + ["Annual"] * 8 + ["annual."] * 2 + ["Two year"] * 5 + ["two  year"]
    df = pd.DataFrame({"plan": plan})
    fixes, schema = _suggest(df)
    fix = fixes["merge_variants"]
    assert fix["issue"] == "3 values spelled several ways"
    assert fix["preselected"] is True

    cleaned, _, applied = apply_fixes(df, [fix["id"]], schema)
    assert applied == [fix["id"]]
    assert sorted(cleaned["plan"].unique()) == ["Annual", "Monthly", "Two year"]
    assert len(cleaned) == len(df)


def test_whitespace_only_differences_are_left_to_the_trim_check():
    df = pd.DataFrame({"tier": ["Gold", "Gold ", "Silver", " Silver", "Bronze"] * 4})
    fixes, _ = _suggest(df)
    assert "merge_variants" not in fixes
    assert "trim_whitespace" in fixes


def test_merge_keeps_missing_values_missing():
    df = pd.DataFrame({"tier": ["Gold", "gold", None, "Silver", "Silver", "Gold"]})
    fixes, schema = _suggest(df)
    cleaned, _, _ = apply_fixes(df, [fixes["merge_variants"]["id"]], schema)
    assert cleaned["tier"].isna().sum() == 1
    assert (cleaned["tier"] == "Gold").sum() == 3


# --- repeated identifiers ---------------------------------------------------

def test_repeated_ids_found_but_not_preselected():
    df = pd.DataFrame({"customer_id": list(range(1, 21)) + [7, 12], "spend": list(range(22))})
    fixes, schema = _suggest(df)
    fix = fixes["drop_duplicate_ids"]
    assert fix["issue"] == "2 repeated IDs"
    assert fix["preselected"] is False

    cleaned, _, applied = apply_fixes(df, [fix["id"]], schema)
    assert len(cleaned) == 20
    assert cleaned["customer_id"].is_unique
    assert cleaned.loc[cleaned["customer_id"] == 7, "spend"].item() == 6


def test_whole_duplicate_rows_are_not_double_reported_as_repeated_ids():
    df = pd.DataFrame({"order_id": [1, 2, 3, 4, 5, 6, 6], "total": [9, 8, 7, 6, 5, 4, 4]})
    fixes, _ = _suggest(df)
    assert "drop_duplicate_ids" not in fixes
    assert "drop_duplicates" in fixes


def test_columns_that_merely_contain_id_are_not_treated_as_ids():
    df = pd.DataFrame({"paid": [1, 1, 2, 3, 4, 5, 6, 7, 8, 9], "valid": [True] * 10})
    fixes, _ = _suggest(df)
    assert "drop_duplicate_ids" not in fixes


def test_low_uniqueness_id_column_is_a_foreign_key_not_a_bug():
    df = pd.DataFrame({"store_id": [1, 2, 3] * 10, "sales": range(30)})
    fixes, _ = _suggest(df)
    assert "drop_duplicate_ids" not in fixes


# --- the demo dataset stays quiet -------------------------------------------

def test_clean_columns_raise_no_universal_findings():
    rng = np.random.default_rng(0)
    df = pd.DataFrame({
        "customer_id": [f"C{i:05d}" for i in range(200)],
        "contract": rng.choice(["Month-to-month", "One year", "Two year"], 200),
        "charges": rng.normal(70, 20, 200).round(2),
        "signup": pd.date_range("2023-01-01", periods=200).strftime("%Y-%m-%d"),
    })
    fixes, _ = _suggest(df)
    for action in ("convert_numeric", "standardize_dates", "merge_variants", "drop_duplicate_ids"):
        assert action not in fixes
