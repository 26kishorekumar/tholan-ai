"""
THOLAN statistical engine  (self-contained: pandas, numpy, scipy, matplotlib only)

All numbers shown anywhere in THOLAN are computed here with validated libraries,
never by a language model.  This same file is shipped inside every
"reproducible package" export, so results can be regenerated independently:

    python reproduce.py
"""
import math
import os
import platform
import warnings

import numpy as np
import pandas as pd
from scipy import stats

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ENGINE_VERSION = "1.0.0"
Z95 = 1.959963984540054

PLOT_COLORS = ["#1f6f8b", "#e07a5f", "#3d405b", "#81b29a", "#f2cc8f", "#6d597a", "#b56576", "#355070"]


# ----------------------------------------------------------------------------
# formatting helpers
# ----------------------------------------------------------------------------
def fmt_p(p):
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return "n/a"
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def pstr(p):
    """p-value for running text: 'p < 0.001' or 'p = 0.034'."""
    f = fmt_p(p)
    return "p < " + f[1:] if f.startswith("<") else f"p = {f}"


def fmt(x, d=2):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "n/a"
    return f"{x:.{d}f}"


def fmt_ci(lo, hi, d=2):
    return f"{fmt(lo, d)} to {fmt(hi, d)}"


def env_info():
    return {
        "engine_version": ENGINE_VERSION,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scipy": __import__("scipy").__version__,
        "matplotlib": matplotlib.__version__,
        "platform": platform.platform(),
    }


# ----------------------------------------------------------------------------
# loading / typing
# ----------------------------------------------------------------------------
def _sort_levels(levels):
    levels = list(levels)
    try:
        return sorted(levels, key=lambda v: float(v))
    except (TypeError, ValueError):
        return sorted(levels, key=lambda v: str(v).lower())


def clean_cat(series):
    """Convert a series to clean string categories (NaN preserved)."""
    def conv(v):
        if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NA:
            return np.nan
        if isinstance(v, (int, np.integer)):
            return str(int(v))
        if isinstance(v, (float, np.floating)):
            return str(int(v)) if float(v).is_integer() else str(v)
        s = str(v).strip()
        return np.nan if s == "" else s
    return pd.Series([conv(v) for v in series], index=series.index, dtype="object")


def apply_missing_codes(series, codes):
    if not codes:
        return series
    codes_s = {str(c).strip() for c in codes if str(c).strip() != ""}
    nums = set()
    for c in codes_s:
        try:
            nums.add(float(c))
        except ValueError:
            pass

    def f(v):
        if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NA:
            return np.nan
        if str(v).strip() in codes_s:
            return np.nan
        try:
            if float(v) in nums:
                return np.nan
        except (TypeError, ValueError):
            pass
        return v
    return pd.Series([f(v) for v in series], index=series.index, dtype="object")


def coerce_frame(df, mapping):
    """Apply the user-approved variable mapping (types and missing-value codes)."""
    out = pd.DataFrame(index=df.index)
    for col in df.columns:
        spec = mapping.get(col, {})
        vtype = spec.get("type", "text")
        s = df[col]
        if spec.get("missing_codes"):
            s = apply_missing_codes(s, spec["missing_codes"])
        if vtype == "continuous":
            out[col] = pd.to_numeric(s, errors="coerce").astype(float)
        elif vtype in ("categorical", "binary"):
            out[col] = clean_cat(s)
        elif vtype == "date":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out[col] = pd.to_datetime(s, errors="coerce")
        else:
            out[col] = s
    return out


def load_frame(path, mapping):
    raw = pd.read_csv(path, low_memory=False)
    return coerce_frame(raw, mapping)


def vtype(mapping, name):
    t = mapping.get(name, {}).get("type", "text")
    return "categorical" if t == "binary" else t


def label(mapping, name):
    return mapping.get(name, {}).get("label") or name


# ----------------------------------------------------------------------------
# generic statistical helpers
# ----------------------------------------------------------------------------
def holm(pvals):
    m = len(pvals)
    order = np.argsort(pvals)
    adj = np.empty(m)
    running = 0.0
    for rank, idx in enumerate(order):
        val = (m - rank) * pvals[idx]
        running = max(running, val)
        adj[idx] = min(1.0, running)
    return adj


