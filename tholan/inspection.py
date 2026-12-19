"""Dataset reading, automatic inspection, variable-mapping inference and cleaning proposals.
Nothing here modifies an uploaded dataset: cleaning always produces a NEW version from approved proposals."""
import math
import re

import numpy as np
import pandas as pd

from .stats_engine import clean_cat, default_positive, _sort_levels

ALLOWED_EXT = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".dta", ".sav"}
CODE_CANDIDATES = [999, 9999, 99999, 88888, -9, -99, -999, -9999, 777, 888]

# plausible ranges (very conservative heuristics, matched on variable names)
RANGE_RULES = [
    (r"(^|_)age(_|$|y)", 0, 120, "age (years)"),
    (r"weight|(^|_)wt(_|$)", 0.3, 500, "weight (kg)"),
    (r"height|(^|_)ht(_|$)", 20, 250, "height (cm)"),
    (r"bmi", 8, 100, "BMI"),
    (r"sbp|systolic", 40, 300, "systolic BP (mmHg)"),
    (r"dbp|diastolic", 20, 200, "diastolic BP (mmHg)"),
    (r"pulse|heart_?rate|(^|_)hr(_|$)", 20, 300, "heart rate (bpm)"),
    (r"hba1c", 3, 20, "HbA1c (%)"),
    (r"percent|pct", 0, 100, "percentage"),
]


def read_dataset(path, ext):
    ext = ext.lower()
    if ext == ".csv":
        df = pd.read_csv(path, low_memory=False)
    elif ext in (".tsv", ".txt"):
        df = pd.read_csv(path, sep=None, engine="python")
    elif ext in (".xlsx", ".xls"):
        df = pd.read_excel(path)
    elif ext == ".dta":
        df = pd.read_stata(path, convert_categoricals=True)
    elif ext == ".sav":
        try:
            import pyreadstat  # optional
        except ImportError as e:
            raise ValueError("SPSS (.sav) support needs the optional package 'pyreadstat' "
                             "(pip install pyreadstat).") from e
        df, _ = pyreadstat.read_sav(path, apply_value_formats=True)
    else:
        raise ValueError(f"Unsupported file type '{ext}'")
    if df.shape[1] == 0 or df.shape[0] == 0:
        raise ValueError("The file contains no data")
    df.columns = [str(c).strip() for c in df.columns]
    if len(set(df.columns)) != len(df.columns):
        raise ValueError("Duplicate column names found; please make column names unique")
    return df


def _is_numeric_like(s):
    t = pd.to_numeric(s, errors="coerce")
    return t


def infer_mapping(df):
    mapping = {}
    n = len(df)
    for col in df.columns:
        s = df[col]
        nn = s.dropna()
        nuniq = nn.nunique()
        spec = {"label": col, "type": "text", "role": "none", "units": "", "missing_codes": [],
                "positive_level": None, "reference_level": None}
        lname = col.lower()
        if pd.api.types.is_datetime64_any_dtype(s):
            spec["type"] = "date"
        elif pd.api.types.is_bool_dtype(s):
            spec["type"] = "binary"
        elif pd.api.types.is_numeric_dtype(s):
            if re.search(r"(^|_)(id|mrn|uhid|sno|serial)(_|$)", lname) and nuniq >= 0.9 * max(len(nn), 1):
                spec["type"], spec["role"] = "id", "id"
            elif nuniq == 2:
                spec["type"] = "binary"
            elif nuniq <= 6 and (nn % 1 == 0).all():
                spec["type"] = "categorical"
            else:
                spec["type"] = "continuous"
        else:
            num = _is_numeric_like(nn)
            if len(nn) and num.notna().mean() >= 0.9:
                spec["type"] = "continuous"
            elif re.search(r"(^|_)(id|mrn|uhid)(_|$)", lname) and nuniq >= 0.9 * max(len(nn), 1):
                spec["type"], spec["role"] = "id", "id"
            else:
                cats = clean_cat(nn.astype(str)).str.lower().nunique() if len(nn) else 0
                if cats == 2:
                    spec["type"] = "binary"
                elif cats <= 20 and cats <= max(0.5 * len(nn), 2):
                    spec["type"] = "categorical"
                else:
                    parsed = pd.to_datetime(nn.head(50), errors="coerce") if len(nn) else pd.Series(dtype="datetime64[ns]")
                    spec["type"] = "date" if len(parsed) and parsed.notna().mean() > 0.9 and re.search(r"date|dob|time", lname) else "text"
        if spec["type"] in ("binary", "categorical"):
            lv = _sort_levels(clean_cat(nn).dropna().unique())
            # collapse case/whitespace variants before guessing levels
            lv_norm = _sort_levels({str(x).strip().lower(): str(x).strip() for x in lv}.values())
            if spec["type"] == "binary" and len(lv_norm) == 2:
                spec["positive_level"] = default_positive(lv_norm)
                spec["reference_level"] = [x for x in lv_norm if x != spec["positive_level"]][0]
        mapping[col] = spec
    return mapping


