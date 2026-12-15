import math
import logging
import re
from pathlib import Path
import pandas as pd
import numpy as np
from app.services.store import ensure_dataset_file
from app.services.object_storage import upload_dataset_artifact, delete_dataset_artifact

DATA_DIR = Path(__file__).parent.parent.parent / "data" / "datasets"
logger = logging.getLogger(__name__)

STRING_NULLS = {"null", "none", "na", "n/a", "nan", "nil", "missing", "-", "--", "?", "unknown", ""}


def _finite_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()


def _iqr_fences(series: pd.Series) -> tuple[float, float] | None:
    """Return Tukey IQR fences (Q1 - 1.5*IQR, Q3 + 1.5*IQR).

    Same definition as the EDA Overview/Distributions tabs, so the outlier
    range shown there matches the range the cleaning fix clips to.
    """
    numeric = _finite_numeric(series)
    if len(numeric) < 4:
        return None
    q1, q3 = numeric.quantile(0.25), numeric.quantile(0.75)
    iqr = q3 - q1
    if iqr <= 0:
        return None
    return float(q1 - 1.5 * iqr), float(q3 + 1.5 * iqr)


def _knn_fill_numeric(df: pd.DataFrame, target_col: str, k: int = 5) -> tuple[pd.Series, int]:
    """Small local KNN imputer for one numeric column, using other numeric columns."""
    numeric_df = df.apply(lambda s: pd.to_numeric(s, errors="coerce")).replace([np.inf, -np.inf], np.nan)
    if target_col not in numeric_df.columns:
        return numeric_df[target_col], 0
    predictors = [
        c for c in numeric_df.columns
        if c != target_col and numeric_df[c].notna().sum() >= max(5, len(numeric_df) * 0.5)
    ][:12]
    target = numeric_df[target_col].copy()
    missing_idx = target[target.isna()].index
    if len(missing_idx) == 0:
        return target, 0
    if len(predictors) < 2:
        # Not enough dense predictor columns for neighbours; the fix promises a
        # median fallback rather than silently leaving the nulls in place.
        return target.fillna(target.median()), int(len(missing_idx))

    donor_mask = target.notna() & numeric_df[predictors].notna().any(axis=1)
    donors = numeric_df.loc[donor_mask, predictors]
    donor_y = target.loc[donor_mask]
    if len(donors) < k:
        return target.fillna(target.median()), int(target.isna().sum())

    med = donors.median()
    spread = donors.std().replace(0, np.nan).fillna(1)
    donors_scaled = ((donors.fillna(med) - med) / spread).to_numpy(dtype=float)
    filled = 0
    for idx in missing_idx:
        row = numeric_df.loc[idx, predictors]
        if row.notna().sum() == 0:
            continue
        row_scaled = ((row.fillna(med) - med) / spread).to_numpy(dtype=float)
        distances = np.sqrt(((donors_scaled - row_scaled) ** 2).sum(axis=1))
        nearest = np.argsort(distances)[:min(k, len(donor_y))]
        target.loc[idx] = float(donor_y.iloc[nearest].median())
        filled += 1
    return target.fillna(target.median()), filled


def _load_df(dataset_id: str) -> pd.DataFrame | None:
    p = DATA_DIR / f"{dataset_id}.parquet"
    if not p.exists():
        ensure_dataset_file(dataset_id, p.name)
    if p.exists():
        return pd.read_parquet(p)
    c = DATA_DIR / f"{dataset_id}.csv"
    if not c.exists():
        ensure_dataset_file(dataset_id, c.name)
    if c.exists():
        return pd.read_csv(c)
    return None


def _save_df(dataset_id: str, df: pd.DataFrame) -> None:
    try:
        path = DATA_DIR / f"{dataset_id}.parquet"
        df.to_parquet(path, index=False)
        upload_dataset_artifact(dataset_id, path)
    except (ImportError, OSError, ValueError, TypeError, RuntimeError) as exc:
        logger.warning("Parquet clean save failed, trying CSV: %s: %s", type(exc).__name__, exc)
        path = DATA_DIR / f"{dataset_id}.csv"
        df.to_csv(path, index=False)
        upload_dataset_artifact(dataset_id, path)



