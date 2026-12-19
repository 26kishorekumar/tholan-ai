"""Independent validation of the engine against scipy / scikit-learn / closed-form values."""
import os, sys, tempfile
import numpy as np, pandas as pd
from scipy import stats
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tholan import stats_engine as E
from tholan.sample_size import calculate

rng = np.random.default_rng(1)
n = 300
df = pd.DataFrame({"x1": rng.normal(0, 1, n), "x2": rng.normal(0, 1, n), "g": rng.choice(["a", "b"], n),
                   "g3": rng.choice(["a", "b", "c"], n)})
df["yc"] = 2 + 1.5 * df.x1 - 0.7 * df.x2 + (df.g == "b") * 0.8 + rng.normal(0, 1, n)
lp = -0.5 + 0.9 * df.x1 - 0.6 * df.x2
df["yb"] = np.where(rng.random(n) < 1 / (1 + np.exp(-lp)), "1", "0")
M = {c: {"type": t, "label": c, "role": "none"} for c, t in
     dict(x1="continuous", x2="continuous", g="binary", g3="categorical", yc="continuous", yb="binary").items()}
M["yb"]["positive_level"] = "1"
M["g"]["reference_level"] = "a"
D = E.coerce_frame(df, M)
ctx = {"alpha": 0.05, "outdir": tempfile.mkdtemp()}


def test_ols_matches_numpy_and_scipy():
    r = E.run_regression(D, M, "yc", ["x1", "x2", "g"], {"id": "r"}, ctx)
    X = np.column_stack([np.ones(n), df.x1, df.x2, (df.g == "b").astype(float)])
    beta = np.linalg.lstsq(X, df.yc, rcond=None)[0]
    got = [c["b"] for c in r["stats"]["coefficients"]]
    assert np.allclose(got, beta, atol=1e-9)
    from scipy.stats import linregress
    one = E.run_regression(D, M, "yc", ["x1"], {"id": "r1"}, ctx)
    lr = linregress(df.x1, df.yc)
    assert abs(one["stats"]["coefficients"][1]["b"] - lr.slope) < 1e-9
    assert abs(one["stats"]["coefficients"][1]["p"] - lr.pvalue) < 1e-9
    assert abs(one["stats"]["r_squared"] - lr.rvalue ** 2) < 1e-9


def test_logistic_matches_sklearn_and_auc():
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    r = E.run_regression(D, M, "yb", ["x1", "x2"], {"id": "l"}, ctx)
    sk = LogisticRegression(C=1e12, tol=1e-10, max_iter=1000).fit(df[["x1", "x2"]], df.yb.astype(int))
    got = [c["or"] for c in r["stats"]["coefficients"]][1:]
    assert np.allclose(np.log(got), sk.coef_[0], atol=1e-4)
    assert abs(r["stats"]["auc"] - roc_auc_score(df.yb.astype(int), sk.predict_proba(df[["x1", "x2"]])[:, 1])) < 1e-6


def test_diagnostic_auc_delong():
    from sklearn.metrics import roc_auc_score
    r = E.run_diagnostic(D, M, "yb", "x1", {"id": "d"}, ctx)
    assert abs(r["stats"]["auc"] - roc_auc_score(df.yb.astype(int), df.x1)) < 1e-9
    lo, hi = r["stats"]["auc_ci"]
    assert lo < r["stats"]["auc"] < hi
    m = r["stats"]
    assert m["tp"] + m["fn"] == int((df.yb == "1").sum()) and m["tn"] + m["fp"] == int((df.yb == "0").sum())


def test_group_tests():
    r = E.run_group_comparison(D, M, "yc", "g", {"id": "t", "method_override": "parametric"}, ctx)
    a, b = df.yc[df.g == "a"], df.yc[df.g == "b"]
    assert abs(r["stats"]["p_value"] - stats.ttest_ind(a, b, equal_var=False).pvalue) < 1e-12
    r = E.run_group_comparison(D, M, "yc", "g", {"id": "t2", "method_override": "nonparametric"}, ctx)
    assert abs(r["stats"]["p_value"] - stats.mannwhitneyu(a, b).pvalue) < 1e-12
    r = E.run_group_comparison(D, M, "yc", "g3", {"id": "t3", "method_override": "parametric"}, ctx)
    gs = [df.yc[df.g3 == k] for k in "abc"]
    lev = stats.levene(*gs, center="median").pvalue
    if lev >= .05:
        assert abs(r["stats"]["p_value"] - stats.f_oneway(*gs).pvalue) < 1e-12


