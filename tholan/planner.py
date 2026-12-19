"""Statistical analysis planner: proposes an analysis plan from the approved mapping + design.
The plan lists WHAT will be run and the decision rules; the engine applies the rules to the data."""


def _t(mapping, v):
    t = mapping[v]["type"]
    return "categorical" if t == "binary" else t


def generate_plan(mapping, design, alpha=0.05):
    use = {k: v for k, v in mapping.items() if v["type"] not in ("id", "ignore", "text", "date")}
    outcomes = [k for k, v in use.items() if v["role"] == "outcome"]
    exposures = [k for k, v in use.items() if v["role"] == "exposure"]
    covariates = [k for k, v in use.items() if v["role"] == "covariate"]
    notes, items, n = [], [], 0

    def nid():
        nonlocal n
        n += 1
        return f"a{n}"

    allvars = [k for k, v in use.items() if v["role"] in ("outcome", "exposure", "covariate", "none")]
    group = next((e for e in exposures if _t(mapping, e) == "categorical"
                  and 2 <= 6), None)
    if not outcomes:
        notes.append("No outcome variable is defined; only descriptive statistics are planned. "
                     "Assign roles in the variable mapping to unlock comparative analyses.")
    items.append({"id": nid(), "type": "descriptive", "include": True, "title": "Table 1 - Sample characteristics",
                  "variables": allvars, "group": group,
                  "rationale": "Describe all analysed variables" + (f", stratified by {group}." if group else "."),
                  "decision_rule": "Mean (SD) if Shapiro-Wilk p >= alpha, otherwise median [IQR]; categorical as n (%)."})
    cont_vars = [k for k in allvars if _t(mapping, k) == "continuous"]
    if len(cont_vars) >= 3:
        items.append({"id": nid(), "type": "correlation_matrix", "include": False, "title": "Exploratory correlation matrix",
                      "variables": cont_vars, "rationale": "Optional exploratory screening of continuous variables.",
                      "decision_rule": "Spearman correlation (pairwise complete)."})
    is_diag = design == "diagnostic"
    for o in outcomes:
        to = _t(mapping, o)
        for p in exposures + covariates:
            if p == o:
                continue
            tp = _t(mapping, p)
            if is_diag and to == "categorical" and p in exposures and mapping[p]["type"] in ("continuous", "binary"):
                items.append({"id": nid(), "type": "diagnostic", "include": True, "outcome": o, "predictor": p,
                              "title": f"Diagnostic accuracy of {mapping[p]['label']} for {mapping[o]['label']}",
                              "rationale": "Diagnostic accuracy design: index test versus reference standard.",
                              "decision_rule": "ROC/AUC (DeLong CI) for continuous test; 2x2 metrics for binary test."})
            items.append({"id": nid(), "type": "bivariate", "include": True, "outcome": o, "predictor": p,
                          "title": f"{mapping[o]['label']} by {mapping[p]['label']}",
                          "rationale": f"Unadjusted association between {mapping[o]['label']} ({to}) and "
                                       f"{mapping[p]['label']} ({tp}).",
                          "decision_rule": _bi_rule(to, tp)})
        preds = [p for p in exposures + covariates if p != o]
        if len(preds) >= 2 and to in ("continuous", "categorical"):
            if to == "categorical" and mapping[o]["type"] != "binary":
                lv_note = " (requires exactly two observed levels)"
            else:
                lv_note = ""
            items.append({"id": nid(), "type": "regression", "include": True, "outcome": o, "predictors": preds,
                          "title": f"Multivariable {'logistic' if to == 'categorical' else 'linear'} model for {mapping[o]['label']}",
                          "rationale": "Adjusted associations controlling for the other listed variables" + lv_note + ".",
                          "decision_rule": ("Logistic regression (ML), OR with 95% CI, EPV and calibration checks."
                                            if to == "categorical" else
                                            "OLS regression, 95% CI, residual normality and VIF checks.")})
    if len(outcomes) and not exposures and not covariates:
        notes.append("Outcome(s) defined but no exposure/covariate variables: assign at least one exposure.")
    notes.append("p-values are unadjusted for multiplicity. Method choices follow the stated decision rules; "
                 "tests are never selected to achieve significance.")
    return {"alpha": alpha, "design": design, "items": items, "notes": notes}


def _bi_rule(to, tp):
    if to == "continuous" and tp == "categorical":
        return ("2 groups: Welch t-test if Shapiro-Wilk p >= alpha in every group, else Mann-Whitney U. "
                ">=3 groups: ANOVA (Welch if Levene p < alpha) or Kruskal-Wallis; Holm-adjusted post hoc if significant.")
    if to == "categorical" and tp == "continuous":
        return "Same as above, comparing the continuous variable across outcome groups."
    if to == "categorical" and tp == "categorical":
        return "Chi-square test if all expected counts >= 5; Fisher's exact test for 2x2 tables otherwise. OR/RR for 2x2."
    return "Pearson correlation if both variables pass Shapiro-Wilk, otherwise Spearman; Fisher-z CI."