# ---------------------------------------------------------------------------
# Universal checks: problems that are wrong on any dataset, no history needed.
# Each returns a suggestion dict or None. Fixes that need the user's judgment
# carry "preselected": False so the report suggests them without ticking them.
# ---------------------------------------------------------------------------

_NUMBER_JUNK = re.compile(r"[\s,$€£₹¥]")
_ID_NAME = re.compile(r"(^|[_\s-])(id|uuid|guid)$|^(id|uuid|guid)([_\s-]|$)", re.IGNORECASE)
_CODE_NAME = re.compile(r"(zip|postal|postcode|phone|mobile|pin|code|sku|account|iban)", re.IGNORECASE)
_TIME_TAIL = re.compile(r"([ T]n:n(:n)?([.,]n)?\s*(a)?\s*(Z|[+-]n(:?n)?)?)$")


def _text_values(series: pd.Series) -> pd.Series:
    """Non-null string values, without string-encoded nulls."""
    values = series.dropna()
    values = values[values.map(lambda v: isinstance(v, str))]
    return values[~values.str.strip().str.lower().isin(STRING_NULLS)]


def _to_number(values: pd.Series) -> pd.Series:
    """'$1,200' -> 1200, '12%' -> 12, '(300)' -> -300; anything else -> NaN."""
    cleaned = values.str.replace(_NUMBER_JUNK, "", regex=True).str.rstrip("%")
    negative = cleaned.str.match(r"^\(.*\)$")          # accounting style (1,200)
    numbers = pd.to_numeric(cleaned.str.strip("()"), errors="coerce")
    return numbers.where(~negative, -numbers)


def check_numbers_as_text(df: pd.DataFrame, col: str, ctype: str) -> dict | None:
    if ctype not in ("text", "categorical") or df[col].dtype != object or _CODE_NAME.search(col):
        return None
    values = _text_values(df[col])
    if len(values) < 5:
        return None
    stripped = values.str.strip()
    # Leading zeros ("00501") mean a code, not a quantity: converting would lose them.
    if stripped.str.match(r"^0\d").any():
        return None
    numbers = _to_number(values)
    parsed = int(numbers.notna().sum())
    if parsed / len(values) < 0.9:
        return None
    bad = len(values) - parsed
    formatted = stripped[numbers.notna() & stripped.str.contains(r"[^\d.\-]")]
    examples = ", ".join(repr(v) for v in (formatted if len(formatted) else stripped).drop_duplicates().head(3))
    detail = f"Values like {examples} are numbers stored as text, so they can't be summed or charted."
    if bad:
        detail += f" {bad} value{'s' if bad != 1 else ''} that aren't numbers will become empty."
    return {
        "id": f"convert_numeric::{col}",
        "column": col,
        "issue": "Numbers stored as text",
        "action": "convert_numeric",
        "label": f'Convert "{col}" to numbers',
        "detail": detail,
        "severity": "medium",
        "preselected": bad == 0,
    }


def _date_shape(value: str) -> str:
    """'2024-01-05' -> 'Y-n-n', '5 Jan 2024 10:30' -> 'n a Y'."""
    shape = re.sub(r"\d+", lambda m: "Y" if len(m.group()) == 4 else "n", value.strip())
    shape = re.sub(r"[A-Za-z]+", lambda m: m.group() if m.group() in ("Y", "T", "Z") else "a", shape)
    shape = re.sub(r"\s+", " ", shape)
    return _TIME_TAIL.sub("", shape).strip() or shape


def _day_first(values: pd.Series) -> bool | None:
    """For n/n/Y dates: True if only day-first reading works, False if only month-first, None if unknown."""
    parts = values.str.extract(r"^\s*(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}")
    parts = parts.dropna().astype(int)
    if parts.empty:
        return None
    first_over, second_over = (parts[0] > 12).any(), (parts[1] > 12).any()
    if first_over and not second_over:
        return True
    if second_over and not first_over:
        return False
    return None