def wilson(k, n, z=Z95):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def normality(x):
    """Shapiro-Wilk (n<=5000) or D'Agostino K2 (n>5000). Returns (p, test_name) or (None, reason)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 3:
        return None, "n<3"
    if np.ptp(x) == 0:
        return None, "constant values"
    if n <= 5000:
        return float(stats.shapiro(x).pvalue), "Shapiro-Wilk"
    return float(stats.normaltest(x).pvalue), "D'Agostino K2"


def desc_cont(x):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n == 0:
        return {"n": 0}
    q1, med, q3 = np.percentile(x, [25, 50, 75])
    sd = float(np.std(x, ddof=1)) if n > 1 else float("nan")
    mean = float(np.mean(x))
    if n > 1:
        h = stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n)
        ci = (mean - h, mean + h)
    else:
        ci = (float("nan"), float("nan"))
    return {"n": n, "mean": mean, "sd": sd, "median": float(med), "q1": float(q1), "q3": float(q3),
            "min": float(np.min(x)), "max": float(np.max(x)), "ci_lo": ci[0], "ci_hi": ci[1]}


def mean_sd(x, d=2):
    s = desc_cont(x)
    return "n/a" if s["n"] == 0 else f"{fmt(s['mean'], d)} ({fmt(s['sd'], d)})"


def median_iqr(x, d=2):
    s = desc_cont(x)
    return "n/a" if s["n"] == 0 else f"{fmt(s['median'], d)} [{fmt(s['q1'], d)}-{fmt(s['q3'], d)}]"


def _fig(figsize=(6, 4)):
    fig, ax = plt.subplots(figsize=figsize)
    ax.spines[["top", "right"]].set_visible(False)
    return fig, ax


def _save(fig, outdir, name):
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, name)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return name


# ----------------------------------------------------------------------------
# descriptive (Table 1)
# ----------------------------------------------------------------------------
def run_descriptive(df, mapping, item, ctx):
    variables = [v for v in item.get("variables", []) if v in df.columns]
    group = item.get("group")
    res = {"method": "Descriptive statistics", "warnings": [], "assumptions": [], "figures": []}
    levels = []
    if group and group in df.columns:
        levels = _sort_levels(df[group].dropna().unique())
    cols = ["Variable", f"Overall (n={len(df)})"] + [
        f"{label(mapping, group)} = {lv} (n={int((df[group] == lv).sum())})" for lv in levels]
    rows = []
    normal_flags = {}
    for v in variables:
        t = vtype(mapping, v)
        lab = label(mapping, v)
        if t == "continuous":
            x = df[v].dropna()
            p, _ = normality(x) if len(x) else (None, None)
            parametric = p is not None and p >= ctx["alpha"]
            normal_flags[v] = parametric
            miss = int(df[v].isna().sum())
            fn = mean_sd if parametric else median_iqr
            tag = "mean (SD)" if parametric else "median [IQR]"
            row = [f"{lab}, {tag}" + (f" (missing {miss})" if miss else ""), fn(df[v])]
            for lv in levels:
                row.append(fn(df.loc[df[group] == lv, v]))
            rows.append(row)
        elif t == "categorical":
            lv_all = _sort_levels(df[v].dropna().unique())
            miss = int(df[v].isna().sum())
            rows.append([f"{lab}, n (%)" + (f" (missing {miss})" if miss else ""), ""] + [""] * len(levels))
            if len(lv_all) > 30:
                rows.append(["   (more than 30 levels; not tabulated)", "", *[""] * len(levels)])
                continue
            for lv in lv_all:
                n_all = int((df[v] == lv).sum())
                denom = int(df[v].notna().sum())
                row = [f"   {lv}", f"{n_all} ({100 * n_all / denom:.1f}%)"]
                for g in levels:
                    sub = df[df[group] == g]
                    d2 = int(sub[v].notna().sum())
                    k = int((sub[v] == lv).sum())
                    row.append(f"{k} ({100 * k / d2:.1f}%)" if d2 else "n/a")
                rows.append(row)
    res["table"] = {"columns": cols, "rows": rows}
    res["n"] = int(len(df))
    res["assumptions"].append({"name": "Summary statistic choice",
                               "result": "Continuous variables are summarised as mean (SD) when Shapiro-Wilk "
                                         f"p >= {ctx['alpha']} in the overall sample, otherwise median [IQR].",
                               "ok": True})
    # distribution figure for continuous variables
    cont = [v for v in variables if vtype(mapping, v) == "continuous" and df[v].notna().sum() >= 2][:12]
    if cont:
        k = len(cont)
        ncol = min(3, k)
        nrow = math.ceil(k / ncol)
        fig, axes = plt.subplots(nrow, ncol, figsize=(4 * ncol, 3 * nrow), squeeze=False)
        for i, v in enumerate(cont):
            ax = axes[i // ncol][i % ncol]
            ax.hist(df[v].dropna(), bins="auto", color=PLOT_COLORS[0], edgecolor="white")
            ax.set_title(label(mapping, v), fontsize=9)
            ax.spines[["top", "right"]].set_visible(False)
        for j in range(k, nrow * ncol):
            axes[j // ncol][j % ncol].axis("off")
        res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_distributions.png"))
    res["interpretation"] = ("Table 1 describes the analysed sample. Descriptive statistics are not hypothesis tests; "
                             "inferential comparisons are reported in separate analyses.")
    return res


# ----------------------------------------------------------------------------
# group comparison (continuous outcome across categorical groups)
# ----------------------------------------------------------------------------
def welch_anova(groups):
    k = len(groups)
    n = np.array([len(g) for g in groups], dtype=float)
    m = np.array([np.mean(g) for g in groups])
    v = np.array([np.var(g, ddof=1) for g in groups])
    if np.any(v == 0):
        raise ValueError("a group has zero variance")
    w = n / v
    W = w.sum()
    mt = (w * m).sum() / W
    num = (w * (m - mt) ** 2).sum() / (k - 1)
    tmp = ((1 - w / W) ** 2 / (n - 1)).sum()
    den = 1 + 2 * (k - 2) / (k ** 2 - 1) * tmp
    F = num / den
    df2 = (k ** 2 - 1) / (3 * tmp)
    return F, k - 1, df2, float(stats.f.sf(F, k - 1, df2))


def run_group_comparison(df, mapping, cont_var, group_var, item, ctx, note=None):
    alpha = ctx["alpha"]
    d = df[[cont_var, group_var]].dropna()
    levels = [lv for lv in _sort_levels(d[group_var].unique())]
    total = len(df)
    res = {"warnings": [], "assumptions": [], "figures": [], "n": int(len(d)),
           "n_excluded_missing": int(total - len(d))}
    if note:
        res["warnings"].append(note)
    groups = {lv: d.loc[d[group_var] == lv, cont_var].values.astype(float) for lv in levels}
    small = [lv for lv, g in groups.items() if len(g) < 2]
    if len(levels) < 2 or small:
        raise ValueError("At least two groups with n>=2 each are required"
                         + (f" (too few observations in: {', '.join(map(str, small))})" if small else ""))
    override = item.get("method_override") or "auto"

    # assumptions
    norm_ok = True
    for lv, g in groups.items():
        p, name = normality(g)
        ok = p is not None and p >= alpha
        norm_ok = norm_ok and ok
        res["assumptions"].append({
            "name": f"Normality in '{lv}' ({name})" if p is not None else f"Normality in '{lv}'",
            "result": f"{pstr(p)}" if p is not None else f"not assessable ({name})", "ok": ok})
    use_param = norm_ok if override == "auto" else (override == "parametric")
    if override != "auto":
        res["warnings"].append(f"Method family set by the user to '{override}' (overrides assumption check).")
    k = len(levels)
    lev_p = float(stats.levene(*groups.values(), center="median").pvalue) if all(np.ptp(g) > 0 for g in groups.values()) else None
    if lev_p is not None:
        res["assumptions"].append({"name": "Homogeneity of variance (Levene, median-centred)",
                                   "result": f"{pstr(lev_p)}", "ok": lev_p >= alpha})
    stats_out = {}
    unit_lab = label(mapping, cont_var)

    # table
    cols = [label(mapping, group_var), "n", "Mean (SD)", "Median [IQR]"]
    rows = [[str(lv), str(len(groups[lv])), mean_sd(groups[lv]), median_iqr(groups[lv])] for lv in levels]
    res["table"] = {"columns": cols, "rows": rows}

    if k == 2:
        a, b = groups[levels[0]], groups[levels[1]]
        if use_param:
            t = stats.ttest_ind(a, b, equal_var=False)
            diff = float(np.mean(a) - np.mean(b))
            va, vb = np.var(a, ddof=1) / len(a), np.var(b, ddof=1) / len(b)
            se = math.sqrt(va + vb)
            dfw = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
            h = stats.t.ppf(0.975, dfw) * se
            sp = math.sqrt(((len(a) - 1) * np.var(a, ddof=1) + (len(b) - 1) * np.var(b, ddof=1)) / (len(a) + len(b) - 2))
            dco = diff / sp if sp > 0 else float("nan")
            se_d = math.sqrt((len(a) + len(b)) / (len(a) * len(b)) + dco ** 2 / (2 * (len(a) + len(b))))
            res["method"] = "Welch's independent-samples t-test"
            stats_out = {"test_statistic": float(t.statistic), "df": float(dfw), "p_value": float(t.pvalue),
                         "mean_difference": diff, "mean_difference_ci": [diff - h, diff + h],
                         "effect_size_name": "Cohen's d", "effect_size": dco,
                         "effect_size_ci": [dco - Z95 * se_d, dco + Z95 * se_d]}
            res["interpretation"] = (
                f"Mean {unit_lab} was {fmt(np.mean(a))} in '{levels[0]}' and {fmt(np.mean(b))} in '{levels[1]}' "
                f"(mean difference {fmt(diff)}, 95% CI {fmt_ci(diff - h, diff + h)}; Welch t = {fmt(t.statistic)}, "
                f"df = {fmt(dfw, 1)}, {pstr(t.pvalue)}; Cohen's d = {fmt(dco)}).")
            res["rationale"] = ("Two independent groups, continuous outcome, approximately normal within groups: "
                                "Welch's t-test (does not assume equal variances).")
        else:
            u = stats.mannwhitneyu(a, b, alternative="two-sided")
            rrb = 2 * float(u.statistic) / (len(a) * len(b)) - 1
            res["method"] = "Mann-Whitney U test"
            stats_out = {"test_statistic": float(u.statistic), "p_value": float(u.pvalue),
                         "effect_size_name": "Rank-biserial correlation", "effect_size": rrb}
            res["interpretation"] = (
                f"Median {unit_lab} was {fmt(np.median(a))} in '{levels[0]}' and {fmt(np.median(b))} in '{levels[1]}' "
                f"(Mann-Whitney U = {fmt(u.statistic, 1)}, {pstr(u.pvalue)}; rank-biserial r = {fmt(rrb)}, "
                f"positive values mean '{levels[0]}' tends to be higher).")
            res["rationale"] = ("Two independent groups with a non-normal (or non-assessable) outcome distribution: "
                                "Mann-Whitney U test.")
    else:
        arrs = list(groups.values())
        N = sum(len(g) for g in arrs)
        if use_param:
            welch = lev_p is not None and lev_p < alpha
            if welch:
                F, d1, d2, p = welch_anova(arrs)
                res["method"] = "Welch's one-way ANOVA"
                res["rationale"] = "Three or more independent groups, approximately normal but unequal variances: Welch's ANOVA."
            else:
                F, p = stats.f_oneway(*arrs)
                d1, d2 = k - 1, N - k
                res["method"] = "One-way ANOVA"
                res["rationale"] = "Three or more independent groups, approximately normal with similar variances: one-way ANOVA."
            grand = np.concatenate(arrs).mean()
            ssb = sum(len(g) * (g.mean() - grand) ** 2 for g in arrs)
            sst = sum(((g - grand) ** 2).sum() for g in arrs)
            eta2 = ssb / sst if sst > 0 else float("nan")
            stats_out = {"test_statistic": float(F), "df": [float(d1), float(d2)], "p_value": float(p),
                         "effect_size_name": "Eta-squared", "effect_size": float(eta2)}
            res["interpretation"] = (f"{unit_lab} differed across {label(mapping, group_var)} groups: "
                                     f"F({fmt(d1, 0)}, {fmt(d2, 1 if welch else 0)}) = {fmt(F)}, {pstr(p)}, eta-squared = {fmt(eta2)}.")
            if p < alpha:
                pairs, pv = [], []
                for i in range(k):
                    for j in range(i + 1, k):
                        if welch:
                            tt = stats.ttest_ind(arrs[i], arrs[j], equal_var=False)
                        else:
                            tt = stats.ttest_ind(arrs[i], arrs[j], equal_var=True)
                        pairs.append((levels[i], levels[j], float(np.mean(arrs[i]) - np.mean(arrs[j]))))
                        pv.append(float(tt.pvalue))
                adj = holm(np.array(pv))
                res["posthoc"] = {"method": "Pairwise t-tests with Holm adjustment",
                                  "columns": ["Comparison", "Mean difference", "Adjusted p"],
                                  "rows": [[f"{a} vs {b}", fmt(dd), fmt_p(float(ap))] for (a, b, dd), ap in zip(pairs, adj)]}
        else:
            H = stats.kruskal(*arrs)
            eps2 = float(H.statistic) / (N - 1)
            res["method"] = "Kruskal-Wallis H test"
            res["rationale"] = "Three or more independent groups with a non-normal outcome: Kruskal-Wallis test."
            stats_out = {"test_statistic": float(H.statistic), "df": k - 1, "p_value": float(H.pvalue),
                         "effect_size_name": "Epsilon-squared", "effect_size": eps2}
            res["interpretation"] = (f"{unit_lab} differed across {label(mapping, group_var)} groups: "
                                     f"H({k - 1}) = {fmt(H.statistic)}, {pstr(H.pvalue)}, epsilon-squared = {fmt(eps2)}.")
            if H.pvalue < alpha:
                pairs, pv = [], []
                for i in range(k):
                    for j in range(i + 1, k):
                        mw = stats.mannwhitneyu(arrs[i], arrs[j], alternative="two-sided")
                        pairs.append((levels[i], levels[j]))
                        pv.append(float(mw.pvalue))
                adj = holm(np.array(pv))
                res["posthoc"] = {"method": "Pairwise Mann-Whitney tests with Holm adjustment",
                                  "columns": ["Comparison", "Adjusted p"],
                                  "rows": [[f"{a} vs {b}", fmt_p(float(ap))] for (a, b), ap in zip(pairs, adj)]}
    res["stats"] = stats_out
    res["n_tests"] = 1
    # figure
    fig, ax = _fig((max(4.5, 1.3 * k + 2), 4.2))
    ax.boxplot([groups[lv] for lv in levels], tick_labels=[str(lv) for lv in levels], showfliers=False,
               patch_artist=True, boxprops=dict(facecolor="#dbe9ef"), medianprops=dict(color="#1f3b4d"))
    rng = np.random.default_rng(0)
    for i, lv in enumerate(levels, start=1):
        ax.scatter(rng.normal(i, 0.04, len(groups[lv])), groups[lv], s=10, alpha=0.5, color=PLOT_COLORS[i % len(PLOT_COLORS)], zorder=3)
    ax.set_ylabel(unit_lab)
    ax.set_xlabel(label(mapping, group_var))
    res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_boxplot.png"))
    return res


# ----------------------------------------------------------------------------
# categorical vs categorical
# ----------------------------------------------------------------------------
def default_positive(levels):
    low = {str(l).lower(): l for l in levels}
    for cand in ("1", "yes", "true", "present", "positive", "dead", "death", "case", "abnormal", "y", "male"):
        if cand in low and len(levels) == 2:
            return low[cand]
    return levels[-1]


def run_cat_cat(df, mapping, outcome, predictor, item, ctx):
    alpha = ctx["alpha"]
    d = df[[outcome, predictor]].dropna()
    ct = pd.crosstab(d[predictor], d[outcome])
    rlev = _sort_levels(ct.index)
    clev = _sort_levels(ct.columns)
    ct = ct.loc[rlev, clev]
    if ct.shape[0] < 2 or ct.shape[1] < 2:
        raise ValueError("Both variables need at least two observed levels")
    res = {"warnings": [], "assumptions": [], "figures": [], "n": int(len(d)),
           "n_excluded_missing": int(len(df) - len(d))}
    chi2, p_chi, dof, expected = stats.chi2_contingency(ct.values, correction=False)
    min_exp = float(expected.min())
    pct_low = float((expected < 5).mean() * 100)
    res["assumptions"].append({"name": "Expected cell counts >= 5",
                               "result": f"minimum expected = {fmt(min_exp)}; {pct_low:.0f}% of cells < 5",
                               "ok": min_exp >= 5})
    n = int(ct.values.sum())
    k = min(ct.shape) - 1
    cramer = math.sqrt(chi2 / (n * k)) if k > 0 and n > 0 else float("nan")
    stats_out = {"cramers_v": cramer}
    is22 = ct.shape == (2, 2)
    override = item.get("method_override") or "auto"
    if is22 and (min_exp < 5 or override == "nonparametric"):
        orr = stats.fisher_exact(ct.values)
        p = float(orr[1])
        res["method"] = "Fisher's exact test"
        res["rationale"] = "2x2 table with at least one expected count < 5: Fisher's exact test."
        stats_out.update({"p_value": p})
    else:
        p = float(p_chi)
        res["method"] = "Pearson chi-square test"
        res["rationale"] = "Two categorical variables with adequate expected counts: Pearson chi-square test."
        stats_out.update({"test_statistic": float(chi2), "df": int(dof), "p_value": p})
        if min_exp < 5:
            res["warnings"].append("Some expected counts are < 5; the chi-square approximation may be unreliable. "
                                   "Consider collapsing categories (exact r x c tests are not implemented).")
    # table
    cols = [label(mapping, predictor), "n"] + [f"{label(mapping, outcome)} = {c}, n (row %)" for c in clev]
    rows = []
    for r in rlev:
        tot = int(ct.loc[r].sum())
        rows.append([str(r), str(tot)] + [f"{int(ct.loc[r, c])} ({100 * ct.loc[r, c] / tot:.1f}%)" for c in clev])
    res["table"] = {"columns": cols, "rows": rows}
    interp = (f"The distribution of {label(mapping, outcome)} differed across {label(mapping, predictor)} levels "
              if p < alpha else
              f"No statistically significant difference in the distribution of {label(mapping, outcome)} across "
              f"{label(mapping, predictor)} levels was detected ")
    if is22:
        pos = mapping.get(outcome, {}).get("positive_level")
        pos = pos if pos in clev else default_positive(clev)
        ref = mapping.get(predictor, {}).get("reference_level")
        ref = ref if ref in rlev else rlev[0]
        exp_lv = [r for r in rlev if r != ref][0]
        neg = [c for c in clev if c != pos][0]
        a, b = int(ct.loc[exp_lv, pos]), int(ct.loc[exp_lv, neg])
        c_, d_ = int(ct.loc[ref, pos]), int(ct.loc[ref, neg])
        add = 0.5 if 0 in (a, b, c_, d_) else 0.0
        a1, b1, c1, d1 = a + add, b + add, c_ + add, d_ + add
        orv = (a1 * d1) / (b1 * c1)
        se = math.sqrt(1 / a1 + 1 / b1 + 1 / c1 + 1 / d1)
        or_ci = [math.exp(math.log(orv) - Z95 * se), math.exp(math.log(orv) + Z95 * se)]
        rr = (a1 / (a1 + b1)) / (c1 / (c1 + d1))
        se_rr = math.sqrt(1 / a1 - 1 / (a1 + b1) + 1 / c1 - 1 / (c1 + d1))
        rr_ci = [math.exp(math.log(rr) - Z95 * se_rr), math.exp(math.log(rr) + Z95 * se_rr)]
        stats_out.update({"odds_ratio": orv, "odds_ratio_ci": or_ci, "risk_ratio": rr, "risk_ratio_ci": rr_ci,
                          "or_definition": f"'{exp_lv}' vs '{ref}' for outcome level '{pos}'"})
        if add:
            res["warnings"].append("A zero cell was present; 0.5 was added to each cell for OR/RR (Haldane-Anscombe).")
        interp += (f"({pstr(p)}). Odds ratio for {label(mapping, outcome)} = '{pos}' comparing '{exp_lv}' with "
                   f"'{ref}': {fmt(orv)} (95% CI {fmt_ci(*or_ci)}); risk ratio {fmt(rr)} (95% CI {fmt_ci(*rr_ci)}). "
                   f"Cramer's V = {fmt(cramer)}.")
    else:
        interp += f"({res['method']}, {pstr(p)}; Cramer's V = {fmt(cramer)})."
    res["stats"] = stats_out
    res["interpretation"] = interp
    res["n_tests"] = 1
    # figure
    fig, ax = _fig((max(5, 1.2 * len(rlev) + 2.5), 4.2))
    width = 0.8 / len(clev)
    x = np.arange(len(rlev))
    for j, c in enumerate(clev):
        pcts = [100 * ct.loc[r, c] / ct.loc[r].sum() for r in rlev]
        ax.bar(x + j * width - 0.4 + width / 2, pcts, width, label=f"{c}", color=PLOT_COLORS[j % len(PLOT_COLORS)])
    ax.set_xticks(x, [str(r) for r in rlev])
    ax.set_ylabel(f"% within {label(mapping, predictor)}")
    ax.set_xlabel(label(mapping, predictor))
    ax.legend(title=label(mapping, outcome), frameon=False, fontsize=8)
    res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_bars.png"))
    return res


# ----------------------------------------------------------------------------
# correlation
# ----------------------------------------------------------------------------
def run_correlation(df, mapping, v1, v2, item, ctx):
    alpha = ctx["alpha"]
    d = df[[v1, v2]].dropna()
    n = len(d)
    if n < 4:
        raise ValueError("At least 4 complete pairs are required")
    x, y = d[v1].values.astype(float), d[v2].values.astype(float)
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        raise ValueError("One variable is constant")
    res = {"warnings": [], "assumptions": [], "figures": [], "n": int(n), "n_excluded_missing": int(len(df) - n)}
    px, nx = normality(x)
    py, ny = normality(y)
    ok = px is not None and py is not None and px >= alpha and py >= alpha
    res["assumptions"] += [
        {"name": f"Normality of {label(mapping, v1)}", "result": f"{pstr(px)}", "ok": px is not None and px >= alpha},
        {"name": f"Normality of {label(mapping, v2)}", "result": f"{pstr(py)}", "ok": py is not None and py >= alpha}]
    override = item.get("method_override") or "auto"
    use_p = ok if override == "auto" else override == "parametric"
    if use_p:
        r, p = stats.pearsonr(x, y)
        res["method"] = "Pearson correlation"
        res["rationale"] = "Two continuous, approximately normal variables: Pearson correlation."
        se = 1 / math.sqrt(n - 3)
    else:
        r, p = stats.spearmanr(x, y)
        res["method"] = "Spearman rank correlation"
        res["rationale"] = "Continuous variables with non-normal distribution: Spearman rank correlation."
        se = math.sqrt((1 + r ** 2 / 2) / (n - 3))
    z = math.atanh(max(min(r, 0.999999), -0.999999))
    ci = [math.tanh(z - Z95 * se), math.tanh(z + Z95 * se)]
    res["stats"] = {"r": float(r), "r_ci": ci, "p_value": float(p), "n": n,
                    "effect_size_name": "correlation coefficient", "effect_size": float(r)}
    sym = "r" if use_p else "rho"
    res["interpretation"] = (f"{label(mapping, v1)} and {label(mapping, v2)} showed a correlation of {sym} = {fmt(r)} "
                             f"(95% CI {fmt_ci(*ci)}, {pstr(p)}, n = {n}). Correlation does not imply causation.")
    res["table"] = {"columns": ["Variable pair", "n", "Coefficient", "95% CI", "p"],
                    "rows": [[f"{label(mapping, v1)} / {label(mapping, v2)}", str(n), f"{sym} = {fmt(r)}", fmt_ci(*ci), fmt_p(p)]]}
    res["n_tests"] = 1
    fig, ax = _fig((5, 4.2))
    ax.scatter(x, y, s=14, alpha=0.6, color=PLOT_COLORS[0])
    sl, ic = np.polyfit(x, y, 1)
    xs = np.linspace(x.min(), x.max(), 50)
    ax.plot(xs, sl * xs + ic, color=PLOT_COLORS[1])
    ax.set_xlabel(label(mapping, v1))
    ax.set_ylabel(label(mapping, v2))
    res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_scatter.png"))
    return res


def run_corr_matrix(df, mapping, item, ctx):
    vs = [v for v in item.get("variables", []) if v in df.columns and vtype(mapping, v) == "continuous"]
    if len(vs) < 2:
        raise ValueError("At least two continuous variables are required")
    sub = df[vs].astype(float)
    corr = sub.corr(method="spearman", min_periods=4)
    res = {"method": "Spearman correlation matrix", "warnings": ["Pairwise-complete observations are used; exploratory only."],
           "assumptions": [], "figures": [], "n": int(len(sub.dropna(how="any"))), "n_tests": 0,
           "rationale": "Exploratory screening of relationships among continuous variables (rank-based, robust to non-normality)."}
    res["table"] = {"columns": [""] + [label(mapping, v) for v in vs],
                    "rows": [[label(mapping, a)] + [fmt(corr.loc[a, b]) for b in vs] for a in vs]}
    fig, ax = plt.subplots(figsize=(1.0 * len(vs) + 3, 1.0 * len(vs) + 2.5))
    im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(vs)), [label(mapping, v) for v in vs], rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(len(vs)), [label(mapping, v) for v in vs], fontsize=8)
    for i in range(len(vs)):
        for j in range(len(vs)):
            val = corr.values[i, j]
            if not np.isnan(val):
                ax.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=7)
    fig.colorbar(im, ax=ax, shrink=0.8)
    res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_heatmap.png"))
    res["interpretation"] = "Spearman correlation coefficients among continuous variables (exploratory)."
    return res


# ----------------------------------------------------------------------------
# regression
# ----------------------------------------------------------------------------
def build_design(d, predictors, mapping):
    cols, terms = {}, []
    for v in predictors:
        if vtype(mapping, v) == "continuous":
            cols[label(mapping, v)] = d[v].astype(float).values
            terms.append(v)
        else:
            levels = _sort_levels(d[v].dropna().unique())
            ref = mapping.get(v, {}).get("reference_level")
            if ref not in levels:
                ref = d[v].value_counts().idxmax()
            for lv in levels:
                if lv == ref:
                    continue
                cols[f"{label(mapping, v)} [{lv} vs {ref}]"] = (d[v] == lv).astype(float).values
                terms.append(v)
    return pd.DataFrame(cols, index=d.index), terms


def vif_values(X):
    if X.shape[1] < 2:
        return {}
    try:
        R = np.corrcoef(X.values.astype(float), rowvar=False)
        inv = np.linalg.inv(R)
        return {c: float(inv[i, i]) for i, c in enumerate(X.columns)}
    except np.linalg.LinAlgError:
        return {}


def logit_fit(y, X1, maxit=100):
    n, p = X1.shape
    ybar = y.mean()
    beta = np.zeros(p)
    beta[0] = math.log(ybar / (1 - ybar))

    def ll(b):
        eta = X1 @ b
        return float(np.sum(y * eta - np.logaddexp(0, eta)))
    cur = ll(beta)
    for _ in range(maxit):
        eta = X1 @ beta
        mu = 1 / (1 + np.exp(-eta))
        W = np.clip(mu * (1 - mu), 1e-10, None)
        grad = X1.T @ (y - mu)
        H = X1.T @ (X1 * W[:, None])
        try:
            step = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            raise ValueError("Singular information matrix (collinearity or separation)")
        t = 1.0
        while t > 1e-8:
            new = ll(beta + t * step)
            if new >= cur - 1e-12:
                break
            t /= 2
        beta = beta + t * step
        if abs(new - cur) < 1e-9:
            cur = new
            break
        cur = new
    else:
        raise ValueError("Logistic model did not converge")
    eta = X1 @ beta
    mu = 1 / (1 + np.exp(-eta))
    W = np.clip(mu * (1 - mu), 1e-10, None)
    cov = np.linalg.inv(X1.T @ (X1 * W[:, None]))
    if np.max(np.abs(beta)) > 25 or np.any(np.diag(cov) > 1e4):
        raise ValueError("Probable complete/quasi-complete separation: estimates are unstable. "
                         "Reduce predictors or collapse sparse categories.")
    return beta, cov, cur, mu


def auc_mw(y, score):
    pos, neg = score[y == 1], score[y == 0]
    u = stats.mannwhitneyu(pos, neg, alternative="two-sided").statistic
    return float(u / (len(pos) * len(neg)))


def run_regression(df, mapping, outcome, predictors, item, ctx):
    alpha = ctx["alpha"]
    predictors = [p for p in predictors if p != outcome]
    allv = [outcome] + predictors
    d = df[allv].dropna()
    res = {"warnings": [], "assumptions": [], "figures": [], "n": int(len(d)),
           "n_excluded_missing": int(len(df) - len(d)), "n_tests": 0}
    if res["n_excluded_missing"]:
        res["warnings"].append(f"Complete-case analysis: {res['n_excluded_missing']} observation(s) with missing "
                               "values in the model variables were excluded.")
    X, terms = build_design(d, predictors, mapping)
    if X.shape[1] == 0:
        raise ValueError("No predictor columns available")
    n = len(d)
    X1 = np.column_stack([np.ones(n), X.values.astype(float)])
    names = ["Intercept"] + list(X.columns)
    otype = vtype(mapping, outcome)
    if np.linalg.matrix_rank(X1) < X1.shape[1]:
        raise ValueError("Predictors are perfectly collinear or a variable is constant")
    vifs = vif_values(X)
    if vifs and max(vifs.values()) > 5:
        res["warnings"].append(f"Possible multicollinearity (max VIF = {max(vifs.values()):.1f}; >5 warrants review).")
    if vifs:
        res["assumptions"].append({"name": "Multicollinearity (max VIF)", "result": fmt(max(vifs.values())),
                                   "ok": max(vifs.values()) <= 5})
    k = X.shape[1]
    if otype == "continuous":
        y = d[outcome].values.astype(float)
        if n - X1.shape[1] < 1:
            raise ValueError("Too few observations for the number of parameters")
        beta, *_ = np.linalg.lstsq(X1, y, rcond=None)
        fitted = X1 @ beta
        resid = y - fitted
        dfres = n - X1.shape[1]
        s2 = float(resid @ resid) / dfres
        cov = s2 * np.linalg.inv(X1.T @ X1)
        se = np.sqrt(np.diag(cov))
        tval = beta / se
        pv = 2 * stats.t.sf(np.abs(tval), dfres)
        tcrit = stats.t.ppf(0.975, dfres)
        ss_tot = float(((y - y.mean()) ** 2).sum())
        r2 = 1 - float(resid @ resid) / ss_tot if ss_tot > 0 else float("nan")
        adj = 1 - (1 - r2) * (n - 1) / dfres
        F = (r2 / k) / ((1 - r2) / dfres) if r2 < 1 else float("inf")
        pF = float(stats.f.sf(F, k, dfres))
        pr, nm = normality(resid)
        res["assumptions"].append({"name": f"Normality of residuals ({nm})", "result": f"{pstr(pr)}",
                                   "ok": pr is not None and pr >= alpha})
        res["method"] = "Multiple linear regression (OLS)"
        res["rationale"] = "Continuous outcome with one or more predictors: ordinary least squares regression."
        res["table"] = {"columns": ["Term", "Coefficient (B)", "95% CI", "SE", "t", "p"],
                        "rows": [[nm_, fmt(b, 3), fmt_ci(b - tcrit * s, b + tcrit * s, 3), fmt(s, 3), fmt(t, 2), fmt_p(float(p))]
                                 for nm_, b, s, t, p in zip(names, beta, se, tval, pv)]}
        res["stats"] = {"r_squared": r2, "adj_r_squared": adj, "f": float(F), "df": [k, dfres], "p_value": pF,
                        "coefficients": [{"term": nm_, "b": float(b), "ci": [float(b - tcrit * s), float(b + tcrit * s)], "p": float(p)}
                                         for nm_, b, s, p in zip(names, beta, se, pv)]}
        res["interpretation"] = (f"The model explained R-squared = {fmt(r2, 3)} (adjusted {fmt(adj, 3)}) of the variance in "
                                 f"{label(mapping, outcome)} (F({k}, {dfres}) = {fmt(F)}, {pstr(pF)}, n = {n}). "
                                 "Coefficients are mutually adjusted associations, not causal effects.")
        eff = [(nm_, b, b - tcrit * s, b + tcrit * s) for nm_, b, s in zip(names[1:], beta[1:], se[1:])]
        ref_line, xlab = 0, "Coefficient (95% CI)"
        # diagnostic plots
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.8))
        axes[0].scatter(fitted, resid, s=12, alpha=0.6, color=PLOT_COLORS[0])
        axes[0].axhline(0, color="grey", lw=1)
        axes[0].set_xlabel("Fitted values")
        axes[0].set_ylabel("Residuals")
        stats.probplot(resid, dist="norm", plot=axes[1])
        axes[1].set_title("Normal Q-Q of residuals", fontsize=9)
        for a in axes:
            a.spines[["top", "right"]].set_visible(False)
        res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_diagnostics.png"))
    elif otype == "categorical":
        levels = _sort_levels(d[outcome].unique())
        if len(levels) != 2:
            raise ValueError("Logistic regression requires a binary outcome (multinomial models are not implemented)")
        pos = mapping.get(outcome, {}).get("positive_level")
        pos = pos if pos in levels else default_positive(levels)
        y = (d[outcome] == pos).astype(float).values
        events, nonev = int(y.sum()), int(n - y.sum())
        if min(events, nonev) < 2:
            raise ValueError("Too few events or non-events to fit a model")
        epv = min(events, nonev) / k
        res["assumptions"].append({"name": "Events per variable (EPV)", "result": f"{epv:.1f}", "ok": epv >= 10})
        if epv < 10:
            res["warnings"].append(f"Events per variable = {epv:.1f} (<10): estimates may be unstable/overfitted.")
        beta, cov, llf, mu = logit_fit(y, X1)
        se = np.sqrt(np.diag(cov))
        z = beta / se
        pv = 2 * stats.norm.sf(np.abs(z))
        ybar = y.mean()
        ll0 = float(n * (ybar * math.log(ybar) + (1 - ybar) * math.log(1 - ybar)))
        lr = 2 * (llf - ll0)
        p_lr = float(stats.chi2.sf(lr, k))
        mcf = 1 - llf / ll0
        auc = auc_mw(y, mu)
        # Hosmer-Lemeshow
        hl_p = None
        try:
            bins = pd.qcut(mu, 10, duplicates="drop")
            g = pd.DataFrame({"y": y, "mu": mu, "b": bins}).groupby("b", observed=True)
            O, E, N = g["y"].sum().values, g["mu"].sum().values, g["y"].count().values
            pbar = E / N
            hl = float(np.sum((O - E) ** 2 / (N * pbar * (1 - pbar) + 1e-12)))
            if len(O) >= 3:
                hl_p = float(stats.chi2.sf(hl, len(O) - 2))
        except ValueError:
            pass
        if hl_p is not None:
            res["assumptions"].append({"name": "Calibration (Hosmer-Lemeshow)", "result": f"{pstr(hl_p)}", "ok": hl_p >= alpha})
        res["method"] = "Multivariable binary logistic regression"
        res["rationale"] = f"Binary outcome ('{pos}' vs other) with one or more predictors: logistic regression (maximum likelihood)."
        ors = np.exp(beta)
        lo, hi = np.exp(beta - Z95 * se), np.exp(beta + Z95 * se)
        res["table"] = {"columns": ["Term", "B", "SE", "Odds ratio", "95% CI for OR", "p"],
                        "rows": [[nm_, fmt(b, 3), fmt(s, 3), fmt(o, 2) if i else "-", fmt_ci(l, h, 2) if i else "-", fmt_p(float(p))]
                                 for i, (nm_, b, s, o, l, h, p) in enumerate(zip(names, beta, se, ors, lo, hi, pv))]}
        res["stats"] = {"events": events, "non_events": nonev, "outcome_positive_level": pos, "lr_chi2": lr, "lr_df": k,
                        "lr_p": p_lr, "mcfadden_r2": mcf, "auc": auc, "hosmer_lemeshow_p": hl_p,
                        "coefficients": [{"term": nm_, "or": float(o), "ci": [float(l), float(h)], "p": float(p)}
                                         for nm_, o, l, h, p in zip(names, ors, lo, hi, pv)]}
        res["interpretation"] = (f"Logistic model for {label(mapping, outcome)} = '{pos}' (events = {events}/{n}): "
                                 f"likelihood-ratio chi2({k}) = {fmt(lr)}, {pstr(p_lr)}; McFadden R2 = {fmt(mcf, 3)}; "
                                 f"apparent AUC = {fmt(auc)} (optimistic, same data). Odds ratios are adjusted associations "
                                 "and are not causal effects.")
        eff = [(nm_, o, l, h) for nm_, o, l, h in zip(names[1:], ors[1:], lo[1:], hi[1:])]
        ref_line, xlab = 1, "Odds ratio (95% CI, log scale)"
    else:
        raise ValueError("Outcome must be continuous or binary")
    # forest plot
    fig, ax = _fig((7, max(2.5, 0.45 * len(eff) + 1.2)))
    ypos = np.arange(len(eff))[::-1]
    for yp, (nm_, est, l, h) in zip(ypos, eff):
        ax.plot([l, h], [yp, yp], color=PLOT_COLORS[2], lw=1.5)
        ax.scatter([est], [yp], color=PLOT_COLORS[1], zorder=3)
    ax.axvline(ref_line, color="grey", ls="--", lw=1)
    ax.set_yticks(ypos, [e[0] for e in eff], fontsize=8)
    if ref_line == 1:
        ax.set_xscale("log")
    ax.set_xlabel(xlab)
    res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_forest.png"))
    return res


# ----------------------------------------------------------------------------
# diagnostic accuracy
# ----------------------------------------------------------------------------
def delong_auc(pos, neg):
    m, n = len(pos), len(neg)
    allv = np.concatenate([pos, neg])
    r_all = stats.rankdata(allv)
    r_pos, r_neg = stats.rankdata(pos), stats.rankdata(neg)
    v10 = (r_all[:m] - r_pos) / n
    v01 = 1 - (r_all[m:] - r_neg) / m
    auc = float(v10.mean())
    var = float(np.var(v10, ddof=1) / m + np.var(v01, ddof=1) / n)
    return auc, math.sqrt(var)


def _diag_metrics(tp, fp, fn, tn):
    se_k, se_n = tp, tp + fn
    sp_k, sp_n = tn, tn + fp
    ppv_n, npv_n = tp + fp, tn + fn
    sens = tp / se_n if se_n else float("nan")
    spec = tn / sp_n if sp_n else float("nan")
    out = {"sensitivity": sens, "sensitivity_ci": wilson(se_k, se_n),
           "specificity": spec, "specificity_ci": wilson(sp_k, sp_n),
           "ppv": tp / ppv_n if ppv_n else float("nan"), "ppv_ci": wilson(tp, ppv_n),
           "npv": tn / npv_n if npv_n else float("nan"), "npv_ci": wilson(tn, npv_n),
           "accuracy": (tp + tn) / (tp + fp + fn + tn), "tp": tp, "fp": fp, "fn": fn, "tn": tn}
    # likelihood ratios with log-method CIs (0.5 correction when a cell is zero)
    a, b, c, d_ = (tp, fp, fn, tn)
    if 0 in (a, b, c, d_):
        a, b, c, d_ = a + .5, b + .5, c + .5, d_ + .5
    s, sp = a / (a + c), d_ / (b + d_)
    lrp, lrn = s / (1 - sp), (1 - s) / sp
    se_p = math.sqrt(1 / a - 1 / (a + c) + 1 / b - 1 / (b + d_))
    se_n_ = math.sqrt(1 / c - 1 / (a + c) + 1 / d_ - 1 / (b + d_))
    out.update({"lr_pos": lrp, "lr_pos_ci": (math.exp(math.log(lrp) - Z95 * se_p), math.exp(math.log(lrp) + Z95 * se_p)),
                "lr_neg": lrn, "lr_neg_ci": (math.exp(math.log(lrn) - Z95 * se_n_), math.exp(math.log(lrn) + Z95 * se_n_))})
    return out


def _metric_rows(m):
    def pc(v, ci):
        return f"{100 * v:.1f}% ({100 * ci[0]:.1f}-{100 * ci[1]:.1f})"
    return [["Sensitivity", pc(m["sensitivity"], m["sensitivity_ci"])],
            ["Specificity", pc(m["specificity"], m["specificity_ci"])],
            ["PPV", pc(m["ppv"], m["ppv_ci"])],
            ["NPV", pc(m["npv"], m["npv_ci"])],
            ["Positive likelihood ratio", f"{fmt(m['lr_pos'])} ({fmt_ci(*m['lr_pos_ci'])})"],
            ["Negative likelihood ratio", f"{fmt(m['lr_neg'])} ({fmt_ci(*m['lr_neg_ci'])})"],
            ["Accuracy", f"{100 * m['accuracy']:.1f}%"],
            ["TP / FP / FN / TN", f"{m['tp']} / {m['fp']} / {m['fn']} / {m['tn']}"]]


def run_diagnostic(df, mapping, ref, test, item, ctx):
    d = df[[ref, test]].dropna()
    levels = _sort_levels(d[ref].unique())
    if len(levels) != 2:
        raise ValueError("Reference standard must be binary")
    pos = mapping.get(ref, {}).get("positive_level")
    pos = pos if pos in levels else default_positive(levels)
    truth = (d[ref] == pos).astype(int).values
    res = {"warnings": [], "assumptions": [], "figures": [], "n": int(len(d)),
           "n_excluded_missing": int(len(df) - len(d)), "n_tests": 1}
    n_pos, n_neg = int(truth.sum()), int(len(truth) - truth.sum())
    if n_pos < 2 or n_neg < 2:
        raise ValueError("Need at least 2 diseased and 2 non-diseased subjects")
    res["warnings"].append("PPV and NPV depend on disease prevalence; the values shown reflect the prevalence in this "
                           f"sample ({100 * n_pos / len(truth):.1f}%) and may not generalise unless sampling was consecutive/cohort-based.")
    if vtype(mapping, test) == "continuous":
        score = d[test].values.astype(float)
        direction = item.get("higher_is_positive")
        auc, se = delong_auc(score[truth == 1], score[truth == 0])
        if direction is None:
            higher = auc >= 0.5
            if not higher:
                res["warnings"].append("Lower test values were associated with disease; direction was inferred from "
                                       "the data (AUC<0.5 with higher=positive). Confirm clinically.")
        else:
            higher = bool(direction)
        s = score if higher else -score
        auc, se = delong_auc(s[truth == 1], s[truth == 0])
        z = (auc - 0.5) / se if se > 0 else float("inf")
        p_auc = float(2 * stats.norm.sf(abs(z)))
        ci = (max(0.0, auc - Z95 * se), min(1.0, auc + Z95 * se))
        pos_s, neg_s = np.sort(s[truth == 1]), np.sort(s[truth == 0])
        thr = np.unique(s)
        tp = len(pos_s) - np.searchsorted(pos_s, thr, "left")
        fp = len(neg_s) - np.searchsorted(neg_s, thr, "left")
        sens, spec = tp / len(pos_s), 1 - fp / len(neg_s)
        j = sens + spec - 1
        best = int(np.argmax(j))
        cut = float(thr[best]) if higher else float(-thr[best])
        m = _diag_metrics(int(tp[best]), int(fp[best]), int(len(pos_s) - tp[best]), int(len(neg_s) - fp[best]))
        res["method"] = "ROC analysis (DeLong confidence interval)"
        res["rationale"] = ("Continuous index test against a binary reference standard: ROC curve, AUC with DeLong CI, "
                            "and Youden-optimal cut-off.")
        res["stats"] = {"auc": auc, "auc_ci": ci, "auc_p_vs_0.5": p_auc, "cutoff": cut, "cutoff_rule": ">=" if higher else "<=",
                        "youden_j": float(j[best]), **m}
        res["assumptions"].append({"name": "Cut-off selection", "result": "Youden index maximised on the same data "
                                   "(optimistic; validate on independent data)", "ok": False})
        res["table"] = {"columns": ["Metric", f"Value at cut-off {'>=' if higher else '<='} {fmt(cut, 3)} (95% CI)"],
                        "rows": [["AUC", f"{fmt(auc, 3)} ({fmt_ci(*ci, 3)})"]] + _metric_rows(m)}
        res["interpretation"] = (f"For {label(mapping, test)} predicting {label(mapping, ref)} = '{pos}', AUC = {fmt(auc, 3)} "
                                 f"(95% CI {fmt_ci(*ci, 3)}). At the Youden-optimal cut-off ({'>=' if higher else '<='} {fmt(cut, 3)}), "
                                 f"sensitivity was {100 * m['sensitivity']:.1f}% and specificity {100 * m['specificity']:.1f}%. "
                                 "The cut-off was derived from the same data and is likely optimistic.")
        fig, ax = _fig((4.8, 4.6))
        fpr = np.concatenate([[0], (1 - spec)[::-1], [1]])
        tpr = np.concatenate([[0], sens[::-1], [1]])
        ax.plot(fpr, tpr, color=PLOT_COLORS[0], lw=2, label=f"AUC = {auc:.3f}")
        ax.plot([0, 1], [0, 1], "--", color="grey", lw=1)
        ax.scatter([1 - spec[best]], [sens[best]], color=PLOT_COLORS[1], zorder=3, label="Youden cut-off")
        ax.set_xlabel("1 - Specificity")
        ax.set_ylabel("Sensitivity")
        ax.legend(frameon=False, loc="lower right")
        res["figures"].append(_save(fig, ctx["outdir"], f"{item['id']}_roc.png"))
    else:
        tl = _sort_levels(d[test].unique())
        if len(tl) != 2:
            raise ValueError("A categorical index test must be binary")
        tpos = mapping.get(test, {}).get("positive_level")
        tpos = tpos if tpos in tl else default_positive(tl)
        t = (d[test] == tpos).astype(int).values
        m = _diag_metrics(int(((t == 1) & (truth == 1)).sum()), int(((t == 1) & (truth == 0)).sum()),
                          int(((t == 0) & (truth == 1)).sum()), int(((t == 0) & (truth == 0)).sum()))
        res["method"] = "Diagnostic accuracy (2x2 table)"
        res["rationale"] = "Binary index test against a binary reference standard: sensitivity, specificity, predictive values, likelihood ratios."
        res["stats"] = dict(m)
        res["table"] = {"columns": ["Metric", "Value (95% CI)"], "rows": _metric_rows(m)}
        res["interpretation"] = (f"{label(mapping, test)} = '{tpos}' had sensitivity {100 * m['sensitivity']:.1f}% and specificity "
                                 f"{100 * m['specificity']:.1f}% for {label(mapping, ref)} = '{pos}'.")
    return res


# ----------------------------------------------------------------------------
# dispatcher
# ----------------------------------------------------------------------------
def run_bivariate(df, mapping, item, ctx):
    o, p = item["outcome"], item["predictor"]
    to, tp = vtype(mapping, o), vtype(mapping, p)
    if to == "continuous" and tp == "categorical":
        return run_group_comparison(df, mapping, o, p, item, ctx)
    if to == "categorical" and tp == "continuous":
        return run_group_comparison(df, mapping, p, o, item, ctx,
                                    note=f"'{label(mapping, p)}' (continuous) is compared across levels of '{label(mapping, o)}'.")
    if to == "categorical" and tp == "categorical":
        return run_cat_cat(df, mapping, o, p, item, ctx)
    if to == "continuous" and tp == "continuous":
        return run_correlation(df, mapping, p, o, item, ctx)
    raise ValueError(f"Unsupported variable types ({to}, {tp})")


RUNNERS = {
    "descriptive": lambda df, m, it, c: run_descriptive(df, m, it, c),
    "bivariate": run_bivariate,
    "regression": lambda df, m, it, c: run_regression(df, m, it["outcome"], it["predictors"], it, c),
    "diagnostic": lambda df, m, it, c: run_diagnostic(df, m, it["outcome"], it["predictor"], it, c),
    "correlation_matrix": lambda df, m, it, c: run_corr_matrix(df, m, it, c),
}


def run_plan(df, mapping, plan, outdir):
    """Execute an approved plan. Returns a JSON-serialisable dict. Never raises per item."""
    ctx = {"alpha": float(plan.get("alpha", 0.05)), "outdir": outdir}
    os.makedirs(outdir, exist_ok=True)
    out_items, n_tests = [], 0
    for item in plan.get("items", []):
        if not item.get("include", True):
            continue
        base = {"id": item["id"], "type": item["type"], "title": item.get("title", item["id"])}
        runner = RUNNERS.get(item["type"])
        try:
            if runner is None:
                raise ValueError(f"Unknown analysis type '{item['type']}'")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                r = runner(df, mapping, item, ctx)
            n_tests += r.get("n_tests", 0)
            base.update(r)
            base["status"] = "ok"
        except Exception as e:  # noqa: BLE001 - report, don't crash the run
            base.update({"status": "error", "error": str(e), "warnings": [], "assumptions": [], "figures": []})
        out_items.append(_jsonable(base))
    notes = []
    if n_tests > 1:
        notes.append(f"{n_tests} inferential tests were performed with alpha = {ctx['alpha']} and no adjustment for "
                     "multiple testing; treat secondary/exploratory findings with caution.")
    return {"alpha": ctx["alpha"], "n_rows": int(len(df)), "items": out_items, "notes": notes, "n_tests": n_tests,
            "environment": env_info()}


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        v = float(o)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o
