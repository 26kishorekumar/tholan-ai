"""Rule-based study-design identification (transparent, keyword-driven; the researcher confirms)."""
import re

DESIGNS = {
    "cross_sectional": ("Cross-sectional / observational", "STROBE", True),
    "case_control": ("Case-control", "STROBE", True),
    "cohort": ("Cohort", "STROBE", True),
    "diagnostic": ("Diagnostic accuracy", "STARD", True),
    "rct": ("Randomized controlled trial", "CONSORT", False),
    "systematic_review": ("Systematic review / meta-analysis", "PRISMA", False),
    "case_report": ("Case report / series", "CARE", False),
    "prediction": ("Prediction model", "TRIPOD", False),
    "qualitative": ("Qualitative", "COREQ / SRQR", False),
    "animal": ("Animal experiment", "ARRIVE", False),
    "audit": ("Clinical audit", "Audit standards", False),
}
RULES = [
    ("systematic_review", r"systematic review|meta-?analysis|pooled"),
    ("rct", r"randomi[sz]ed|randomly assigned|\brct\b|placebo|clinical trial"),
    ("diagnostic", r"sensitivity|specificity|diagnostic accuracy|\broc\b|\bauc\b|index test|reference standard"),
    ("prediction", r"prediction model|prognostic model|nomogram|risk score|machine learning"),
    ("case_control", r"case-?control|cases and controls"),
    ("cohort", r"cohort|follow-?up|incidence|survival|time to event|prospective|longitudinal"),
    ("case_report", r"case report|case series"),
    ("qualitative", r"qualitative|interview|focus group|thematic"),
    ("animal", r"\bmice\b|\brats?\b|animal model|in vivo"),
    ("audit", r"clinical audit|re-?audit"),
    ("cross_sectional", r"cross-?sectional|prevalence|survey|association between|correlat|relationship between"),
]


def infer_design(title, question=""):
    text = f"{title} {question}".lower()
    hits = []
    for key, pat in RULES:
        m = re.findall(pat, text)
        if m:
            hits.append((key, sorted(set(m if isinstance(m[0], str) else [x[0] for x in m]))))
    if not hits:
        key, kw, conf = "cross_sectional", [], "low"
    else:
        key, kw = hits[0]
        conf = "high" if len(hits) == 1 else "medium"
    name, guideline, mvp = DESIGNS[key]
    return {"design": key, "design_name": name, "reporting_guideline": guideline, "confidence": conf,
            "matched_keywords": kw, "alternatives": [h[0] for h in hits[1:]],
            "supported_in_mvp": mvp,
            "notes": ("" if mvp else f"'{name}' workflows are on the roadmap (Phase 7); you can still use the descriptive "
                                     "and comparative statistics, but design-specific methods are not implemented."),
            "disclaimer": "Keyword-based suggestion only. The researcher must confirm the study design."}