def check_mixed_dates(df: pd.DataFrame, col: str, ctype: str) -> dict | None:
    if ctype != "datetime" or df[col].dtype != object:
        return None
    values = _text_values(df[col])
    if len(values) < 5:
        return None
    shapes = values.map(_date_shape)
    counts = shapes.value_counts()
    # A shape must cover at least 2 values (or 1%) to count; one-off typos are noise.
    real = counts[counts >= max(2, math.ceil(len(values) * 0.01))]
    if len(real) < 2:
        return None
    examples = ", ".join(repr(values[shapes == shape].iloc[0].strip()) for shape in real.index[:3])
    day_first = _day_first(values)
    if day_first is None and values.str.match(r"^\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{4}").any():
        reading = " Dates like 03/04/2024 are read month-first; untick this if your file is day-first."
    elif day_first:
        reading = " Slash dates are read day-first, since some have a day above 12."
    else:
        reading = ""
    return {
        "id": f"standardize_dates::{col}",
        "column": col,
        "issue": f"{len(real)} date formats in one column",
        "action": "standardize_dates",
        "label": f'Standardize "{col}" to YYYY-MM-DD',
        "detail": f"Mixes formats such as {examples}, which sorts and groups wrongly.{reading}",
        "severity": "medium",
        "preselected": False,
    }


def _category_key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower()).rstrip(".")


def _variant_groups(values: pd.Series) -> dict[str, str]:
    """Map each spelling to the group's most common spelling, for groups with more than one."""
    stripped = values.str.strip()
    counts = stripped.value_counts()
    keys = pd.Series(counts.index, index=counts.index).map(_category_key)
    mapping: dict[str, str] = {}
    for _, group in keys.groupby(keys):
        if len(group) < 2:
            continue
        canonical = max(group.index, key=lambda v: (counts[v], v))
        for spelling in group.index:
            if spelling != canonical:
                mapping[spelling] = canonical
    return mapping


def check_category_variants(df: pd.DataFrame, col: str, ctype: str) -> dict | None:
    if ctype not in ("categorical", "text") or df[col].dtype != object:
        return None
    values = _text_values(df[col])
    if len(values) < 5 or values.str.strip().nunique() > 200:
        return None
    mapping = _variant_groups(values)
    if not mapping:
        return None
    groups: dict[str, list[str]] = {}
    for spelling, canonical in mapping.items():
        groups.setdefault(canonical, []).append(spelling)
    canonical, spellings = next(iter(sorted(groups.items(), key=lambda kv: -len(kv[1]))))
    example = ", ".join(repr(v) for v in spellings[:3]) + f" → {canonical!r}"
    more = len(groups) - 1
    rows = int(values.str.strip().isin(list(mapping)).sum())
    return {
        "id": f"merge_variants::{col}",
        "column": col,
        "issue": f"Same value spelled {len(mapping) + len(groups)} ways" if len(groups) == 1
                 else f"{len(groups)} values spelled several ways",
        "action": "merge_variants",
        "label": f'Merge spelling variants in "{col}"',
        "detail": f"{example}{f' and {more} more' if more else ''}. Affects {rows} row{'s' if rows != 1 else ''}; each group takes its most common spelling.",
        "severity": "medium",
        "preselected": True,
    }


def check_duplicate_ids(df: pd.DataFrame, col: str) -> dict | None:
    if not _ID_NAME.search(str(col).strip()):
        return None
    # Rows that are entire duplicates are reported by the duplicate-rows check.
    unique_rows = df.drop_duplicates()
    values = unique_rows[col].dropna()
    if len(values) < 5:
        return None
    repeated = values[values.duplicated(keep=False)]
    if repeated.empty or values.nunique() / len(values) < 0.9:
        return None
    extra = int(values.duplicated().sum())
    examples = ", ".join(repr(v) for v in repeated.drop_duplicates().head(3).tolist())
    return {
        "id": f"drop_duplicate_ids::{col}",
        "column": col,
        "issue": f"{extra} repeated ID{'s' if extra != 1 else ''}",
        "action": "drop_duplicate_ids",
        "label": f'Keep the first row for each "{col}"',
        "detail": f"IDs like {examples} appear on rows that differ, so one record may have been entered twice. Check before removing.",
        "severity": "medium",
        "preselected": False,
    }


