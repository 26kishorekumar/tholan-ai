# THOLAN AI (தோழன்) — Medical Research Platform · MVP v1.0

*From an Idea to Global Scientific Impact. Your Companion in Scientific Discovery.*

A working web application built from your PRD (Section 26, "Initial MVP") plus the first pieces of Phase 2.
Everything listed under **Implemented** runs and is covered by tests. Roadmap modules appear in the sidebar
labelled with their phase and are **deliberately not faked**.

## Quick start (2 minutes)

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```
Open **http://127.0.0.1:5000**, register, and click *Create project*.
A synthetic demo file with deliberate data problems is in `sample_data/demo_cross_sectional_diabetes.csv`.

Docker: `docker compose up --build` (data persisted in a volume).

## Implemented

| PRD area | What you get |
|---|---|
| Auth & projects (§20, §23) | Registration/login (hashed passwords, login throttling), per-user project isolation, CSRF header guard |
| Research question & design (§5.3, §16) | Question + PICO form, transparent keyword-based design suggestion, **researcher confirms** design & alpha; reporting guideline named (STROBE/STARD/CONSORT…) without certifying compliance |
| Sample size (§5.5) | Prevalence, two means, two proportions, case-control, cohort, correlation, diagnostic (Buderer), survival events; shows formula + assumptions + attrition |
| Dataset upload & inspection (§6.1–6.2) | CSV/TSV/XLSX/XLS/DTA (SAV with optional `pyreadstat`); rows/cols, types, missingness, duplicates, outliers (flag only), impossible values, inconsistent coding, probable missing codes (999 etc.) |
| Variable mapping / data dictionary (§6.3) | Editable type, role (outcome/exposure/covariate), labels, units, missing codes, positive & reference levels; approval checkpoint |
| Data cleaning (§6.4) | Proposals with explanations → you choose → **new dataset version**; original upload is never modified; every operation logged |
| Analysis planner (§6.5) | Plan generated from roles/types with rationale + decision rules; you toggle/override and approve; plan goes stale automatically if data or mapping change |
| Statistical engine (§6.6–6.7) | Table 1; Welch t / Mann-Whitney / ANOVA (Welch) / Kruskal-Wallis + Holm post hoc; χ² / Fisher + OR, RR; Pearson/Spearman with CI; multivariable linear & logistic regression (VIF, residuals, EPV, Hosmer-Lemeshow, AUC); ROC/AUC (DeLong), Youden cut-off, Se/Sp/PPV/NPV/LR with Wilson CIs. Assumptions, effect sizes, CIs, p-values, missing-data handling and warnings reported for each. |
| Figures (§6.8) | Histograms, box plots, bar charts, scatter, forest plots, residual/Q-Q diagnostics, ROC, correlation heat-map (PNG, 200 dpi) |
| Reproducibility (§6.7, §22) | Each run is linked to dataset-version hash, plan version, mapping version and software versions. The **reproducible package** (ZIP) contains the engine, plan, mapping, data and `reproduce.py`, which re-computes everything and verifies all numbers match. |
| Exports (§8.7 partial) | Statistical report (DOCX, marked DRAFT until you approve), result tables (XLSX), reproducible package (ZIP) |
| Human approvals & audit (§19) | 6 checkpoints (question, design, mapping, cleaning, plan, final results), timestamped; full audit log per project |
| Literature (§7 partial) | Live PubMed search (E-utilities) with filters, abstracts, retraction flag, save to project library |
| Reference verification (§18 partial) | Paste references → each checked against Crossref/PubMed (DOI, PMID, title match, year, retraction). Unconfirmed items are reported as unverified — identifiers are never invented. |
| AI layer (§17 partial) | Provider-independent adapter (Anthropic / OpenAI via env keys). Used **only** for question-refinement text, never for statistics or references; dataset contents are never sent. Without a key an offline checklist is shown. |

## Roadmap (not implemented — shown as "Planned" in the UI)
Manuscript Studio, AI peer-review agents, journal finder/guideline extractor, submission manager, THOLAN Connect,
opportunities hub, portfolio/CV, institutional workspace, survival/mixed/meta-analysis methods, claim-level citation support,
full-text retrieval. Per PRD §25, claim-level citation verification must exist before fully-referenced manuscript generation.

## Deviations from the PRD tech stack (intentional, for a one-command install)
| PRD | This build | Migration path |
|---|---|---|
| FastAPI | Flask (same REST shape as §27) | Routes are thin wrappers around pure modules (`stats_engine`, `inspection`, `planner`, …) |
| PostgreSQL | SQLite (WAL) | Plain SQL schema in `tholan/db.py` |
| Celery + Redis | Background thread + `runs` status table (UI polls) | Swap `run_job` for a Celery task |
| Next.js/React | Dependency-free JS single-page app | API is UI-agnostic |
| S3 storage | Local `instance/files/` | Replace path helpers |

## Project layout
```
run.py                      entry point
tholan/app.py               REST API (auth, projects, datasets, mapping, cleaning, plan, analysis, exports, tools)
tholan/stats_engine.py      pure statistical engine (also shipped inside reproducible packages)
tholan/inspection.py        readers, data-quality inspection, cleaning operations
tholan/planner.py design.py sample_size.py literature.py ai.py reports.py db.py
tholan/static/              web UI (index.html, app.js, style.css)
tests/                      test_stats.py (validated against scipy/scikit-learn/closed forms), test_e2e.py (full workflow)
sample_data/                synthetic demo dataset + generator
```

## API (all under `/api`, JSON, header `X-Requested-With: tholan` on non-GET)
`POST /auth/register|login|logout`, `GET /auth/me` · `GET/POST /projects`, `GET/DELETE /projects/{id}` ·
`POST /projects/{id}/research-question|protocol|approve|inspect|analysis-plan|analyze|ai-assist` ·
`POST /projects/{id}/datasets` (multipart) · `GET/POST /projects/{id}/variable-mapping` · `POST /projects/{id}/cleaning/apply` ·
`GET/PUT /projects/{id}/analysis-plan` · `GET /projects/{id}/results|workflow|audit|exports` ·
`GET /projects/{id}/exports/report.docx|tables.xlsx|reproducible.zip` · `POST /tools/sample-size` ·
`POST /literature/search`, `POST /references/verify`, `GET/POST /projects/{id}/literature`.

## Configuration
Copy `.env.example`; see comments. Without any variables the app runs locally. Set `NCBI_API_KEY` and `THOLAN_CONTACT_EMAIL`
for polite/higher-rate PubMed access. For any shared deployment: put it behind HTTPS and set `THOLAN_HTTPS=1`.

## Tests
```bash
pip install pytest scikit-learn
pytest -q            # or: python tests/test_e2e.py
```
Statistics are validated against SciPy, scikit-learn and textbook values (e.g. sample size 63/group for SD 10, Δ 5; 385 for 50% ±5%).

## Scientific-integrity behaviour (Appendix A)
No fabricated references, data or results · no silent dataset changes (versioned, logged, approvals) · analyses blocked until the plan is
approved and current · every result traceable to data hash + plan + engine version · uncertainty and unmet assumptions are displayed ·
no multiplicity adjustment is hidden (a note states the number of tests) · AI output is labelled and never used for numbers.

## Limitations to know about
* Method selection uses Shapiro-Wilk-based rules (documented in the plan); with very large n, tests flag trivial non-normality — override the method family if justified.
* Not implemented: paired/repeated-measures tests, survival analysis, mixed models, multiple imputation, multinomial/ordinal regression, exact r×c tests.
* Logistic Hosmer-Lemeshow and ROC cut-offs are computed on the same data (optimistic) — labelled as such.
* Live literature/Crossref features need internet access (they could not be exercised against the live services in the build sandbox; parsing and verification logic is unit-tested with mocked responses).
* Local single-node deployment; not yet hardened for multi-tenant production (no email verification/password reset, no encryption at rest beyond your disk/volume encryption). Do not upload identifiable patient data unless your institutional approvals and safeguards cover it.
