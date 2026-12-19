"use strict";
/* THOLAN AI front-end (vanilla JS, no build step). All text is inserted via textContent (no innerHTML). */
const state = { user: null, projects: [] };
const $app = document.getElementById("app");

function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return e;
}
function toast(msg, err) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.className = "show" + (err ? " error" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.className = ""), err ? 5500 : 2600);
}
async function api(method, url, body, isForm) {
  const opt = { method, headers: { "X-Requested-With": "tholan" }, credentials: "same-origin" };
  if (body !== undefined) {
    if (isForm) opt.body = body; else { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  }
  const r = await fetch(url, opt);
  let data = null; try { data = await r.json(); } catch (e) { /* non-json */ }
  if (!r.ok) {
    if (r.status === 401 && state.user) { state.user = null; route(); }
    throw new Error((data && data.error) || `Request failed (${r.status})`);
  }
  return data;
}
const act = (fn) => async (ev) => {
  const b = ev && ev.currentTarget; if (b && b.disabled !== undefined) b.disabled = true;
  try { await fn(ev); } catch (e) { toast(e.message, true); } finally { if (b && b.disabled !== undefined) b.disabled = false; }
};
function tbl(cols, rows, cls) {
  return h("div", { class: "tablewrap" }, h("table", { class: cls || "" },
    h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
}
const badge = (t, c) => h("span", { class: "badge " + (c || "") }, t);
const fmtDate = (s) => (s || "").replace("T", " ").slice(0, 16);
function field(lbl, input, hint) { return h("div", {}, h("label", {}, lbl), input, hint ? h("div", { class: "small muted" }, hint) : null); }

/* ------------------------------------------------------------------ routing */
const NAV = [
  ["#/dashboard", "Dashboard"], ["#/projects", "My Projects"], ["#/sample-size", "Sample Size Calculator"],
  ["#/literature", "Literature Search"], ["#/references", "Reference Verifier"],
];
const PLANNED = {
  "ideas": ["Research Ideas", "Phase 1 (partial)", "Idea generation, gap analysis and feasibility scoring. Today: use the AI-assisted question refinement inside a project (needs an AI provider key)."],
  "manuscript": ["Manuscript Studio", "Phase 3", "Evidence-based manuscript drafting, tables/figures, DOCX/PDF export. Requires the verified-citation engine first (Phase 2)."],
  "review": ["AI Research Review", "Phase 4", "Methodology, biostatistics, literature, clinical, editor and integrity review agents."],
  "journals": ["Journal Finder", "Phase 5", "Journal discovery, verified indexing/APC data and official author-guideline extraction."],
  "publication": ["Publication Manager", "Phase 5", "Submission packages, editorial status tracking and reviewer-comment responses."],
  "connect": ["THOLAN Connect", "Phase 6", "Researcher profiles, collaborator discovery, team workspaces and CRediT records."],
  "opportunities": ["Academic Opportunities", "Phase 6", "Verified conferences, grants and calls with official sources and deadlines."],
  "portfolio": ["Research Portfolio", "Phase 6", "ORCID/Crossref/OpenAlex-linked publication tracking and CV generator."],
  "institution": ["Institutional Workspace", "Phase 6", "Department dashboards, role-based approvals and output reports."],
};
function shell(active, content) {
  const side = h("aside", { class: "side", id: "side" },
    h("div", { class: "brand" }, "THOLAN AI", h("small", {}, "தோழன் · Your Companion in Scientific Discovery")),
    h("nav", {}, NAV.map(([href, t]) => h("a", { href, class: active === href ? "active" : "", onclick: () => document.getElementById("side").classList.remove("open") }, t)),
      h("h4", {}, "Roadmap modules"),
      Object.entries(PLANNED).map(([k, v]) => h("a", { href: "#/planned/" + k, class: active === "#/planned/" + k ? "active" : "" }, v[0], h("span", { class: "badge plan" }, v[1].split(" ")[0] + " " + (v[1].split(" ")[1] || ""))))));
  const top = h("div", { class: "top" },
    h("div", {}, h("button", { class: "secondary menu", onclick: () => document.getElementById("side").classList.toggle("open"), "aria-label": "Menu" }, "☰"), h("strong", {}, "From an Idea to Global Scientific Impact")),
    h("div", {}, h("span", { class: "muted small" }, state.user.name + " "), h("button", { class: "secondary", onclick: act(async () => { await api("POST", "/api/auth/logout", {}); state.user = null; location.hash = ""; route(); }) }, "Log out")));
  $app.replaceChildren(h("div", { class: "layout" }, side, h("div", { class: "main" }, top, h("div", { class: "content" }, content))));
}
async function route() {
  if (state.user === null && !route._checked) {
    try { state.user = (await api("GET", "/api/auth/me")).user; } catch (e) { state.user = null; }
    route._checked = true;
  }
  if (!state.user) return authView();
  const hash = location.hash || "#/dashboard";
  const parts = hash.split("/");
  try {
    if (hash.startsWith("#/project/")) return await projectView(parseInt(parts[2], 10), parts[3] || "overview");
    if (hash === "#/projects") return await projectsView();
    if (hash === "#/sample-size") return sampleSizeView();
    if (hash === "#/literature") return await literatureView();
    if (hash === "#/references") return referencesView();
    if (hash.startsWith("#/planned/")) return plannedView(parts[2]);
    return await dashboardView();
  } catch (e) { shell(hash, h("div", { class: "card err" }, e.message)); }
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ auth */
function authView() {
  let mode = "login";
  const draw = () => {
    const em = h("input", { type: "email", autocomplete: "email" }), pw = h("input", { type: "password", autocomplete: mode === "login" ? "current-password" : "new-password" });
    const nm = h("input", { autocomplete: "name" }), ins = h("input", { autocomplete: "organization" });
    const submit = act(async () => {
      const body = { email: em.value, password: pw.value };
      if (mode === "register") { body.name = nm.value; body.institution = ins.value; }
      state.user = (await api("POST", "/api/auth/" + mode, body)).user; location.hash = "#/dashboard"; route();
    });
    $app.replaceChildren(h("div", { class: "auth" },
      h("h1", {}, "THOLAN AI"), h("div", { class: "tag" }, "தோழன் · Your Companion in Scientific Discovery"),
      h("div", { class: "card" }, h("h2", {}, mode === "login" ? "Log in" : "Create your account"),
        mode === "register" ? [field("Full name", nm), field("Institution (optional)", ins)] : null,
        field("Email", em), field("Password" + (mode === "register" ? " (min 8 characters)" : ""), pw),
        h("div", { style: "margin-top:1rem" }, h("button", { onclick: submit }, mode === "login" ? "Log in" : "Create account"), " ",
          h("button", { class: "secondary", onclick: () => { mode = mode === "login" ? "register" : "login"; draw(); } }, mode === "login" ? "New here? Register" : "Have an account? Log in"))),
      h("p", { class: "muted small", style: "text-align:center" }, "Your research stays under your control: every scientific decision needs your approval.")));
    pw.addEventListener("keydown", (e) => { if (e.key === "Enter") submit({ currentTarget: null }); });
  };
  draw();
}

/* ------------------------------------------------------------------ dashboard & projects */
async function loadProjects() { state.projects = (await api("GET", "/api/projects")).projects; return state.projects; }
function newProjectForm() {
  const t = h("input", { placeholder: "e.g. Association of BMI with type 2 diabetes in adults" });
  const q = h("textarea", { placeholder: "Research question (optional now, required later)" });
  return h("div", { class: "card" }, h("h2", {}, "Start a new research project"), field("Title", t), field("Research question", q),
    h("div", { style: "margin-top:.8rem" }, h("button", { onclick: act(async () => {
      const r = await api("POST", "/api/projects", { title: t.value, research_question: q.value });
      location.hash = `#/project/${r.project.id}/overview`; }) }, "Create project")));
}
function projectCards(list) {
  if (!list.length) return h("p", { class: "muted" }, "No projects yet.");
  return h("div", { class: "grid" }, list.map((p) => h("a", { class: "card", href: `#/project/${p.id}/overview`, style: "text-decoration:none;color:inherit" },
    h("strong", {}, p.title), h("div", { class: "small muted" }, (p.design_info && p.design_info.design_name) || "Design not set", " · updated ", fmtDate(p.updated_at)),
    h("div", { class: "bar", style: "margin:.6rem 0 .2rem" }, h("div", { style: `width:${p.progress}%` })), h("div", { class: "small" }, p.progress + "% of workflow approved"))));
}
async function dashboardView() {
  const ps = await loadProjects();
  const health = await api("GET", "/api/health");
  shell("#/dashboard", [h("h1", {}, `Welcome, ${state.user.name}`),
    h("p", { class: "muted" }, "Plan, analyse and document your research with traceable, reproducible statistics. Nothing is final until you approve it."),
    h("div", { class: "grid" },
      h("div", { class: "card" }, h("div", { class: "stat" }, ps.length), "projects"),
      h("div", { class: "card" }, h("div", { class: "stat" }, ps.filter((p) => p.progress === 100).length), "fully approved workflows"),
      h("div", { class: "card" }, h("div", { class: "small muted" }, "AI assistant (optional)"), health.ai_provider === "none" ? badge("not configured", "warn") : badge(health.ai_provider, "ok"),
        h("div", { class: "small muted", style: "margin-top:.4rem" }, "Statistics never use AI; they run in the validated engine v" + health.engine))),
    newProjectForm(), h("h2", {}, "Recent projects"), projectCards(ps.slice(0, 6))]);
}
async function projectsView() { const ps = await loadProjects(); shell("#/projects", [h("h1", {}, "My Projects"), newProjectForm(), projectCards(ps)]); }
function plannedView(k) {
  const v = PLANNED[k]; if (!v) return dashboardView();
  shell("#/planned/" + k, h("div", { class: "card" }, h("h1", {}, v[0]), badge(v[1], "plan"),
    h("p", {}, v[2]), h("p", { class: "muted" }, "This module is part of the product roadmap and is intentionally not simulated here: THOLAN will not show features that do not exist.")));
}

/* ------------------------------------------------------------------ project workspace */
const TABS = [["overview", "Overview"], ["question", "Question & Design"], ["dataset", "Dataset"], ["variables", "Variables"], ["cleaning", "Cleaning"],
  ["plan", "Analysis Plan"], ["results", "Results"], ["exports", "Exports"], ["library", "Literature"], ["audit", "Audit"]];
async function projectView(pid, tab) {
  const data = await api("GET", `/api/projects/${pid}`);
  const ctx = { pid, data, p: data.project, wf: data.workflow, refresh: () => projectView(pid, tab) };
  const tabs = h("div", { class: "tabs" }, TABS.map(([k, t]) => h("a", { href: `#/project/${pid}/${k}`, class: tab === k ? "active" : "" }, t)));
  const body = h("div", {});
  shell("#/projects", [h("h1", {}, ctx.p.title), h("div", { class: "bar", style: "margin-bottom:.8rem" }, h("div", { style: `width:${ctx.wf.percent}%` })), tabs, body]);
  const views = { overview: overviewTab, question: questionTab, dataset: datasetTab, variables: variablesTab, cleaning: cleaningTab, plan: planTab, results: resultsTab, exports: exportsTab, library: libraryTab, audit: auditTab };
  try { await (views[tab] || overviewTab)(ctx, body); } catch (e) { body.append(h("div", { class: "card err" }, e.message)); }
}
const approveBtn = (ctx, kind, label, extra) => h("button", { class: "ok", onclick: act(async () => {
  const note = extra ? extra.value : ""; await api("POST", `/api/projects/${ctx.pid}/approve`, { kind, note }); toast("Approval recorded"); ctx.refresh(); }) }, label);
const isDone = (ctx, k) => ctx.wf.steps.find((s) => s.key === k);

async function overviewTab(ctx, body) {
  const next = ctx.wf.steps.find((s) => !s.done);
  body.append(h("div", { class: "card" }, h("h2", {}, "Workflow"),
    h("ul", { class: "steps" }, ctx.wf.steps.map((s, i) => h("li", {}, h("span", { class: "dot " + (s.done ? "done" : s.stale ? "stale" : "") }, s.done ? "✓" : s.stale ? "!" : i + 1), s.title, s.stale ? badge("outdated: re-approve", "warn") : null))),
    next ? h("p", { class: "muted" }, "Next: ", h("strong", {}, next.title)) : h("p", {}, badge("All checkpoints approved", "ok"))));
  body.append(h("div", { class: "card" }, h("h2", {}, "Approvals"), ctx.wf.approvals.length ?
    tbl(["Checkpoint", "By", "When (UTC)", "Note"], ctx.wf.approvals.map((a) => [a.kind.replace(/_/g, " "), a.user_name, a.created_at, a.note || ""])) : h("p", { class: "muted" }, "No approvals yet.")));
  body.append(h("div", { class: "card" }, h("button", { class: "danger", onclick: act(async () => {
    if (!confirm("Delete this project and all its data permanently?")) return; await api("DELETE", `/api/projects/${ctx.pid}`); location.hash = "#/projects"; }) }, "Delete project")));
}

async function questionTab(ctx, body) {
  const p = ctx.p, pico = p.pico || {};
  const t = h("input", { value: p.title }), q = h("textarea", { value: p.research_question, style: "min-height:110px" }), o = h("textarea", { value: p.objectives });
  const pf = {}; [["population", "Population"], ["exposure", "Exposure / intervention"], ["comparator", "Comparator"], ["outcome", "Outcome"], ["time", "Time / setting"]].forEach(([k]) => (pf[k] = h("input", { value: pico[k] || "" })));
  const info = p.design_info || {};
  const aiOut = h("pre", { class: "out", style: "display:none" });
  body.append(h("div", { class: "card" }, h("h2", {}, "Research question"), field("Title", t), field("Research question", q, "State population, exposure/intervention, comparator and outcome."), field("Objectives (primary / secondary)", o),
    h("div", { class: "row" }, field("Population", pf.population), field("Exposure / intervention", pf.exposure), field("Comparator", pf.comparator), field("Outcome", pf.outcome)),
    h("div", { style: "margin-top:.8rem;display:flex;gap:.5rem;flex-wrap:wrap" },
      h("button", { onclick: act(async () => { await api("POST", `/api/projects/${ctx.pid}/research-question`, { title: t.value, research_question: q.value, objectives: o.value, pico: Object.fromEntries(Object.entries(pf).map(([k, v]) => [k, v.value])) }); toast("Saved"); ctx.refresh(); }) }, "Save"),
      h("button", { class: "secondary", onclick: act(async () => { const r = await api("POST", `/api/projects/${ctx.pid}/ai-assist`, { research_question: q.value, objectives: o.value, pico: Object.fromEntries(Object.entries(pf).map(([k, v]) => [k, v.value])) });
        aiOut.style.display = "block"; aiOut.textContent = `[${r.provider === "none" ? "offline checklist" : "AI draft via " + r.provider + " - verify everything"}]\n\n` + r.text; }) }, "Refine with AI / checklist"),
      isDone(ctx, "research_question").done ? badge("approved", "ok") : approveBtn(ctx, "research_question", "Approve research question")),
    h("p", { class: "small muted" }, "AI assist sends only the title, question, objectives and PICO text to your configured provider, never your dataset."), aiOut));
  const designs = (await api("GET", "/api/designs")).designs;
  const sel = h("select", {}, designs.map((d) => h("option", { value: d.key }, `${d.name} (${d.guideline})${d.supported_in_mvp ? "" : " - roadmap"}`)));
  sel.value = p.design || info.design || "cross_sectional";
  const alpha = h("input", { type: "number", step: "0.005", min: "0.001", max: "0.2", value: p.alpha });
  body.append(h("div", { class: "card" }, h("h2", {}, "Study design"),
    info.design ? h("p", {}, "Suggested: ", h("strong", {}, info.design_name), " ", badge("confidence " + (info.confidence || "n/a")), info.matched_keywords && info.matched_keywords.length ? h("span", { class: "small muted" }, " (matched: " + info.matched_keywords.join(", ") + ")") : null) : h("p", { class: "muted" }, "Save the research question to get a suggestion."),
    info.notes ? h("p", { class: "caution" }, info.notes) : null, h("p", { class: "small muted" }, info.disclaimer || "You must confirm the design."),
    h("div", { class: "row" }, field("Confirmed design", sel), field("Significance level (alpha)", alpha)),
    h("div", { style: "margin-top:.8rem;display:flex;gap:.5rem;flex-wrap:wrap" },
      h("button", { onclick: act(async () => { await api("POST", `/api/projects/${ctx.pid}/protocol`, { design: sel.value, alpha: parseFloat(alpha.value) }); toast("Design set"); ctx.refresh(); }) }, "Confirm design"),
      p.design ? (isDone(ctx, "study_design").done ? badge("approved", "ok") : approveBtn(ctx, "study_design", "Approve study design")) : null)));
}

async function datasetTab(ctx, body) {
  const file = h("input", { type: "file", accept: ".csv,.tsv,.txt,.xlsx,.xls,.dta,.sav" });
  body.append(h("div", { class: "card" }, h("h2", {}, "Upload dataset"), h("p", { class: "muted small" }, "CSV, TSV, Excel (.xlsx/.xls), Stata (.dta); SPSS (.sav) needs the optional pyreadstat package. The original file is stored unchanged and never overwritten."),
    h("div", { class: "row" }, file), h("div", { style: "margin-top:.6rem" }, h("button", { onclick: act(async () => {
      if (!file.files[0]) throw new Error("Choose a file first"); const fd = new FormData(); fd.append("file", file.files[0]);
      await api("POST", `/api/projects/${ctx.pid}/datasets`, fd, true); toast("Dataset uploaded and inspected"); ctx.refresh(); }) }, "Upload & inspect"))));
  if (!ctx.data.dataset) return;
  const ds = ctx.data.dataset, [ins, pre, dsl] = await Promise.all([api("GET", `/api/projects/${ctx.pid}/inspect`), api("GET", `/api/projects/${ctx.pid}/datasets/preview?rows=15`), api("GET", `/api/projects/${ctx.pid}/datasets`)]);
  const r = ins.report;
  body.append(h("div", { class: "card" }, h("h2", {}, "Data quality report"), h("p", {}, h("strong", {}, ds.filename), " · SHA-256 ", h("code", {}, ds.sha256.slice(0, 16) + "…"), " · analysing version ", h("strong", {}, "v" + ds.version.version)),
    h("div", { class: "grid" }, h("div", {}, h("div", { class: "stat" }, r.n_rows), "rows"), h("div", {}, h("div", { class: "stat" }, r.n_cols), "columns"), h("div", {}, h("div", { class: "stat" }, r.summary.complete_rows), "complete rows"),
      h("div", {}, h("div", { class: "stat" }, r.n_duplicates), "duplicate rows"), h("div", {}, h("div", { class: "stat" }, r.summary.major_issues), "major issues")),
    h("h3", {}, "Findings"), r.issues.length ? r.issues.map((i) => h("div", { class: "issue " + i.severity }, h("strong", {}, i.column || "Dataset", ": "), i.message)) : h("p", { class: "muted" }, "No issues detected."),
    h("h3", {}, "Variables"), tbl(["Column", "Type read", "Missing", "Unique", "Examples", "Range"], r.columns.map((c) => [c.name, c.dtype, `${c.n_missing} (${c.pct_missing}%)`, c.n_unique, c.examples.join(", "), c.min !== undefined ? `${c.min} – ${c.max}` : ""]))));
  body.append(h("div", { class: "card" }, h("h2", {}, "Data preview (first 15 rows)"), tbl(pre.columns, pre.rows.map((rw) => rw.map((v) => (v === null ? "" : v))))));
  body.append(h("div", { class: "card" }, h("h2", {}, "Versions"), tbl(["Version", "Rows × cols", "Note", "SHA-256", "Created"], dsl.datasets[0].versions.map((v) => ["v" + v.version, `${v.n_rows} × ${v.n_cols}`, v.note, v.sha256.slice(0, 12) + "…", v.created_at]))));
}

async function variablesTab(ctx, body) {
  if (!ctx.data.dataset) return body.append(h("div", { class: "card" }, "Upload a dataset first."));
  const [mm, lv] = await Promise.all([api("GET", `/api/projects/${ctx.pid}/variable-mapping`), api("GET", `/api/projects/${ctx.pid}/levels`)]);
  const m = mm.mapping, rows = [], ctl = {};
  const types = ["continuous", "categorical", "binary", "date", "id", "text", "ignore"], roles = ["none", "outcome", "exposure", "covariate", "id"];
  const sel = (opts, v) => { const s = h("select", {}, opts.map((o) => h("option", { value: o }, o))); s.value = v; return s; };
  const lvlSel = (name, v) => { const s = h("select", {}, h("option", { value: "" }, "(auto)"), (lv.levels[name] || []).map((o) => h("option", { value: o }, o))); s.value = v || ""; return s; };
  for (const name of mm.order) {
    const s = m[name]; ctl[name] = { label: h("input", { value: s.label }), type: sel(types, s.type), role: sel(roles, s.role), units: h("input", { value: s.units || "", style: "width:70px" }),
      codes: h("input", { value: (s.missing_codes || []).join(","), placeholder: "e.g. 999,-99", style: "width:100px" }), pos: lvlSel(name, s.positive_level), ref: lvlSel(name, s.reference_level) };
    const c = ctl[name]; rows.push([h("code", {}, name), c.label, c.type, c.role, c.units, c.codes, c.pos, c.ref]);
  }
  const collect = () => Object.fromEntries(mm.order.map((n) => [n, { label: ctl[n].label.value, type: ctl[n].type.value, role: ctl[n].role.value, units: ctl[n].units.value,
    missing_codes: ctl[n].codes.value.split(",").map((x) => x.trim()).filter(Boolean), positive_level: ctl[n].pos.value || null, reference_level: ctl[n].ref.value || null }]));
  const save = async () => { const r = await api("POST", `/api/projects/${ctx.pid}/variable-mapping`, { mapping: collect() }); toast(r.changed ? "Mapping saved (new version)" : "No changes"); };
  body.append(h("div", { class: "card" }, h("h2", {}, "Variable mapping & data dictionary"),
    h("p", { class: "muted small" }, "Check every inferred type. Assign roles: outcome (dependent), exposure (main predictor) and covariates (adjustment). For a binary outcome choose the “event” level (positive); the reference level is the comparison group. Missing codes (e.g. 999) are treated as missing in analysis only; the stored data are not altered."),
    tbl(["Column", "Label", "Type", "Role", "Units", "Missing codes", "Positive level", "Reference level"], rows),
    h("div", { style: "margin-top:.8rem;display:flex;gap:.5rem;flex-wrap:wrap" }, h("button", { onclick: act(async () => { await save(); ctx.refresh(); }) }, "Save mapping"),
      isDone(ctx, "variable_mapping").done ? badge("approved", "ok") : h("button", { class: "ok", onclick: act(async () => { await save(); await api("POST", `/api/projects/${ctx.pid}/approve`, { kind: "variable_mapping" }); toast("Variable mapping approved"); ctx.refresh(); }) }, "Save & approve mapping"))));
}

async function cleaningTab(ctx, body) {
  if (!ctx.data.dataset) return body.append(h("div", { class: "card" }, "Upload a dataset first."));
  const [ins, dsl] = await Promise.all([api("GET", `/api/projects/${ctx.pid}/inspect`), api("GET", `/api/projects/${ctx.pid}/datasets`)]);
  const checks = ins.proposals.map((p) => ({ p, cb: h("input", { type: "checkbox", checked: true, style: "width:auto" }) }));
  body.append(h("div", { class: "card" }, h("h2", {}, "Proposed cleaning actions"), h("p", { class: "muted small" }, "Nothing changes until you apply selected actions. Applying creates a NEW dataset version; the original upload is kept and every operation is logged. Outliers are only flagged, never removed."),
    checks.length ? [tbl(["Apply", "Action", "Rows affected"], checks.map(({ p, cb }) => [cb, p.description, p.count])),
      h("div", { style: "margin-top:.8rem" }, h("button", { onclick: act(async () => { const ids = checks.filter((c) => c.cb.checked).map((c) => c.p.id);
        const r = await api("POST", `/api/projects/${ctx.pid}/cleaning/apply`, { proposal_ids: ids }); toast(`Created dataset v${r.version}`); ctx.refresh(); }) }, "Apply selected → new version"))] : h("p", {}, badge("No cleaning proposals for the current version", "ok"))));
  const hist = dsl.datasets[0].cleaning;
  if (hist.length) body.append(h("div", { class: "card" }, h("h2", {}, "Cleaning log"), tbl(["When", "Operation", "Rows affected"], hist.flatMap((c) => c.ops.map((o) => [c.created_at, o.description, o.rows_affected])))));
  const cur = ctx.data.dataset.version;
  body.append(h("div", { class: "card" }, h("h2", {}, "Approve data-cleaning decisions"), h("p", {}, "Current analysis dataset: ", h("strong", {}, "v" + cur.version), ` (${cur.n_rows} rows). Approve when you are satisfied with the cleaning decisions (including choosing to do none).`),
    isDone(ctx, "data_cleaning").done ? badge("approved for this version", "ok") : approveBtn(ctx, "data_cleaning", "Approve cleaning decisions for v" + cur.version)));
}

async function planTab(ctx, body) {
  const { plan } = await api("GET", `/api/projects/${ctx.pid}/analysis-plan`);
  const gen = h("button", { onclick: act(async () => { await api("POST", `/api/projects/${ctx.pid}/analysis-plan`); toast("Plan generated"); ctx.refresh(); }) }, plan ? "Regenerate plan" : "Generate analysis plan");
  body.append(h("div", { class: "card" }, h("h2", {}, "Statistical analysis planner"), h("p", { class: "muted small" }, "Requires approved variable mapping and cleaning. The plan lists each analysis with its decision rules; the engine applies the rules to your data and reports every assumption check. Regenerating replaces unsaved edits."), gen));
  if (!plan) return;
  const wfStep = isDone(ctx, "analysis_plan");
  const items = plan.plan.items, ctl = {};
  const rows = items.map((it) => {
    const cb = h("input", { type: "checkbox", checked: it.include !== false, style: "width:auto" });
    const ov = h("select", {}, ["auto", "parametric", "nonparametric"].map((o) => h("option", { value: o }, o))); ov.value = it.method_override || "auto";
    if (!["bivariate"].includes(it.type)) ov.disabled = true;
    ctl[it.id] = { cb, ov };
    return [cb, h("div", {}, h("strong", {}, it.title), h("div", { class: "small muted" }, it.type + " · " + (it.rationale || "")), h("div", { class: "small" }, "Rule: " + (it.decision_rule || ""))), ov];
  });
  const alpha = h("input", { type: "number", step: "0.005", value: plan.plan.alpha, style: "width:110px" });
  const save = async () => { await api("PUT", `/api/projects/${ctx.pid}/analysis-plan`, { alpha: parseFloat(alpha.value), items: items.map((it) => ({ id: it.id, include: ctl[it.id].cb.checked, method_override: ctl[it.id].ov.value })) }); };
  body.append(h("div", { class: "card" }, h("h2", {}, `Plan v${plan.version} `, badge(plan.status, plan.status === "approved" ? "ok" : "warn"), wfStep.stale ? badge("outdated", "bad") : null),
    plan.plan.notes.map((n) => h("div", { class: "caution" }, n)), h("div", { class: "row", style: "margin:.6rem 0" }, field("Alpha (two-sided)", alpha)),
    tbl(["Run", "Analysis & decision rule", "Method family"], rows),
    h("p", { class: "small muted" }, "Method family: leave on auto so tests follow the assumption checks. Forcing a family is recorded in the report and should be justified."),
    h("div", { style: "margin-top:.8rem;display:flex;gap:.5rem;flex-wrap:wrap" }, h("button", { class: "secondary", onclick: act(async () => { await save(); toast("Plan saved"); ctx.refresh(); }) }, "Save changes"),
      wfStep.done ? badge("plan approved", "ok") : h("button", { class: "ok", onclick: act(async () => { await save(); await api("POST", `/api/projects/${ctx.pid}/approve`, { kind: "analysis_plan" }); toast("Plan approved"); ctx.refresh(); }) }, "Save & approve plan"))));
}

function renderItem(ctx, runId, it) {
  const box = h("div", { class: "card result" }, h("h3", {}, it.title, " ", badge(it.type)));
  if (it.status !== "ok") { box.append(h("div", { class: "err" }, "Could not be completed: " + it.error)); return box; }
  box.append(h("div", {}, h("strong", {}, it.method), " ", h("span", { class: "muted small" }, `n = ${it.n}` + (it.n_excluded_missing ? `, ${it.n_excluded_missing} excluded (missing)` : ""))), h("div", { class: "small muted" }, it.rationale || ""));
  if (it.assumptions && it.assumptions.length) box.append(h("ul", { class: "small" }, it.assumptions.map((a) => h("li", {}, a.name + ": " + a.result + " ", a.ok ? badge("ok", "ok") : badge("check", "warn")))));
  if (it.table) box.append(tbl(it.table.columns, it.table.rows));
  if (it.posthoc) box.append(h("p", { class: "small" }, "Post hoc: " + it.posthoc.method), tbl(it.posthoc.columns, it.posthoc.rows));
  if (it.interpretation) box.append(h("div", { class: "interp" }, it.interpretation));
  (it.warnings || []).forEach((w) => box.append(h("div", { class: "caution" }, "⚠ " + w)));
  (it.figures || []).forEach((f) => box.append(h("a", { href: `/api/projects/${ctx.pid}/runs/${runId}/figures/${f}`, target: "_blank" }, h("img", { src: `/api/projects/${ctx.pid}/runs/${runId}/figures/${f}`, alt: it.title + " figure", loading: "lazy", style: "max-width:560px" }))));
  return box;
}
async function resultsTab(ctx, body) {
  const planStep = isDone(ctx, "analysis_plan");
  const runBtn = h("button", { disabled: !planStep.done, onclick: act(async () => { await api("POST", `/api/projects/${ctx.pid}/analyze`); toast("Analysis started"); ctx.refresh(); }) }, "Run approved analysis plan");
  body.append(h("div", { class: "card" }, h("h2", {}, "Statistical engine"), h("p", { class: "muted small" }, "All numbers come from validated scipy/numpy code and can be re-run independently from the reproducible package."),
    runBtn, planStep.done ? null : h("p", { class: "caution" }, "Approve a current analysis plan first.")));
  const r = await api("GET", `/api/projects/${ctx.pid}/results`);
  if (!r.run) return;
  if (r.run.status === "queued" || r.run.status === "running") {
    body.append(h("div", { class: "card" }, h("strong", {}, "Analysis " + r.run.status + "…")));
    setTimeout(() => { if (location.hash.includes("/results")) ctx.refresh(); }, 1500); return;
  }
  if (r.run.status === "failed") return body.append(h("div", { class: "card err" }, "Run failed: " + r.run.error));
  const res = r.results;
  const note = h("input", { placeholder: "Optional note (e.g. results checked against source data)" });
  body.append(h("div", { class: "card" }, h("h2", {}, `Run #${r.run.id}`, " ", r.approved ? badge("results approved", "ok") : badge("awaiting your review", "warn")),
    h("div", { class: "small muted" }, `Completed ${r.run.finished_at} UTC · plan v${r.plan.version} · engine ${res.environment.engine_version} · scipy ${res.environment.scipy} · ${res.n_rows} rows`),
    res.notes.map((n) => h("div", { class: "caution" }, n)),
    r.approved ? null : h("div", { class: "row", style: "margin-top:.6rem" }, note, approveBtn(ctx, "final_results", "I have reviewed these results - approve", note))));
  res.items.forEach((it) => body.append(renderItem(ctx, r.run.id, it)));
}

async function exportsTab(ctx, body) {
  const r = await api("GET", `/api/projects/${ctx.pid}/exports`);
  body.append(h("div", { class: "card" }, h("h2", {}, "Downloads"), r.available ? [h("ul", {}, r.files.map((f) => h("li", {}, h("a", { href: f.url }, f.name)))),
    h("p", { class: "small muted" }, "Reports are marked DRAFT until you approve the final results. The reproducible package contains the engine, plan, mapping, dataset version and a script that re-computes and verifies every number.")] : h("p", { class: "muted" }, "Run the analysis first.")));
}

async function libraryTab(ctx, body) {
  const r = await api("GET", `/api/projects/${ctx.pid}/literature`);
  body.append(h("div", { class: "card" }, h("h2", {}, "Project literature library"), h("p", { class: "small" }, h("a", { href: "#/literature" }, "Search PubMed"), " and save articles to this project."),
    r.items.length ? r.items.map((a) => litCard(a, h("button", { class: "danger", onclick: act(async () => { await api("DELETE", `/api/projects/${ctx.pid}/literature/${a.id}`); ctx.refresh(); }) }, "Remove"))) : h("p", { class: "muted" }, "Nothing saved yet.")));
}
async function auditTab(ctx, body) {
  const r = await api("GET", `/api/projects/${ctx.pid}/audit`);
  body.append(h("div", { class: "card" }, h("h2", {}, "Audit trail"), tbl(["When (UTC)", "User", "Action", "Detail"], r.audit.map((a) => [a.created_at, a.user, a.action.replace(/_/g, " "), JSON.stringify(a.detail).slice(0, 160)]))));
}

/* ------------------------------------------------------------------ tools */
const SS = {
  prevalence: ["Prevalence / single proportion (cross-sectional)", [["expected_prevalence", "Expected prevalence (0–1)", 0.5], ["precision", "Absolute precision d (0–1)", 0.05], ["population", "Population size N (optional)", ""]], false],
  two_means: ["Compare two means", [["sd", "Common standard deviation", 10], ["difference", "Mean difference to detect", 5], ["ratio", "Allocation ratio n2/n1", 1]], true],
  two_proportions: ["Compare two proportions", [["p1", "Proportion group 1", 0.4], ["p2", "Proportion group 2", 0.6], ["ratio", "Allocation ratio n2/n1", 1]], true],
  case_control: ["Case-control (odds ratio)", [["exposure_controls", "Exposure prevalence in controls", 0.2], ["odds_ratio", "Odds ratio to detect", 2], ["ratio", "Controls per case", 1]], true],
  cohort: ["Cohort (risk ratio)", [["risk_unexposed", "Risk in unexposed", 0.1], ["risk_ratio", "Risk ratio to detect", 2], ["ratio", "Unexposed per exposed", 1]], true],
  correlation: ["Correlation coefficient", [["expected_r", "Expected r", 0.3]], true],
  diagnostic: ["Diagnostic accuracy (Buderer)", [["sensitivity", "Expected sensitivity", 0.9], ["specificity", "Expected specificity", 0.85], ["prevalence", "Disease prevalence", 0.2], ["precision", "Precision d", 0.07]], false],
  survival: ["Survival (Schoenfeld, events)", [["hazard_ratio", "Hazard ratio to detect", 0.7], ["ratio", "Allocation ratio", 1]], true],
};
function sampleSizeView() {
  const method = h("select", {}, Object.entries(SS).map(([k, v]) => h("option", { value: k }, v[0])));
  const box = h("div", {}), out = h("div", {});
  const alpha = h("input", { type: "number", step: "0.005", value: 0.05 }), power = h("input", { type: "number", step: "0.01", value: 0.8 }), attr = h("input", { type: "number", step: "1", value: 10 });
  let inputs = {};
  const draw = () => { const [, fields, usesPower] = SS[method.value]; inputs = {};
    box.replaceChildren(h("div", { class: "row" }, fields.map(([k, l, d]) => { inputs[k] = h("input", { type: "number", step: "any", value: d }); return field(l, inputs[k]); }),
      field("Alpha (two-sided)", alpha), usesPower ? field("Power", power) : null, field("Attrition / non-response (%)", attr))); };
  method.addEventListener("change", draw); draw();
  shell("#/sample-size", [h("h1", {}, "Sample Size Calculator"), h("div", { class: "card" }, field("Study type", method), box,
    h("div", { style: "margin-top:.8rem" }, h("button", { onclick: act(async () => {
      const params = { alpha: parseFloat(alpha.value), attrition: parseFloat(attr.value) || 0 }; if (SS[method.value][2]) params.power = parseFloat(power.value);
      for (const [k, el] of Object.entries(inputs)) if (el.value !== "") params[k] = parseFloat(el.value);
      const r = await api("POST", "/api/tools/sample-size", { method: method.value, params });
      out.replaceChildren(h("div", { class: "card" }, h("h2", {}, r.n_total != null ? `Required sample size: ${r.attrition_adjusted_total}` : `Required events: ${r.required_events}`),
        r.n_total != null ? h("p", {}, `Before attrition: ${r.n_total}. After ${params.attrition}% attrition allowance: ${r.attrition_adjusted_total}.`) : null, r.note ? h("p", { class: "caution" }, r.note) : null,
        tbl(["Group", "n"], Object.entries(r.attrition_adjusted_groups || r.groups).map(([g, n]) => [g, n])), h("h3", {}, "Formula"), h("p", {}, r.formula),
        h("h3", {}, "Assumptions (report these)"), tbl(["Parameter", "Value"], Object.entries(r.assumptions).map(([k, v]) => [k, v])))); }) }, "Calculate"))), out]);
}

function litCard(a, action) {
  return h("div", { class: "card" }, h("strong", {}, a.title), h("div", { class: "small muted" }, [a.authors, a.journal, a.year].filter(Boolean).join(" · ")),
    h("div", { class: "small" }, a.pmid ? "PMID " + a.pmid + "  " : "", a.doi ? "DOI " + a.doi : ""), a.retracted ? badge("flagged retracted", "bad") : null,
    a.abstract ? h("details", {}, h("summary", {}, "Abstract"), h("p", { class: "small" }, a.abstract)) : null,
    h("div", { style: "margin-top:.4rem;display:flex;gap:.5rem;flex-wrap:wrap" }, a.pmid ? h("a", { class: "btn secondary", style: "color:var(--brand);background:#fff", href: `https://pubmed.ncbi.nlm.nih.gov/${a.pmid}/`, target: "_blank", rel: "noopener" }, "Open in PubMed") : null, action));
}
async function literatureView() {
  const ps = await loadProjects();
  const q = h("input", { placeholder: "e.g. intercondylar notch width sex determination MRI" }), typ = h("select", {}, [["", "Any article type"], ["rct", "Randomised trials"], ["systematic_review", "Systematic reviews"], ["review", "Reviews"], ["guideline", "Guidelines"]].map(([v, t]) => h("option", { value: v }, t)));
  const y1 = h("input", { type: "number", placeholder: "From year" }), y2 = h("input", { type: "number", placeholder: "To year" });
  const proj = h("select", {}, ps.map((p) => h("option", { value: p.id }, p.title))), out = h("div", {});
  const search = act(async () => {
    out.replaceChildren(h("p", { class: "muted" }, "Searching PubMed…"));
    const r = await api("POST", "/api/literature/search", { query: q.value, article_type: typ.value || null, year_from: y1.value || null, year_to: y2.value || null, retmax: 20 });
    out.replaceChildren(h("p", { class: "muted small" }, `${r.count} records found; showing ${r.results.length}. PubMed indexing is not proof of quality. Search translated as: ${r.query_translation}`),
      r.results.map((a) => litCard(a, ps.length ? h("button", { onclick: act(async () => { await api("POST", `/api/projects/${proj.value}/literature`, a); toast("Saved to project"); }) }, "Save to project") : null)));
  });
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") search({ currentTarget: null }); });
  shell("#/literature", [h("h1", {}, "Literature Search (PubMed)"), h("div", { class: "card" }, field("Query", q), h("div", { class: "row" }, field("Type", typ), field("From", y1), field("To", y2), ps.length ? field("Save results to project", proj) : null),
    h("div", { style: "margin-top:.8rem" }, h("button", { onclick: search }, "Search")), h("p", { class: "small muted" }, "Live search of NCBI PubMed (requires internet). Abstracts only; full text is not retrieved.")), out]);
}
function referencesView() {
  const ta = h("textarea", { style: "min-height:180px", placeholder: "Paste references, one per line. DOIs / PMIDs give the most reliable verification." }), out = h("div", {});
  const colors = { verified: "ok", identifier_exists: "warn", matched_by_title: "warn", mismatch: "bad", retracted: "bad", not_found: "bad", error: "bad", unverified: "warn" };
  shell("#/references", [h("h1", {}, "Reference Verifier"), h("div", { class: "card" }, h("p", { class: "muted small" }, "Checks each reference against Crossref and PubMed. THOLAN never invents DOIs or PMIDs: anything it cannot confirm is reported as unverified. Claim-level citation support still needs your reading of the paper."),
    ta, h("div", { style: "margin-top:.8rem" }, h("button", { onclick: act(async () => { out.replaceChildren(h("p", { class: "muted" }, "Verifying…"));
      const r = await api("POST", "/api/references/verify", { references: ta.value });
      out.replaceChildren(...r.results.map((x) => h("div", { class: "card" }, badge(x.status.replace(/_/g, " "), colors[x.status]), " ", h("span", { class: "small" }, x.input), x.record ? h("div", { class: "small muted" }, "Official record: " + [x.record.title, x.record.journal, x.record.year].filter(Boolean).join(" · ")) : null,
        x.checks.map((c) => h("div", { class: "small" }, "• " + c))))); }) }, "Verify references"))), out]);
}

route();