def suggest_fixes(df: pd.DataFrame, schema: list, ignored_fix_ids: list | None = None) -> list:
    """Analyze each column and propose concrete cleaning actions."""
    suggestions = []
    ignored = set(ignored_fix_ids or [])

    def add_suggestion(item: dict) -> None:
        if item["id"] not in ignored:
            suggestions.append(item)

    # 0. String-encoded null detection
    for col_info in schema:
        col = col_info["name"]
        if col not in df.columns:
            continue
        if df[col].dtype == object:
            non_null = df[col].dropna().astype(str)
            mask = non_null.str.strip().str.lower().isin(STRING_NULLS)
            count = int(mask.sum())
            if count > 0:
                pct = round(count / len(df[col]) * 100, 1)
                examples = list(non_null[mask].value_counts().head(3).index)
                add_suggestion({
                    "id": f"fix_string_nulls::{col}",
                    "column": col,
                    "issue": f"{count} string-encoded nulls ({pct}%)",
                    "action": "fix_string_nulls",
                    "label": f'Clean string nulls in "{col}"',
                    "detail": f"Values like {', '.join(repr(e) for e in examples)} will be treated as missing and filled.",
                    "severity": "medium",
                })

    for col_info in schema:
        col = col_info["name"]
        if col not in df.columns:
            continue
        ctype = col_info["type"]
        series = df[col]
        # Always compute null_pct live from the actual df — never trust the
        # cached schema value, which goes stale after promote/restore.
        total = len(series)
        null_pct = round(series.isna().sum() / total * 100, 1) if total > 0 else 0

        # 1. High null columns → suggest drop
        if null_pct >= 60:
            add_suggestion({
                "id": f"drop_column::{col}",
                "column": col,
                "issue": f"{null_pct}% missing values",
                "action": "drop_column",
                "label": f'Drop column "{col}"',
                "detail": "Too sparse to be useful in most analyses.",
                "severity": "high",
            })

        # 2. Moderate nulls in numeric → suggest fill with median
        elif 0 < null_pct < 60 and ctype in ("integer", "float"):
            numeric_cols = [
                c["name"] for c in schema
                if c["name"] != col and c["name"] in df.columns and c.get("type") in ("integer", "float")
            ]
            enough_knn_context = len(numeric_cols) >= 2 and df[numeric_cols].notna().any(axis=1).sum() >= 10
            if enough_knn_context:
                add_suggestion({
                    "id": f"knn_impute::{col}",
                    "column": col,
                    "issue": f"{null_pct}% missing values",
                    "action": "knn_impute",
                    "label": f'KNN-impute nulls in "{col}"',
                    "detail": "Uses nearby rows from other numeric columns; falls back to median if needed.",
                    "severity": "medium",
                })
            else:
                med = _finite_numeric(series).median()
                add_suggestion({
                    "id": f"fill_median::{col}",
                    "column": col,
                    "issue": f"{null_pct}% missing values",
                    "action": "fill_median",
                    "label": f'Fill nulls in "{col}" with median',
                    "detail": f"Median = {round(med, 2) if not pd.isna(med) else 'n/a'}",
                    "severity": "medium",
                })

        # 3. Moderate nulls in categorical → fill with 'Unknown'
        elif 0 < null_pct < 60 and ctype in ("categorical", "text", "boolean"):
            add_suggestion({
                "id": f"fill_unknown::{col}",
                "column": col,
                "issue": f"{null_pct}% missing values",
                "action": "fill_unknown",
                "label": f'Fill nulls in "{col}" with "Unknown"',
                "detail": "Keeps rows usable for categorical analysis.",
                "severity": "medium",
            })

        # 4. Whitespace in text columns
        if ctype in ("text", "categorical") and series.dtype == object:
            non_null = series.dropna().astype(str)
            if len(non_null) > 0 and (non_null != non_null.str.strip()).any():
                add_suggestion({
                    "id": f"trim::{col}",
                    "column": col,
                    "issue": "Leading/trailing whitespace",
                    "action": "trim_whitespace",
                    "label": f'Trim whitespace in "{col}"',
                    "detail": "Prevents duplicate categories like 'A' vs 'A '.",
                    "severity": "low",
                })

        # 5. Outlier capping for numeric columns (IQR method)
        if ctype in ("integer", "float"):
            numeric = _finite_numeric(series)
            if len(numeric) >= 10:
                fences = _iqr_fences(series)
                if fences:
                    lower, upper = fences
                    n_out = int(((numeric < lower) | (numeric > upper)).sum())
                    if n_out > 0:
                        pct_out = round(n_out / len(numeric) * 100, 1)
                        add_suggestion({
                            "id": f"cap_outliers::{col}",
                            "column": col,
                            "issue": f"{n_out} outliers ({pct_out}%) outside IQR fence",
                            "action": "cap_outliers",
                            "label": f'Cap outliers in "{col}" to IQR fences',
                            "detail": f"Clip to [{round(lower, 2)}, {round(upper, 2)}]",
                            "severity": "medium",
                        })

    # 6. Universal checks
    for col_info in schema:
        col = col_info["name"]
        if col not in df.columns:
            continue
        ctype = col_info.get("type")
        for check in (
            check_numbers_as_text(df, col, ctype),
            check_mixed_dates(df, col, ctype),
            check_category_variants(df, col, ctype),
            check_duplicate_ids(df, col),
        ):
            if check:
                add_suggestion(check)

    # 7. Duplicate rows
    dup_count = int(df.duplicated().sum())
    if dup_count > 0:
        add_suggestion({
            "id": "drop_duplicates",
            "column": None,
            "issue": f"{dup_count} duplicate rows",
            "action": "drop_duplicates",
            "label": f"Remove {dup_count} duplicate rows",
            "detail": "Identical rows can skew counts and aggregations.",
            "severity": "medium",
        })

    return suggestions


