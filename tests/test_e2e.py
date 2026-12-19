import io, json, os, sys, time, zipfile, tempfile, subprocess
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tholan import create_app

H = {"X-Requested-With": "tholan"}
SAMPLE = os.path.join(os.path.dirname(__file__), "..", "sample_data", "demo_cross_sectional_diabetes.csv")


def post(c, url, data=None, **kw):
    return c.post(url, json=data, headers=H, **kw)


def test_full_workflow():
    app = create_app(tempfile.mkdtemp())
    c = app.test_client()
    # CSRF guard
    assert c.post("/api/auth/login", json={}).status_code == 403
    assert post(c, "/api/auth/register", {"email": "a@b.co", "name": "Dr Test", "password": "short"}).status_code == 400
    r = post(c, "/api/auth/register", {"email": "a@b.co", "name": "Dr Test", "password": "longenough1", "institution": "SVMCH"})
    assert r.status_code == 201
    r = post(c, "/api/projects", {"title": "Association of BMI with diabetes",
                                  "research_question": "Is BMI associated with diabetes in adults? A cross-sectional study."})
    pid = r.get_json()["project"]["id"]
    assert r.get_json()["project"]["design_info"]["design"] == "cross_sectional"
    # gating: cannot analyze yet
    assert post(c, f"/api/projects/{pid}/analyze").status_code == 409
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "study_design"}).status_code == 400
    assert post(c, f"/api/projects/{pid}/protocol", {"design": "cross_sectional", "alpha": 0.05}).status_code == 200
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "research_question"}).status_code == 200
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "study_design"}).status_code == 200
    # bad upload
    assert c.post(f"/api/projects/{pid}/datasets", headers=H, data={"file": (io.BytesIO(b"x"), "evil.exe")},
                  content_type="multipart/form-data").status_code == 400
    with open(SAMPLE, "rb") as f:
        up = c.post(f"/api/projects/{pid}/datasets", headers=H, data={"file": (f, "demo.csv")}, content_type="multipart/form-data")
    assert up.status_code == 201, up.get_json()
    j = up.get_json()
    types = {p["type"] for p in j["proposals"]}
    assert {"drop_duplicates", "harmonize_case", "set_missing_out_of_range"} <= types, types
    assert j["report"]["suggested_missing_codes"].get("sbp") == [999]
    m = j["mapping"]
    assert m["patient_id"]["type"] == "id" and m["age"]["type"] == "continuous" and m["diabetes"]["type"] == "binary"
    # mapping
    m["sbp"]["missing_codes"] = ["999"]
    m["diabetes"]["role"] = "outcome"; m["diabetes"]["positive_level"] = "Yes"; m["diabetes"]["reference_level"] = "No"
    for v in ("bmi", "smoker"):
        m[v]["role"] = "exposure"
    m["age"]["role"] = "covariate"; m["sex"]["role"] = "covariate"
    m["sbp"]["role"] = "outcome"
    assert post(c, f"/api/projects/{pid}/variable-mapping", {"mapping": m}).get_json()["mapping_version"] == 2
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "variable_mapping"}).status_code == 200
    # cleaning
    ids = [p["id"] for p in j["proposals"]]
    cl = post(c, f"/api/projects/{pid}/cleaning/apply", {"proposal_ids": ids})
    assert cl.status_code == 200, cl.get_json()
    ops = {o["type"]: o["rows_affected"] for o in cl.get_json()["operations"]}
    assert ops["drop_duplicates"] == 2
    # original preserved
    ds = c.get(f"/api/projects/{pid}/datasets").get_json()["datasets"][0]
    assert len(ds["versions"]) == 2 and os.path.exists(ds["original_path"])
    # plan before approving cleaning -> blocked
    assert post(c, f"/api/projects/{pid}/analysis-plan").status_code == 409
    # mapping approval is now stale? (mapping unchanged, dataset version changed only affects cleaning)
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "data_cleaning"}).status_code == 200
    pl = post(c, f"/api/projects/{pid}/analysis-plan")
    assert pl.status_code == 201, pl.get_json()
    plan = pl.get_json()["plan"]
    kinds = {i["type"] for i in plan["plan"]["items"]}
    assert {"descriptive", "bivariate", "regression"} <= kinds
    assert post(c, f"/api/projects/{pid}/analyze").status_code == 409   # unapproved plan
    assert post(c, f"/api/projects/{pid}/approve", {"kind": "analysis_plan", "note": "ok"}).status_code == 200
    r = post(c, f"/api/projects/{pid}/analyze")
    assert r.status_code == 202
    for _ in range(120):
        res = c.get(f"/api/projects/{pid}/results").get_json()
        if res["run"]["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    assert res["run"]["status"] == "done", res["run"]
    items = res["results"]["items"]
    bad = [i for i in items if i["status"] != "ok"]
    assert not bad, [(b["title"], b["error"]) for b in bad]
    assert all(i["n"] > 0 for i in items)
    # exports
    for f, magic in (("report.docx", b"PK"), ("tables.xlsx", b"PK"), ("reproducible.zip", b"PK")):
        e = c.get(f"/api/projects/{pid}/exports/{f}")
        assert e.status_code == 200 and e.data[:2] == magic, f
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/exports/reproducible.zip").data))
    d = tempfile.mkdtemp(); z.extractall(d)
    out = subprocess.run([sys.executable, "reproduce.py"], cwd=d, capture_output=True, text=True)
    print(out.stdout, out.stderr)
    assert out.returncode == 0 and "REPRODUCED" in out.stdout
    # figure endpoint
    fig = items[1]["figures"][0]
    assert c.get(f"/api/projects/{pid}/runs/{res['run']['id']}/figures/{fig}").status_code == 200
    # stale: changing mapping invalidates plan
    m["bmi"]["label"] = "Body mass index"
    post(c, f"/api/projects/{pid}/variable-mapping", {"mapping": m})
    wf = c.get(f"/api/projects/{pid}/workflow").get_json()["workflow"]
    assert next(s for s in wf["steps"] if s["key"] == "analysis_plan")["stale"]
    assert post(c, f"/api/projects/{pid}/analyze").status_code == 409
    # access control
    c2 = app.test_client()
    post(c2, "/api/auth/register", {"email": "x@y.co", "name": "Other", "password": "longenough1"})
    assert c2.get(f"/api/projects/{pid}").status_code == 404
    assert len(c.get(f"/api/projects/{pid}/audit").get_json()["audit"]) > 10
    print("E2E OK")


if __name__ == "__main__":
    test_full_workflow()
