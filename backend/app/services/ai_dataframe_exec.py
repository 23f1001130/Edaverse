import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from app.services.store import ensure_dataset_file

DATA_DIR = Path(__file__).parent.parent.parent / "data" / "datasets"

ALLOWED_METHODS = {
    "abs", "agg", "astype", "corr", "count", "describe", "dropna", "fillna",
    "groupby", "head", "idxmax", "idxmin", "max", "mean", "median", "min",
    "nlargest", "nsmallest", "nunique", "quantile", "reset_index", "round",
    "size", "sort_index", "sort_values", "std", "sum", "tail", "to_frame",
    "value_counts",
    # Pure, side-effect-free helpers the model commonly needs for rates and
    # comparisons ("churn rate by contract type").
    "eq", "ne", "lt", "le", "gt", "ge", "isin", "isna", "notna", "between",
    "rename", "unstack", "stack", "loc", "assign", "map", "unique",
    "div", "mul", "add", "sub", "pct_change", "cumsum", "rank", "diff", "clip",
    "pivot_table", "dt", "year", "month", "quarter", "dayofweek",
}
ALLOWED_NAMES = {"df", "result", "True", "False", "None"}
# agg() dispatches string names to *any* DataFrame/GroupBy method (e.g. "to_csv",
# "to_pickle", "query"), so its function specs must come from this closed set.
SAFE_AGG_FUNCS = {
    "count", "first", "last", "max", "mean", "median", "min", "nunique",
    "prod", "sem", "size", "skew", "std", "sum", "var",
}
SAFE_AGG_KEYWORDS = {"axis", "numeric_only"}


def _is_str(node) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_safe_agg_spec(node) -> bool:
    if _is_str(node):
        return node.value in SAFE_AGG_FUNCS
    if isinstance(node, (ast.List, ast.Tuple)):
        return bool(node.elts) and all(_is_safe_agg_spec(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _is_str(k) for k in node.keys) and all(_is_safe_agg_spec(v) for v in node.values)
    return False


def _validate_agg_call(node: ast.Call) -> None:
    for arg in node.args:
        if not _is_safe_agg_spec(arg):
            raise ValueError("agg() only accepts standard aggregation names.")
    for kw in node.keywords:
        if kw.arg == "func" and _is_safe_agg_spec(kw.value):
            continue
        if kw.arg in SAFE_AGG_KEYWORDS and isinstance(kw.value, ast.Constant) and not isinstance(kw.value.value, str):
            continue
        # Named aggregation: total=("column", "sum")
        value = kw.value
        if (kw.arg and isinstance(value, ast.Tuple) and len(value.elts) == 2
                and _is_str(value.elts[0]) and _is_str(value.elts[1]) and value.elts[1].value in SAFE_AGG_FUNCS):
            continue
        raise ValueError("agg() only accepts standard aggregation names.")


def _validate_pivot_table_call(node: ast.Call) -> None:
    # aggfunc dispatches string names like agg() does.
    for kw in node.keywords:
        if kw.arg == "aggfunc" and not _is_safe_agg_spec(kw.value):
            raise ValueError("pivot_table() only accepts standard aggregation names.")
    if len(node.args) > 3:
        raise ValueError("pivot_table() aggfunc must be passed by keyword.")


def is_dataframe_question(question: str) -> bool:
    q = question.lower()
    signals = (
        "group by", "groupby", " by ", "correlation", "correlate", "average",
        "mean", "median", "sum", "total", "top", "bottom", "rank", "compare",
        "breakdown", "distribution", "value counts", "count by", "highest",
        "lowest", "relationship",
    )
    return any(s in q for s in signals)


def _active_dataset_path(dataset_id: str) -> Path | None:
    parquet = DATA_DIR / f"{dataset_id}.parquet"
    if not parquet.exists():
        ensure_dataset_file(dataset_id, parquet.name)
    if parquet.exists():
        return parquet
    csv_path = DATA_DIR / f"{dataset_id}.csv"
    if not csv_path.exists():
        ensure_dataset_file(dataset_id, csv_path.name)
    if csv_path.exists():
        return csv_path
    return None


def _validate_code(code: str) -> None:
    tree = ast.parse(code)
    if len(tree.body) > 3:
        raise ValueError("Only short pandas snippets are allowed.")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
                             ast.Raise, ast.Lambda, ast.Global, ast.Nonlocal, ast.Delete)):
            raise ValueError(f"Unsupported code construct: {node.__class__.__name__}")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in ALLOWED_METHODS:
                raise ValueError(f"Unsupported pandas operation: {node.attr}")
        if isinstance(node, ast.Name):
            if node.id not in ALLOWED_NAMES:
                raise ValueError(f"Unsupported name: {node.id}")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                raise ValueError(f"Direct function calls are not allowed: {func.id}")
            if isinstance(func, ast.Attribute) and func.attr not in ALLOWED_METHODS:
                raise ValueError(f"Unsupported call: {func.attr}")
            if isinstance(func, ast.Attribute) and func.attr == "agg":
                _validate_agg_call(node)
            if isinstance(func, ast.Attribute) and func.attr == "pivot_table":
                _validate_pivot_table_call(node)
        if isinstance(node, ast.keyword) and node.arg is None:
            raise ValueError("Keyword unpacking is not allowed.")


def execute_pandas_code(dataset_id: str, code: str, timeout: int = 8) -> dict:
    _validate_code(code)
    dataset_path = _active_dataset_path(dataset_id)
    if dataset_path is None:
        raise ValueError("Dataset data file not found.")

    runner = f"""
import json
import pandas as pd

path = {str(dataset_path)!r}
if path.endswith(".parquet"):
    df = pd.read_parquet(path)
else:
    df = pd.read_csv(path)

{code}

def pack(value):
    if hasattr(value, "to_dict"):
        try:
            if hasattr(value, "reset_index"):
                value = value.reset_index()
            if hasattr(value, "head"):
                value = value.head(50)
            return value.to_dict(orient="records")
        except TypeError:
            return value.to_dict()
    if hasattr(value, "item"):
        return value.item()
    return value

print(json.dumps({{"result": pack(result)}}, default=str))
"""
    # Run from a throwaway directory so any relative path a snippet manages to
    # touch never lands in the app or dataset folders.
    with tempfile.TemporaryDirectory(prefix="ai_exec_") as workdir:
        script = Path(workdir) / "runner.py"
        script.write_text(runner, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", str(script)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=workdir,
        )
        if proc.returncode != 0:
            raise ValueError(proc.stderr.strip()[:500] or "Pandas execution failed.")
        return json.loads(proc.stdout.strip())