def apply_fixes(df: pd.DataFrame, fix_ids: list, schema: list) -> tuple[pd.DataFrame, list, list]:
    """Apply selected fixes and return cleaned df + change log."""
    log = []
    applied = []
    source = df
    df = df.copy()
    type_by_col = {c.get("name"): c.get("type") for c in schema}

    for fix_id in fix_ids:
        if fix_id == "drop_duplicates":
            before = len(df)
            df = df.drop_duplicates().reset_index(drop=True)
            removed = before - len(df)
            log.append(f"Removed {removed} duplicate rows")
            if removed > 0:
                applied.append(fix_id)
            continue

        if "::" not in fix_id:
            continue
        action, col = fix_id.split("::", 1)
        if col not in df.columns and action != "drop_column":
            continue

        if action == "drop_column":
            if col in df.columns:
                df = df.drop(columns=[col])
                log.append(f'Dropped column "{col}"')
                applied.append(fix_id)

        elif action == "fill_median":
            numeric = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan)
            med = numeric.median()
            filled = int(df[col].isna().sum())
            df[col] = numeric.fillna(med)
            log.append(f'Filled {filled} nulls in "{col}" with median ({round(med, 2)})')
            if filled > 0:
                applied.append(fix_id)

        elif action == "knn_impute":
            before = int(df[col].isna().sum())
            imputed, filled = _knn_fill_numeric(df, col)
            df[col] = imputed
            log.append(f'KNN-imputed {filled} nulls in "{col}"')
            if before > 0 and filled > 0:
                applied.append(fix_id)

        elif action == "fill_unknown":
            filled = int(df[col].isna().sum())
            df[col] = df[col].fillna("Unknown")
            log.append(f'Filled {filled} nulls in "{col}" with "Unknown"')
            if filled > 0:
                applied.append(fix_id)

        elif action in ("trim", "trim_whitespace"):
            before = df[col].copy()
            df[col] = df[col].apply(lambda x: x.strip() if isinstance(x, str) else x)
            changed = int((before != df[col]).fillna(False).sum())
            log.append(f'Trimmed whitespace in "{col}"')
            if changed > 0:
                applied.append(fix_id)

        elif action == "fix_string_nulls":
            before = int(df[col].isna().sum())
            df[col] = df[col].apply(
                lambda x: np.nan if (isinstance(x, str) and x.strip().lower() in STRING_NULLS) else x
            )
            after = int(df[col].isna().sum())
            converted = after - before
            if converted > 0:
                if type_by_col.get(col) in ("integer", "float"):
                    numeric = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan)
                    med = numeric.median()
                    df[col] = numeric.fillna(med)
                    log.append(f'Converted {converted} string-nulls in "{col}" and filled missing values with median ({round(med, 2)})')
                else:
                    df[col] = df[col].fillna("Unknown")
                    log.append(f'Converted {converted} string-nulls in "{col}" and filled missing values with "Unknown"')
                applied.append(fix_id)
            else:
                log.append(f'Converted 0 string-nulls in "{col}" to missing values')

        elif action == "convert_numeric":
            values = df[col]
            is_text = values.map(lambda v: isinstance(v, str))
            numeric = pd.to_numeric(values.where(~is_text), errors="coerce").astype(float)
            text = _text_values(values)
            numeric.loc[text.index] = _to_number(text)
            lost = int((values.notna() & numeric.isna()).sum())
            df[col] = numeric
            log.append(f'Converted "{col}" to numbers' + (f" ({lost} non-numeric values left empty)" if lost else ""))
            applied.append(fix_id)

        elif action == "standardize_dates":
            values = df[col]
            text = values.dropna().astype(str).str.strip()
            day_first = bool(_day_first(text))
            parsed = pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=day_first)
            has_time = bool((parsed.dropna().dt.time != pd.Timestamp(0).time()).any())
            fmt = "%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"
            out = values.astype(object).copy()
            ok = parsed.notna()
            out.loc[parsed.index[ok]] = parsed[ok].dt.strftime(fmt)
            df[col] = out
            skipped = int((~ok).sum())
            log.append(f'Standardized {int(ok.sum())} dates in "{col}" to {"YYYY-MM-DD HH:MM:SS" if has_time else "YYYY-MM-DD"}'
                       + (f" ({skipped} unreadable values kept as they were)" if skipped else ""))
            if ok.any():
                applied.append(fix_id)

        elif action == "merge_variants":
            values = df[col]
            text = _text_values(values)
            mapping = _variant_groups(text)
            if mapping:
                stripped = values.map(lambda v: v.strip() if isinstance(v, str) else v)
                changed = int(stripped.isin(list(mapping)).sum())
                df[col] = stripped.map(lambda v: mapping.get(v, v) if isinstance(v, str) else v).where(values.notna(), values)
                log.append(f'Merged {len(mapping)} spelling variants in "{col}" ({changed} rows)')
                applied.append(fix_id)

        elif action == "drop_duplicate_ids":
            before = len(df)
            keep = df[col].isna() | ~df[col].duplicated(keep="first")
            df = df[keep].reset_index(drop=True)
            removed = before - len(df)
            log.append(f'Removed {removed} rows with a repeated "{col}" (kept the first of each)')
            if removed:
                applied.append(fix_id)

        elif action == "cap_outliers":
            numeric = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan)
            # Use the fences the user previewed (computed on the data before any
            # selected imputation shifted the distribution).
            fences = _iqr_fences(source[col]) if col in source.columns else _iqr_fences(numeric)
            if fences:
                lower, upper = fences
                capped = int(((numeric < lower) | (numeric > upper)).sum())
                df[col] = numeric.clip(lower=lower, upper=upper)
                log.append(f'Capped {capped} outliers in "{col}" to [{round(lower, 2)}, {round(upper, 2)}]')
                if capped > 0:
                    applied.append(fix_id)

    return df, log, applied


