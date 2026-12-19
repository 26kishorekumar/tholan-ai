"""Sample-size calculators (closed-form formulas; assumptions are echoed back so they can be reported)."""
import math

from scipy.stats import norm


def _z(a):
    return float(norm.ppf(a))


def _ceil(x):
    return int(math.ceil(x - 1e-9))


def _req(p, key, lo=None, hi=None, lo_incl=False, hi_incl=False):
    if key not in p or p[key] in (None, ""):
        raise ValueError(f"Missing parameter '{key}'")
    v = float(p[key])
    if lo is not None and (v < lo if lo_incl else v <= lo):
        raise ValueError(f"'{key}' must be {'>=' if lo_incl else '>'} {lo}")
    if hi is not None and (v > hi if hi_incl else v >= hi):
        raise ValueError(f"'{key}' must be {'<=' if hi_incl else '<'} {hi}")
    return v


def calculate(method, p):
    alpha = _req(p, "alpha", 0, 1) if "alpha" in p else 0.05
    power = _req(p, "power", 0, 1) if "power" in p else 0.80
    attr = float(p.get("attrition", 0) or 0)
    if not 0 <= attr < 100:
        raise ValueError("'attrition' (%) must be between 0 and 100")
    za, zb = _z(1 - alpha / 2), _z(power)
    a = {"alpha (two-sided)": alpha, "confidence level": f"{(1 - alpha) * 100:g}%"}
    out = {"method": method, "assumptions": a}
    k = float(p.get("ratio", 1) or 1)
    if k <= 0:
        raise ValueError("'ratio' must be > 0")

    if method == "prevalence":
        pr, d = _req(p, "expected_prevalence", 0, 1), _req(p, "precision", 0, 1)
        n = za ** 2 * pr * (1 - pr) / d ** 2
        formula = "n = Z^2 * P(1-P) / d^2"
        a.update({"expected prevalence": pr, "absolute precision (d)": d})
        if p.get("population"):
            N = _req(p, "population", 0)
            n = n / (1 + (n - 1) / N)
            formula += " with finite-population correction n/(1+(n-1)/N)"
            a["population size (N)"] = N
        total = _ceil(n)
        out.update(n_total=total, groups={"Total": total})
    elif method == "two_means":
        sd, delta = _req(p, "sd", 0), _req(p, "difference", 0)
        n1 = (1 + 1 / k) * sd ** 2 * (za + zb) ** 2 / delta ** 2
        formula = "n1 = (1+1/k) * SD^2 * (Z_a/2 + Z_b)^2 / delta^2 ; n2 = k*n1"
        a.update({"power": power, "common SD": sd, "mean difference (delta)": delta, "allocation ratio n2/n1": k})
        g1, g2 = _ceil(n1), _ceil(k * n1)
        out.update(n_total=g1 + g2, groups={"Group 1": g1, "Group 2": g2})
    elif method == "two_proportions":
        p1, p2 = _req(p, "p1", 0, 1), _req(p, "p2", 0, 1)
        if p1 == p2:
            raise ValueError("p1 and p2 must differ")
        pb = (p1 + k * p2) / (1 + k)
        n1 = (za * math.sqrt((1 + 1 / k) * pb * (1 - pb)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2) / k)) ** 2 / (p1 - p2) ** 2
        formula = "n1 = [Z_a/2*sqrt((1+1/k)*pbar*qbar) + Z_b*sqrt(p1q1 + p2q2/k)]^2 / (p1-p2)^2"
        a.update({"power": power, "proportion group 1": p1, "proportion group 2": p2, "allocation ratio n2/n1": k})
        g1, g2 = _ceil(n1), _ceil(k * n1)
        out.update(n_total=g1 + g2, groups={"Group 1": g1, "Group 2": g2})
    elif method in ("case_control", "cohort"):
        if method == "case_control":
            p0, orr = _req(p, "exposure_controls", 0, 1), _req(p, "odds_ratio", 0)
            p1 = orr * p0 / (1 + p0 * (orr - 1))
            labels = ("Cases", "Controls")
            a.update({"exposure prevalence in controls": p0, "odds ratio to detect": orr, "controls per case": k})
            note = f"implied exposure in cases = {p1:.4f}"
        else:
            p0, rr = _req(p, "risk_unexposed", 0, 1), _req(p, "risk_ratio", 0)
            p1 = rr * p0
            if p1 >= 1:
                raise ValueError("risk_unexposed x risk_ratio must be < 1")
            labels = ("Exposed", "Unexposed")
            a.update({"risk in unexposed": p0, "risk ratio to detect": rr, "unexposed per exposed": k})
            note = f"implied risk in exposed = {p1:.4f}"
        if abs(p1 - p0) < 1e-12:
            raise ValueError("The effect size implies no difference")
        pb = (p1 + k * p0) / (1 + k)
        n1 = (za * math.sqrt((1 + 1 / k) * pb * (1 - pb)) + zb * math.sqrt(p1 * (1 - p1) + p0 * (1 - p0) / k)) ** 2 / (p1 - p0) ** 2
        formula = "Two-proportion formula (Fleiss) with " + note
        a["power"] = power
        g1, g2 = _ceil(n1), _ceil(k * n1)
        out.update(n_total=g1 + g2, groups={labels[0]: g1, labels[1]: g2})
    elif method == "correlation":
        r = _req(p, "expected_r", -1, 1)
        if r == 0:
            raise ValueError("expected_r must be non-zero")
        c = 0.5 * math.log((1 + r) / (1 - r))
        n = ((za + zb) / abs(c)) ** 2 + 3
        formula = "n = ((Z_a/2 + Z_b) / C)^2 + 3, C = 0.5*ln((1+r)/(1-r))"
        a.update({"power": power, "expected correlation (r)": r})
        out.update(n_total=_ceil(n), groups={"Total": _ceil(n)})
    elif method == "diagnostic":
        se_, sp_ = _req(p, "sensitivity", 0, 1), _req(p, "specificity", 0, 1)
        prev, d = _req(p, "prevalence", 0, 1), _req(p, "precision", 0, 1)
        n_se = za ** 2 * se_ * (1 - se_) / d ** 2 / prev
        n_sp = za ** 2 * sp_ * (1 - sp_) / d ** 2 / (1 - prev)
        formula = "Buderer: n = Z^2*Se(1-Se)/(d^2*Prev) for sensitivity; Z^2*Sp(1-Sp)/(d^2*(1-Prev)) for specificity; larger is used"
        a.update({"expected sensitivity": se_, "expected specificity": sp_, "disease prevalence": prev, "precision (d)": d})
        n = max(n_se, n_sp)
        out.update(n_total=_ceil(n), groups={"Total (for sensitivity)": _ceil(n_se), "Total (for specificity)": _ceil(n_sp)})
        out["n_total"] = _ceil(n)
    elif method == "survival":
        hr = _req(p, "hazard_ratio", 0)
        if hr == 1:
            raise ValueError("hazard_ratio must differ from 1")
        events = (za + zb) ** 2 * (1 + k) ** 2 / (k * math.log(hr) ** 2)
        formula = "Schoenfeld: events = (Z_a/2+Z_b)^2 (1+k)^2 / (k * ln(HR)^2)"
        a.update({"power": power, "hazard ratio": hr, "allocation ratio": k})
        e = _ceil(events)
        out.update(n_total=None, required_events=e, groups={"Required events": e})
        out["note"] = "This is the number of EVENTS required; convert to participants using the expected event rate."
        out.update(formula=formula, attrition_adjusted_total=None)
        return out
    else:
        raise ValueError(f"Unknown method '{method}'")
    out["formula"] = formula
    if attr:
        a["attrition allowance (%)"] = attr
        out["attrition_adjusted_total"] = _ceil(out["n_total"] / (1 - attr / 100))
        out["attrition_adjusted_groups"] = {g: _ceil(v / (1 - attr / 100)) for g, v in out["groups"].items()}
    else:
        out["attrition_adjusted_total"] = out["n_total"]
    return out