def inspect_dataframe(df):
    n, p = df.shape
    cols, proposals = [], []
    pid = 0

    def add(ptype, column, desc, count, **params):
        nonlocal pid
        pid += 1
        proposals.append({"id": f"p{pid}", "type": ptype, "column": column, "description": desc,
                          "count": int(count), "params": params})

    dups = int(df.duplicated().sum())
    if dups:
        add("drop_duplicates", None, f"Remove {dups} exact duplicate row(s) (keeps first occurrence).", dups)
    issues = []
    suggested_codes = {}
    for col in df.columns:
        s = df[col]
        miss = int(s.isna().sum())
        info = {"name": col, "dtype": str(s.dtype), "n_missing": miss, "pct_missing": round(100 * miss / n, 1),
                "n_unique": int(s.nunique()), "examples": [str(x) for x in s.dropna().unique()[:4]]}
        is_num = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
        if miss / n > 0.2:
            issues.append({"severity": "major", "column": col, "message": f"{info['pct_missing']}% missing values."})
        elif miss:
            issues.append({"severity": "minor", "column": col, "message": f"{miss} missing value(s)."})
        if is_num:
            x = s.dropna().astype(float)
            if len(x):
                info.update({"min": float(x.min()), "max": float(x.max()), "mean": float(x.mean())})
                codes = [c for c in CODE_CANDIDATES if (x == c).any() and (c in (x.max(), x.min()))]
                if codes:
                    suggested_codes[col] = codes
                    issues.append({"severity": "major", "column": col,
                                   "message": f"Value(s) {codes} look like missing-value codes; declare them in the variable "
                                              "mapping (Missing codes) so they are not analysed as real measurements."})
                xv = x[~x.isin(codes)] if codes else x
                if len(xv) >= 8:
                    q1, q3 = np.percentile(xv, [25, 75])
                    iqr = q3 - q1
                    if iqr > 0:
                        n_out = int(((xv < q1 - 1.5 * iqr) | (xv > q3 + 1.5 * iqr)).sum())
                        info["n_outliers_iqr"] = n_out
                        if n_out:
                            issues.append({"severity": "info", "column": col,
                                           "message": f"{n_out} statistical outlier(s) (Tukey 1.5xIQR). Review only; "
                                                      "outliers are never removed automatically."})
                for pat, lo, hi, name in RANGE_RULES:
                    if re.search(pat, col.lower()):
                        bad = ((x < lo) | (x > hi)).sum()
                        if bad:
                            add("set_missing_out_of_range", col,
                                f"'{col}': set {int(bad)} value(s) outside plausible {name} range [{lo}, {hi}] to missing.",
                                bad, lo=lo, hi=hi)
                            issues.append({"severity": "major", "column": col,
                                           "message": f"{int(bad)} value(s) outside plausible range [{lo}, {hi}] for {name}."})
                        break
        else:
            sv = s.dropna().astype(str)
            if len(sv):
                stripped = sv.str.strip()
                n_ws = int((sv != stripped).sum())
                if n_ws:
                    add("trim_whitespace", col, f"'{col}': trim leading/trailing spaces in {n_ws} value(s).", n_ws)
                    issues.append({"severity": "minor", "column": col, "message": f"{n_ws} value(s) with extra whitespace."})
                num = pd.to_numeric(stripped, errors="coerce")
                if num.notna().mean() >= 0.9 and num.isna().any():
                    bad = stripped[num.isna()].unique()[:5]
                    add("to_numeric", col, f"'{col}': convert to numeric; {int(num.isna().sum())} non-numeric value(s) "
                        f"(e.g. {list(bad)}) will become missing.", num.isna().sum())
                    issues.append({"severity": "major", "column": col, "message": "Numeric column contains text entries."})
                groups = {}
                for v in stripped.unique():
                    groups.setdefault(re.sub(r"\s+", " ", v.lower()), []).append(v)
                variants = {k: v for k, v in groups.items() if len(v) > 1}
                if variants and stripped.nunique() <= 50:
                    counts = stripped.value_counts()
                    mp = {}
                    for k, vs in variants.items():
                        canon = max(vs, key=lambda z: counts[z])
                        for v in vs:
                            if v != canon:
                                mp[v] = canon
                    n_aff = int(stripped.isin(mp.keys()).sum())
                    add("harmonize_case", col, f"'{col}': harmonise inconsistent coding {mp}.", n_aff, mapping=mp)
                    issues.append({"severity": "major", "column": col, "message": f"Inconsistent coding of categories: {mp}."})
        cols.append(info)
    if dups:
        issues.insert(0, {"severity": "major", "column": None, "message": f"{dups} exact duplicate row(s)."})
    n_major = sum(1 for i in issues if i["severity"] == "major")
    report = {"n_rows": int(n), "n_cols": int(p), "n_duplicates": dups, "columns": cols, "issues": issues,
              "suggested_missing_codes": suggested_codes,
              "summary": {"complete_rows": int(df.dropna().shape[0]), "major_issues": n_major}}
    return report, proposals