def clean_dataset(dataset_id: str, fix_ids: list, schema: list) -> dict:
    df = _load_df(dataset_id)
    if df is None:
        return {"error": "Dataset data not found"}

    cleaned, log, applied = apply_fixes(df, fix_ids, schema)

    clean_path = DATA_DIR / f"{dataset_id}_clean.parquet"
    try:
        cleaned.to_parquet(clean_path, index=False)
        upload_dataset_artifact(dataset_id, clean_path)
    except (ImportError, OSError, ValueError, TypeError, RuntimeError) as exc:
        logger.warning("Parquet clean artifact failed, trying CSV: %s: %s", type(exc).__name__, exc)
        clean_path = DATA_DIR / f"{dataset_id}_clean.csv"
        cleaned.to_csv(clean_path, index=False)
        upload_dataset_artifact(dataset_id, clean_path)

    return {
        "log": log,
        "rows_before": len(df),
        "rows_after": len(cleaned),
        "cols_before": len(df.columns),
        "cols_after": len(cleaned.columns),
        "applied_fix_ids": applied,
    }


def get_clean_csv(dataset_id: str) -> bytes | None:
    p = DATA_DIR / f"{dataset_id}_clean.parquet"
    if not p.exists():
        ensure_dataset_file(dataset_id, p.name)
    if p.exists():
        return pd.read_parquet(p).to_csv(index=False).encode("utf-8")
    c = DATA_DIR / f"{dataset_id}_clean.csv"
    if not c.exists():
        ensure_dataset_file(dataset_id, c.name)
    if c.exists():
        return c.read_bytes()
    return None