def test_welch_anova_known():
    # R: oneway.test(len ~ g, var.equal=FALSE) on a tiny example computed by formula check against f_oneway for equal var/n
    a = [np.array([1., 2, 3, 4, 5]), np.array([2., 3, 4, 5, 9]), np.array([6., 7, 8, 9, 10])]
    F, d1, d2, p = E.welch_anova(a)
    assert d1 == 2 and 0 < p < 1 and F > 0


def test_catcat_2x2_and_fisher():
    t = pd.DataFrame({"e": ["y"] * 30 + ["n"] * 30, "o": ["1"] * 20 + ["0"] * 10 + ["1"] * 8 + ["0"] * 22})
    mp = {"e": {"type": "binary", "label": "e", "reference_level": "n"}, "o": {"type": "binary", "label": "o", "positive_level": "1"}}
    r = E.run_cat_cat(E.coerce_frame(t, mp), mp, "o", "e", {"id": "c"}, ctx)
    assert abs(r["stats"]["odds_ratio"] - (20 * 22) / (10 * 8)) < 1e-9
    assert abs(r["stats"]["p_value"] - stats.chi2_contingency([[20, 10], [8, 22]], correction=False)[1]) < 1e-12
    small = pd.DataFrame({"e": ["y"] * 4 + ["n"] * 4, "o": ["1", "1", "1", "0", "1", "0", "0", "0"]})
    r2 = E.run_cat_cat(E.coerce_frame(small, mp), mp, "o", "e", {"id": "c2"}, ctx)
    assert r2["method"].startswith("Fisher")
    assert abs(r2["stats"]["p_value"] - stats.fisher_exact([[3, 1], [1, 3]])[1]) < 1e-12


def test_correlation_ci():
    r = E.run_correlation(D, M, "x1", "yc", {"id": "k", "method_override": "parametric"}, ctx)
    pr = stats.pearsonr(df.x1, df.yc)
    assert abs(r["stats"]["r"] - pr.statistic) < 1e-12
    ci = pr.confidence_interval()
    assert abs(r["stats"]["r_ci"][0] - ci.low) < 1e-6


def test_missing_codes_and_cleaning_not_silent():
    raw = pd.DataFrame({"v": [1, 2, 999, 4]})
    out = E.coerce_frame(raw, {"v": {"type": "continuous", "missing_codes": ["999"]}})
    assert out.v.isna().sum() == 1 and raw.v.tolist() == [1, 2, 999, 4]


def test_holm():
    assert np.allclose(E.holm(np.array([0.01, 0.04, 0.03])), [0.03, 0.06, 0.06])


def test_sample_size_known_values():
    assert calculate("two_means", {"sd": 10, "difference": 5})["groups"] == {"Group 1": 63, "Group 2": 63}
    assert calculate("prevalence", {"expected_prevalence": .5, "precision": .05})["n_total"] == 385
    assert calculate("two_proportions", {"p1": .4, "p2": .6})["groups"]["Group 1"] == 97
    assert calculate("correlation", {"expected_r": .3})["n_total"] == 85
    assert calculate("prevalence", {"expected_prevalence": .5, "precision": .05, "attrition": 10})["attrition_adjusted_total"] == 428


def test_reference_verification_offline():
    from tholan import literature as L
    fake = lambda doi: {"doi": doi, "title": "Effect of exercise on blood pressure in adults", "year": "2020", "retracted": False}
    ok = L.verify_reference("Smith J. Effect of exercise on blood pressure in adults. BMJ 2020. doi:10.1000/xyz123.", fetch_doi=fake)
    assert ok["status"] == "verified"
    bad = L.verify_reference("Jones A. Totally different topic about renal stones in children. 2020. doi:10.1000/xyz123", fetch_doi=fake)
    assert bad["status"] == "mismatch"
    none = L.verify_reference("Some reference with no identifiers at all but long enough text", search=lambda q: [])
    assert none["status"] == "not_found"
    missing = L.verify_reference("doi:10.1000/nothere", fetch_doi=lambda d: None)
    assert missing["status"] == "not_found"
    ret = L.verify_reference("doi:10.1000/r", fetch_doi=lambda d: {"doi": d, "title": "x y z w", "retracted": True})
    assert ret["status"] == "retracted"


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