def apply_proposals(df, proposals):
    """Return (new_df, operations_log). Original df is untouched."""
    out = df.copy()
    log = []
    for p in proposals:
        t, col, prm = p["type"], p.get("column"), p.get("params", {})
        before = len(out)
        affected = 0
        if t == "drop_duplicates":
            out = out.drop_duplicates(keep="first")
            affected = before - len(out)
        elif t == "trim_whitespace":
            s = out[col]
            mask = s.notna()
            new = s.where(~mask, s.astype(str).str.strip())
            affected = int((s[mask].astype(str) != new[mask].astype(str)).sum())
            out[col] = new
        elif t == "harmonize_case":
            mp = prm["mapping"]
            s = out[col].astype("object")
            st = s.map(lambda v: str(v).strip() if pd.notna(v) else v)
            new = st.map(lambda v: mp.get(v, v))
            affected = int((st != new).sum())
            out[col] = new
        elif t == "to_numeric":
            s = out[col]
            num = pd.to_numeric(s.astype(str).str.strip(), errors="coerce")
            num[s.isna()] = np.nan
            affected = int(num.isna().sum() - s.isna().sum())
            out[col] = num
        elif t == "set_missing_out_of_range":
            x = pd.to_numeric(out[col], errors="coerce")
            codes = prm.get("skip_values", [])
            bad = ((x < prm["lo"]) | (x > prm["hi"])) & ~x.isin(codes)
            affected = int(bad.sum())
            out.loc[bad, col] = np.nan
        else:
            raise ValueError(f"Unknown cleaning operation '{t}'")
        log.append({"id": p["id"], "type": t, "column": col, "description": p["description"],
                    "rows_affected": affected, "rows_before": before, "rows_after": len(out)})
    return out, log