def ensure_original_backup(dataset_id: str) -> None:
    """Snapshot the as-uploaded data once, before the first promotion.

    Large uploads are stored as CSV (no parquet yet), and feature engineering can
    be promoted without any cleaning; both must still be restorable.
    """
    backup = DATA_DIR / f"{dataset_id}_original.parquet"
    if backup.exists() or has_original_backup(dataset_id):
        return
    df = _load_df(dataset_id)
    if df is None:
        return
    df.to_parquet(backup, index=False)
    upload_dataset_artifact(dataset_id, backup)


def discard_derived_artifacts(dataset_id: str) -> None:
    """Drop cleaned/engineered outputs that no longer match the active data."""
    for name in (f"{dataset_id}_clean.parquet", f"{dataset_id}_clean.csv",
                 f"{dataset_id}_feat.parquet", f"{dataset_id}_feat.csv",
                 f"{dataset_id}_pre_feat.parquet"):
        (DATA_DIR / name).unlink(missing_ok=True)
        delete_dataset_artifact(dataset_id, name)


def promote_cleaned(dataset_id: str) -> dict:
    import shutil
    clean_parquet = DATA_DIR / f"{dataset_id}_clean.parquet"
    clean_csv = DATA_DIR / f"{dataset_id}_clean.csv"
    main_parquet = DATA_DIR / f"{dataset_id}.parquet"

    src = clean_parquet if clean_parquet.exists() else (clean_csv if clean_csv.exists() else None)
    if src is None:
        ensure_dataset_file(dataset_id, clean_parquet.name)
        ensure_dataset_file(dataset_id, clean_csv.name)
        src = clean_parquet if clean_parquet.exists() else (clean_csv if clean_csv.exists() else None)
    if src is None:
        return {"error": "No cleaned data found — run cleaning first"}

    ensure_original_backup(dataset_id)

    if src.suffix == ".parquet":
        df = pd.read_parquet(src)
    else:
        df = pd.read_csv(src)

    df.to_parquet(main_parquet, index=False)
    upload_dataset_artifact(dataset_id, main_parquet)
    return {"ok": True, "df": df}


def has_original_backup(dataset_id: str) -> bool:
    backup = DATA_DIR / f"{dataset_id}_original.parquet"
    if not backup.exists():
        ensure_dataset_file(dataset_id, backup.name)
    return backup.exists()


def restore_original(dataset_id: str) -> dict:
    import shutil
    backup = DATA_DIR / f"{dataset_id}_original.parquet"
    main = DATA_DIR / f"{dataset_id}.parquet"
    if not backup.exists():
        ensure_dataset_file(dataset_id, backup.name)
    if not backup.exists():
        return {"error": "No original backup found"}
    shutil.copy(backup, main)
    upload_dataset_artifact(dataset_id, main)
    discard_derived_artifacts(dataset_id)
    df = pd.read_parquet(main)
    return {"ok": True, "df": df}
