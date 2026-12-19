"""Exports: DOCX statistical report, XLSX tables, and a reproducible-code package."""
import io
import json
import os
import re
import zipfile
from datetime import datetime, timezone

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

HERE = os.path.dirname(os.path.abspath(__file__))


def _table(doc, columns, rows):
    t = doc.add_table(rows=1, cols=len(columns))
    t.style = "Light Grid Accent 1"
    for i, c in enumerate(columns):
        cell = t.rows[0].cells[i]
        cell.text = str(c)
        for p in cell.paragraphs:
            for r in p.runs:
                r.font.bold = True
                r.font.size = Pt(9)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = str(v)
            for p in cells[i].paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9)
    doc.add_paragraph()


def build_docx(ctx):
    """ctx: project, user, dataset, version, plan, run, results, approvals, mapping, figures_dir"""
    pr, res = ctx["project"], ctx["results"]
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(11)
    h = doc.add_heading("THOLAN AI - Statistical Analysis Report", 0)
    h.alignment = WD_ALIGN_PARAGRAPH.LEFT
    doc.add_paragraph(f"Project: {pr['title']}")
    doc.add_paragraph(f"Prepared by: {ctx['user']['name']} ({ctx['user']['institution'] or 'no institution given'})")
    doc.add_paragraph(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    final = [a for a in ctx["approvals"] if a["kind"] == "final_results"]
    p = doc.add_paragraph()
    if final and final[-1]["ref"].get("run_id") == ctx["run"]["id"]:
        r = p.add_run(f"Status: results approved by the researcher on {final[-1]['created_at']} (UTC).")
        r.font.color.rgb = RGBColor(0x1b, 0x7f, 0x3b)
    else:
        r = p.add_run("Status: DRAFT - results have NOT yet been approved by the researcher. "
                      "Do not report these numbers before reviewing them.")
        r.font.color.rgb = RGBColor(0xb4, 0x23, 0x18)
        r.font.bold = True

    doc.add_heading("1. Research question and design", 1)
    doc.add_paragraph(pr["research_question"] or "(not provided)")
    di = pr.get("design_info") or {}
    doc.add_paragraph(f"Study design (researcher-confirmed): {di.get('design_name', pr['design'] or 'not set')}. "
                      f"Applicable reporting guideline: {di.get('reporting_guideline', 'n/a')} "
                      "(guideline checking is not a certification of compliance).")
    if pr.get("objectives"):
        doc.add_paragraph("Objectives: " + pr["objectives"])

    doc.add_heading("2. Data and statistical methods", 1)
    ds, ver = ctx["dataset"], ctx["version"]
    doc.add_paragraph(f"Dataset: {ds['filename']} (original SHA-256 {ds['sha256'][:16]}...). Analysed version v{ver['version']} "
                      f"({ver['n_rows']} rows x {ver['n_cols']} columns; SHA-256 {ver['sha256'][:16]}...). "
                      "The original upload is preserved unchanged; all cleaning operations are logged.")
    if ctx.get("cleaning"):
        for c in ctx["cleaning"]:
            for op in c["ops"]:
                doc.add_paragraph(f"Cleaning: {op['description']} (rows affected: {op['rows_affected']})", style="List Bullet")
    doc.add_paragraph(f"Significance level alpha = {res['alpha']} (two-sided). Analyses were run with validated numerical "
                      f"libraries (engine v{res['environment']['engine_version']}, Python {res['environment']['python']}, "
                      f"scipy {res['environment']['scipy']}, pandas {res['environment']['pandas']}). "
                      "No language model performed any calculation.")
    for n in res.get("notes", []):
        doc.add_paragraph(n)

    doc.add_heading("3. Results", 1)
    figdir = ctx["figures_dir"]
    for i, it in enumerate(res["items"], 1):
        doc.add_heading(f"3.{i} {it['title']}", 2)
        if it["status"] != "ok":
            doc.add_paragraph(f"This analysis could not be completed: {it.get('error')}")
            continue
        doc.add_paragraph(f"Method: {it['method']}. {it.get('rationale', '')}")
        doc.add_paragraph(f"Observations analysed: {it['n']}" + (f" ({it['n_excluded_missing']} excluded for missing data)"
                                                              if it.get("n_excluded_missing") else ""))
        if it.get("assumptions"):
            for a in it["assumptions"]:
                doc.add_paragraph(f"{a['name']}: {a['result']}" + ("" if a["ok"] else "  [assumption not met / caution]"),
                                  style="List Bullet")
        if it.get("table"):
            _table(doc, it["table"]["columns"], it["table"]["rows"])
        if it.get("posthoc"):
            doc.add_paragraph("Post hoc: " + it["posthoc"]["method"])
            _table(doc, it["posthoc"]["columns"], it["posthoc"]["rows"])
        if it.get("interpretation"):
            doc.add_paragraph(it["interpretation"])
        for w in it.get("warnings", []):
            pw = doc.add_paragraph()
            rr = pw.add_run("Caution: " + w)
            rr.italic = True
        for f in it.get("figures", []):
            path = os.path.join(figdir, f)
            if os.path.exists(path):
                doc.add_picture(path, width=Inches(5.8))
                doc.add_paragraph(f"Figure: {f} (generated from analysis item {it['id']})").runs[0].italic = True

    doc.add_heading("4. Provenance and approvals", 1)
    doc.add_paragraph(f"Run #{ctx['run']['id']}, plan version {ctx['plan']['version']}, mapping version {ctx['run']['mapping_version']}.")
    if ctx["approvals"]:
        _table(doc, ["Checkpoint", "Approved at (UTC)", "Note"],
               [[a["kind"].replace("_", " "), a["created_at"], a["note"] or ""] for a in ctx["approvals"]])
    doc.add_paragraph("Statistical output must be reviewed and interpreted by the researcher. This report is not peer review.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _sheetname(s, used):
    s = re.sub(r"[\[\]\*\?/\\:]", "-", s)[:28] or "Sheet"
    base, k = s, 1
    while s in used:
        k += 1
        s = f"{base[:25]}_{k}"
    used.add(s)
    return s


def build_xlsx(ctx):
    wb = Workbook()
    ws = wb.active
    ws.title = "Provenance"
    prov = [("Project", ctx["project"]["title"]), ("Dataset", ctx["dataset"]["filename"]),
            ("Analysed version", ctx["version"]["version"]), ("Dataset SHA-256", ctx["version"]["sha256"]),
            ("Run", ctx["run"]["id"]), ("Plan version", ctx["plan"]["version"]),
            ("Engine", json.dumps(ctx["results"]["environment"]))]
    for r in prov:
        ws.append(list(r))
    used = {"Provenance"}
    hdr_fill = PatternFill("solid", fgColor="1F6F8B")
    for it in ctx["results"]["items"]:
        blocks = []
        if it.get("table"):
            blocks.append(it["table"])
        if it.get("posthoc"):
            blocks.append({"columns": it["posthoc"]["columns"], "rows": it["posthoc"]["rows"]})
        if not blocks:
            continue
        w = wb.create_sheet(_sheetname(it["title"], used))
        w.append([it["title"]])
        w["A1"].font = Font(bold=True, size=12)
        w.append([it.get("method", "")])
        for b in blocks:
            w.append([])
            w.append(b["columns"])
            for c in w[w.max_row]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = hdr_fill
                c.alignment = Alignment(wrap_text=True)
            for row in b["rows"]:
                w.append(row)
        for col in w.columns:
            w.column_dimensions[col[0].column_letter].width = min(48, max(12, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


REPRODUCE_PY = '''"""Re-run the approved THOLAN analysis independently and verify it matches the stored results.
Requires: python>=3.10, pandas, numpy, scipy, matplotlib      Usage: python reproduce.py"""
import json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tholan_stats_engine as eng

here = os.path.dirname(os.path.abspath(__file__))
mapping = json.load(open(os.path.join(here, "mapping.json")))
plan = json.load(open(os.path.join(here, "plan.json")))
stored = json.load(open(os.path.join(here, "results.json")))
df = eng.load_frame(os.path.join(here, "data.csv"), mapping)
new = eng.run_plan(df, mapping, plan, os.path.join(here, "reproduced_output"))
json.dump(new, open(os.path.join(here, "reproduced_results.json"), "w"), indent=1)


def leaves(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("environment", "figures"):
                continue
            yield from leaves(v, f"{p}/{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from leaves(v, f"{p}[{i}]")
    else:
        yield p, o


a, b = dict(leaves(stored)), dict(leaves(new))
bad = []
for k in set(a) | set(b):
    x, y = a.get(k), b.get(k)
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
        if not math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12):
            bad.append((k, x, y))
    elif x != y:
        bad.append((k, x, y))
print(f"Compared {len(a)} values from {len(stored['items'])} analyses.")
if bad:
    print(f"MISMATCH in {len(bad)} value(s):")
    for k, x, y in bad[:20]:
        print("  ", k, x, y)
    sys.exit(1)
print("REPRODUCED: all numerical results match the stored THOLAN results.")
'''


def build_repro_zip(ctx):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        with open(os.path.join(HERE, "stats_engine.py"), "rb") as f:
            z.writestr("tholan_stats_engine.py", f.read())
        z.writestr("reproduce.py", REPRODUCE_PY)
        z.writestr("plan.json", json.dumps(ctx["plan"]["plan"], indent=1))
        z.writestr("mapping.json", json.dumps(ctx["mapping"], indent=1))
        z.writestr("results.json", json.dumps(ctx["results"], indent=1))
        with open(ctx["version"]["path"], "rb") as f:
            z.writestr("data.csv", f.read())
        z.writestr("requirements.txt", "pandas\nnumpy\nscipy\nmatplotlib\n")
        z.writestr("README.txt",
                   "THOLAN reproducible package\n===========================\n"
                   f"Project: {ctx['project']['title']}\nDataset version SHA-256: {ctx['version']['sha256']}\n\n"
                   "Run:  pip install -r requirements.txt && python reproduce.py\n"
                   "The script re-executes the approved analysis plan on data.csv and compares every number with results.json.\n")
        for it in ctx["results"]["items"]:
            for fn in it.get("figures", []):
                p = os.path.join(ctx["figures_dir"], fn)
                if os.path.exists(p):
                    z.write(p, f"figures/{fn}")
    return buf.getvalue()
