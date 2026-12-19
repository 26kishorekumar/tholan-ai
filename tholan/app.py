import hashlib
import io
import json
import os
import re
import secrets
import threading
import time
import traceback
from datetime import datetime, timezone
from functools import wraps

import pandas as pd
import requests
from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from . import ai, db, literature, reports, sample_size, stats_engine
from .design import DESIGNS, infer_design
from .inspection import ALLOWED_EXT, apply_proposals, infer_mapping, inspect_dataframe, read_dataset
from .planner import generate_plan

VAR_TYPES = {"continuous", "categorical", "binary", "date", "id", "text", "ignore"}
VAR_ROLES = {"none", "outcome", "exposure", "covariate", "id"}
APPROVAL_KINDS = ["research_question", "study_design", "variable_mapping", "data_cleaning", "analysis_plan", "final_results"]
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_app(data_dir=None):
    app = Flask(__name__, static_folder=None)
    data_dir = os.path.abspath(data_dir or os.environ.get("THOLAN_DATA_DIR", "instance"))
    os.makedirs(os.path.join(data_dir, "files"), exist_ok=True)
    app.config.update(DATA_DIR=data_dir, DB_PATH=os.path.join(data_dir, "tholan.db"),
                      MAX_CONTENT_LENGTH=int(os.environ.get("THOLAN_MAX_UPLOAD_MB", "60")) * 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("THOLAN_HTTPS", "0") == "1",
                      PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 14)
    key_path = os.path.join(data_dir, "secret.key")
    if os.environ.get("THOLAN_SECRET_KEY"):
        app.secret_key = os.environ["THOLAN_SECRET_KEY"]
    else:
        if not os.path.exists(key_path):
            with open(key_path, "w") as f:
                f.write(secrets.token_hex(32))
            os.chmod(key_path, 0o600)
        app.secret_key = open(key_path).read().strip()
    db.init_db(app.config["DB_PATH"])
    failed = {}

    # ------------------------------------------------------------------ plumbing
    def conn():
        if "db" not in g:
            g.db = db.connect(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def close(_):
        c = g.pop("db", None)
        if c:
            c.close()

    @app.before_request
    def csrf_guard():
        if request.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("X-Requested-With") != "tholan":
                return jsonify(error="Missing X-Requested-With header"), 403

    @app.errorhandler(ApiError)
    def api_err(e):
        return jsonify(error=e.msg), e.code

    @app.errorhandler(ValueError)
    def val_err(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(413)
    def too_big(_):
        return jsonify(error="File too large"), 413

    @app.errorhandler(Exception)
    def any_err(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        traceback.print_exc()
        return jsonify(error="Internal error. See server log."), 500

    def login_required(fn):
        @wraps(fn)
        def w(*a, **k):
            if not session.get("uid"):
                raise ApiError("Authentication required", 401)
            return fn(*a, **k)
        return w

    def user():
        return db.row(conn().execute("SELECT id,email,name,institution,created_at FROM users WHERE id=?", (session["uid"],)).fetchone())

    def body():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise ApiError("JSON body required")
        return d

    def project(pid):
        r = conn().execute("SELECT * FROM projects WHERE id=? AND user_id=?", (pid, session["uid"])).fetchone()
        if not r:
            raise ApiError("Project not found", 404)
        return db.row(r, ("pico", "design_info"))

    def audit(pid, action, detail=None):
        conn().execute("INSERT INTO audit_log(project_id,user_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                       (pid, session.get("uid"), action, json.dumps(detail or {}), now()))
        conn().commit()

    def touch(pid):
        conn().execute("UPDATE projects SET updated_at=? WHERE id=?", (now(), pid))
        conn().commit()

    def cur_dataset(pid):
        return db.row(conn().execute("SELECT * FROM datasets WHERE project_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone())

    def cur_version(ds):
        if not ds:
            return None
        return db.row(conn().execute("SELECT * FROM dataset_versions WHERE dataset_id=? ORDER BY version DESC LIMIT 1", (ds["id"],)).fetchone())

    def cur_mapping(ds):
        if not ds:
            return 0, {}
        r = conn().execute("SELECT version,mapping FROM mappings WHERE dataset_id=? ORDER BY version DESC LIMIT 1", (ds["id"],)).fetchone()
        return (r["version"], json.loads(r["mapping"])) if r else (0, {})

    def approvals(pid):
        rows = conn().execute("SELECT a.*, u.name AS user_name FROM approvals a LEFT JOIN users u ON u.id=a.user_id "
                              "WHERE project_id=? ORDER BY a.id", (pid,)).fetchall()
        return [db.row(r, ("ref",)) for r in rows]

    def latest_plan(pid):
        return db.row(conn().execute("SELECT * FROM plans WHERE project_id=? ORDER BY version DESC LIMIT 1", (pid,)).fetchone(), ("plan",))

    def latest_run(pid, run_id=None):
        if run_id:
            r = conn().execute("SELECT * FROM runs WHERE project_id=? AND id=?", (pid, run_id)).fetchone()
        else:
            r = conn().execute("SELECT * FROM runs WHERE project_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        return db.row(r, ("results", "environment"))

    def workflow(pid):
        p = project(pid)
        ap = approvals(pid)
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        mver, mapping = cur_mapping(ds)
        plan = latest_plan(pid)
        run = latest_run(pid)

        def last(kind):
            xs = [a for a in ap if a["kind"] == kind]
            return xs[-1] if xs else None
        s = []

        def step(key, title, done, stale=False, blocked=None):
            s.append({"key": key, "title": title, "done": bool(done and not stale), "stale": bool(stale and done), "blocked": blocked})
        a = last("research_question")
        step("research_question", "Research question approved", a and p["research_question"])
        a = last("study_design")
        step("study_design", "Study design approved", a and p["design"])
        step("dataset", "Dataset uploaded & inspected", ver)
        a = last("variable_mapping")
        step("variable_mapping", "Variable mapping approved", a, stale=bool(a and a["ref"].get("mapping_version") != mver))
        a = last("data_cleaning")
        step("data_cleaning", "Data-cleaning decisions approved", a, stale=bool(a and ver and a["ref"].get("dataset_version_id") != ver["id"]))
        plan_ok = bool(plan and plan["status"] == "approved")
        plan_stale = bool(plan and ver and (plan["dataset_version_id"] != ver["id"] or plan["mapping_version"] != mver))
        step("analysis_plan", "Analysis plan approved", plan_ok, stale=plan_stale)
        run_ok = bool(run and run["status"] == "done" and plan and run["plan_id"] == plan["id"])
        step("analysis", "Statistical analysis executed", run_ok)
        a = last("final_results")
        step("final_results", "Results reviewed & approved", a and run and a["ref"].get("run_id") == run["id"])
        done = sum(1 for x in s if x["done"])
        return {"steps": s, "percent": round(100 * done / len(s)), "approvals": ap}

    # ------------------------------------------------------------------ auth
    @app.post("/api/auth/register")
    def register():
        d = body()
        email, name, pw = (d.get("email") or "").strip().lower(), (d.get("name") or "").strip(), d.get("password") or ""
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            raise ApiError("A valid email is required")
        if not name:
            raise ApiError("Name is required")
        if len(pw) < 8:
            raise ApiError("Password must be at least 8 characters")
        if conn().execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise ApiError("An account with this email already exists", 409)
        cur = conn().execute("INSERT INTO users(email,name,institution,password_hash) VALUES(?,?,?,?)",
                             (email, name, (d.get("institution") or "").strip(), generate_password_hash(pw)))
        conn().commit()
        session.clear()
        session["uid"] = cur.lastrowid
        session.permanent = True
        return jsonify(user=user()), 201

    @app.post("/api/auth/login")
    def login():
        d = body()
        email = (d.get("email") or "").strip().lower()
        k = (request.remote_addr, email)
        tries = [t for t in failed.get(k, []) if time.time() - t < 900]
        if len(tries) >= 8:
            raise ApiError("Too many failed attempts. Try again in 15 minutes.", 429)
        r = conn().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not r or not check_password_hash(r["password_hash"], d.get("password") or ""):
            tries.append(time.time())
            failed[k] = tries
            raise ApiError("Incorrect email or password", 401)
        failed.pop(k, None)
        session.clear()
        session["uid"] = r["id"]
        session.permanent = True
        return jsonify(user=user())

    @app.post("/api/auth/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/auth/me")
    def me():
        if not session.get("uid"):
            return jsonify(user=None)
        return jsonify(user=user())

    @app.get("/api/health")
    def health():
        return jsonify(status="ok", engine=stats_engine.ENGINE_VERSION, time=now(), ai_provider=ai.get_provider().name)

    # ------------------------------------------------------------------ projects
    @app.get("/api/projects")
    @login_required
    def list_projects():
        rows = conn().execute("SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC, id DESC", (session["uid"],)).fetchall()
        out = []
        for r in rows:
            p = db.row(r, ("pico", "design_info"))
            p["progress"] = workflow(p["id"])["percent"]
            out.append(p)
        return jsonify(projects=out)

    @app.post("/api/projects")
    @login_required
    def create_project():
        d = body()
        title = (d.get("title") or "").strip()
        if len(title) < 3:
            raise ApiError("Project title (min 3 characters) is required")
        cur = conn().execute("INSERT INTO projects(user_id,title,research_question,created_at,updated_at) VALUES(?,?,?,?,?)",
                             (session["uid"], title, (d.get("research_question") or "").strip(), now(), now()))
        conn().commit()
        pid = cur.lastrowid
        if (d.get("research_question") or "").strip():
            info = infer_design(title, d["research_question"])
            conn().execute("UPDATE projects SET design_info=? WHERE id=?", (json.dumps(info), pid))
            conn().commit()
        audit(pid, "project_created", {"title": title})
        return jsonify(project=project(pid)), 201

    @app.get("/api/projects/<int:pid>")
    @login_required
    def get_project(pid):
        p = project(pid)
        ds = cur_dataset(pid)
        return jsonify(project=p, workflow=workflow(pid), dataset=ds and {**ds, "version": cur_version(ds)})

    @app.delete("/api/projects/<int:pid>")
    @login_required
    def delete_project(pid):
        project(pid)
        import shutil
        shutil.rmtree(os.path.join(app.config["DATA_DIR"], "files", f"p{pid}"), ignore_errors=True)
        conn().execute("DELETE FROM projects WHERE id=?", (pid,))
        conn().execute("INSERT INTO audit_log(project_id,user_id,action,detail,created_at) VALUES(NULL,?,?,?,?)",
                       (session["uid"], "project_deleted", json.dumps({"project_id": pid}), now()))
        conn().commit()
        return jsonify(ok=True)

    @app.post("/api/projects/<int:pid>/research-question")
    @login_required
    def research_question(pid):
        p = project(pid)
        d = body()
        q = (d.get("research_question") or "").strip()
        if len(q) < 10:
            raise ApiError("Please state the research question (min 10 characters)")
        title = (d.get("title") or p["title"]).strip()
        pico = {k: (d.get("pico") or {}).get(k, "") for k in ("population", "exposure", "comparator", "outcome", "time")}
        info = infer_design(title, q)
        conn().execute("UPDATE projects SET title=?,research_question=?,objectives=?,pico=?,design_info=?,updated_at=? WHERE id=?",
                       (title, q, (d.get("objectives") or "").strip(), json.dumps(pico), json.dumps(info), now(), pid))
        conn().commit()
        audit(pid, "research_question_saved", {"design_suggested": info["design"]})
        return jsonify(project=project(pid), design_suggestion=info)

    @app.get("/api/designs")
    def designs():
        return jsonify(designs=[{"key": k, "name": v[0], "guideline": v[1], "supported_in_mvp": v[2]} for k, v in DESIGNS.items()])

    @app.post("/api/projects/<int:pid>/protocol")
    @login_required
    def set_design(pid):
        """Confirm study design (and alpha)."""
        project(pid)
        d = body()
        key = d.get("design")
        if key not in DESIGNS:
            raise ApiError("Unknown study design")
        alpha = float(d.get("alpha", 0.05))
        if not 0 < alpha < 0.5:
            raise ApiError("alpha must be between 0 and 0.5")
        name, guideline, mvp = DESIGNS[key]
        p = project(pid)
        info = p["design_info"] or {}
        info.update({"design": key, "design_name": name, "reporting_guideline": guideline, "supported_in_mvp": mvp,
                     "confirmed_by_researcher": True})
        conn().execute("UPDATE projects SET design=?, design_info=?, alpha=?, updated_at=? WHERE id=?",
                       (key, json.dumps(info), alpha, now(), pid))
        conn().commit()
        audit(pid, "design_set", {"design": key, "alpha": alpha})
        return jsonify(project=project(pid))

    @app.post("/api/projects/<int:pid>/ai-assist")
    @login_required
    def ai_assist(pid):
        p = project(pid)
        d = body()
        try:
            out = ai.refine_question(p["title"], d.get("research_question") or p["research_question"], d.get("pico") or p["pico"],
                                     d.get("objectives") or p["objectives"])
        except requests.RequestException as e:
            raise ApiError(f"AI provider request failed: {type(e).__name__}", 502)
        audit(pid, "ai_assist", {"provider": out["provider"], "sent": "title/question/objectives only"})
        return jsonify(out)

    # ------------------------------------------------------------------ approvals
    @app.post("/api/projects/<int:pid>/approve")
    @login_required
    def approve(pid):
        p = project(pid)
        d = body()
        kind = d.get("kind")
        if kind not in APPROVAL_KINDS:
            raise ApiError(f"kind must be one of {APPROVAL_KINDS}")
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        mver, _ = cur_mapping(ds)
        ref = {}
        if kind == "research_question":
            if not p["research_question"]:
                raise ApiError("Save the research question first")
        elif kind == "study_design":
            if not p["design"]:
                raise ApiError("Confirm a study design first")
        elif kind == "variable_mapping":
            if not ver:
                raise ApiError("Upload a dataset first")
            ref = {"mapping_version": mver, "dataset_id": ds["id"]}
        elif kind == "data_cleaning":
            if not ver:
                raise ApiError("Upload a dataset first")
            ref = {"dataset_version_id": ver["id"], "version": ver["version"]}
        elif kind == "analysis_plan":
            plan = latest_plan(pid)
            if not plan:
                raise ApiError("Generate an analysis plan first")
            if plan["dataset_version_id"] != ver["id"] or plan["mapping_version"] != mver:
                raise ApiError("The plan is stale (data or variable mapping changed). Regenerate it.", 409)
            w = workflow(pid)
            for k in ("variable_mapping", "data_cleaning"):
                if not next(x for x in w["steps"] if x["key"] == k)["done"]:
                    raise ApiError(f"Approve '{k.replace('_', ' ')}' before approving the analysis plan", 409)
            if not any(i.get("include", True) for i in plan["plan"]["items"]):
                raise ApiError("The plan has no included analyses")
            conn().execute("UPDATE plans SET status='approved', approved_at=? WHERE id=?", (now(), plan["id"]))
            ref = {"plan_id": plan["id"], "plan_version": plan["version"],
                   "plan_sha256": hashlib.sha256(json.dumps(plan["plan"], sort_keys=True).encode()).hexdigest()}
        elif kind == "final_results":
            run = latest_run(pid)
            if not run or run["status"] != "done":
                raise ApiError("There are no completed results to approve")
            ref = {"run_id": run["id"]}
        conn().execute("INSERT INTO approvals(project_id,user_id,kind,note,ref,created_at) VALUES(?,?,?,?,?,?)",
                       (pid, session["uid"], kind, (d.get("note") or "")[:1000], json.dumps(ref), now()))
        conn().commit()
        audit(pid, f"approved_{kind}", ref)
        touch(pid)
        return jsonify(workflow=workflow(pid))

    @app.get("/api/projects/<int:pid>/workflow")
    @login_required
    def get_workflow(pid):
        return jsonify(workflow=workflow(pid))

    @app.get("/api/projects/<int:pid>/audit")
    @login_required
    def get_audit(pid):
        project(pid)
        rows = conn().execute("SELECT a.id,a.action,a.detail,a.created_at,u.name AS user FROM audit_log a "
                              "LEFT JOIN users u ON u.id=a.user_id WHERE project_id=? ORDER BY a.id DESC LIMIT 500", (pid,)).fetchall()
        return jsonify(audit=[db.row(r, ("detail",)) for r in rows])

    # ------------------------------------------------------------------ datasets
    def pdir(pid):
        return os.path.join(app.config["DATA_DIR"], "files", f"p{pid}")

    def store_inspection(vid, df):
        rep, props = inspect_dataframe(df)
        conn().execute("DELETE FROM inspections WHERE dataset_version_id=?", (vid,))
        conn().execute("INSERT INTO inspections(dataset_version_id,report,proposals,created_at) VALUES(?,?,?,?)",
                       (vid, json.dumps(rep), json.dumps(props), now()))
        conn().commit()
        return rep, props

    def read_version(ver):
        return pd.read_csv(ver["path"], low_memory=False)

    @app.post("/api/projects/<int:pid>/datasets")
    @login_required
    def upload_dataset(pid):
        project(pid)
        f = request.files.get("file")
        if not f or not f.filename:
            raise ApiError("No file uploaded")
        fname = secure_filename(f.filename) or "dataset"
        ext = os.path.splitext(fname)[1].lower()
        if ext not in ALLOWED_EXT:
            raise ApiError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXT))}")
        cur = conn().execute("INSERT INTO datasets(project_id,filename,sha256,size,original_path) VALUES(?,?,?,?,?)",
                             (pid, fname, "", 0, ""))
        did = cur.lastrowid
        ddir = os.path.join(pdir(pid), f"d{did}")
        os.makedirs(ddir, exist_ok=True)
        orig = os.path.join(ddir, "original" + ext)
        f.save(orig)
        try:
            df = read_dataset(orig, ext)
        except Exception as e:
            conn().execute("DELETE FROM datasets WHERE id=?", (did,))
            conn().commit()
            import shutil
            shutil.rmtree(ddir, ignore_errors=True)
            raise ApiError(f"Could not read the file: {e}")
        v1 = os.path.join(ddir, "v1.csv")
        df.to_csv(v1, index=False)
        osha = sha256_file(orig)
        conn().execute("UPDATE datasets SET sha256=?, size=?, original_path=? WHERE id=?", (osha, os.path.getsize(orig), orig, did))
        vcur = conn().execute("INSERT INTO dataset_versions(dataset_id,version,path,sha256,parent_id,note,n_rows,n_cols,created_at) "
                              "VALUES(?,?,?,?,?,?,?,?,?)", (did, 1, v1, sha256_file(v1), None, "Original upload (parsed to CSV, unmodified)",
                                                            len(df), df.shape[1], now()))
        conn().commit()
        vid = vcur.lastrowid
        df1 = pd.read_csv(v1, low_memory=False)
        mapping = infer_mapping(df1)
        conn().execute("INSERT INTO mappings(dataset_id,version,mapping,created_at) VALUES(?,?,?,?)", (did, 1, json.dumps(mapping), now()))
        conn().commit()
        rep, props = store_inspection(vid, df1)
        audit(pid, "dataset_uploaded", {"filename": fname, "sha256": osha, "rows": len(df), "cols": df.shape[1]})
        touch(pid)
        return jsonify(dataset_id=did, version_id=vid, report=rep, proposals=props, mapping=mapping), 201

    @app.get("/api/projects/<int:pid>/datasets")
    @login_required
    def datasets(pid):
        project(pid)
        rows = conn().execute("SELECT * FROM datasets WHERE project_id=? ORDER BY id DESC", (pid,)).fetchall()
        out = []
        for r in rows:
            d = db.row(r)
            d["versions"] = [db.row(v) for v in conn().execute("SELECT id,version,sha256,note,n_rows,n_cols,created_at FROM dataset_versions "
                                                                "WHERE dataset_id=? ORDER BY version", (d["id"],)).fetchall()]
            d["cleaning"] = [db.row(c, ("ops",)) for c in conn().execute("SELECT * FROM cleaning_ops WHERE project_id=? ORDER BY id", (pid,)).fetchall()]
            out.append(d)
        return jsonify(datasets=out)

    @app.get("/api/projects/<int:pid>/datasets/preview")
    @login_required
    def preview(pid):
        project(pid)
        ver = cur_version(cur_dataset(pid))
        if not ver:
            raise ApiError("No dataset", 404)
        n = min(int(request.args.get("rows", 25)), 200)
        df = read_version(ver)
        return jsonify(columns=list(df.columns), rows=json.loads(df.head(n).to_json(orient="values")), n_rows=len(df), version=ver["version"])

    @app.route("/api/projects/<int:pid>/inspect", methods=["GET", "POST"])
    @login_required
    def inspect(pid):
        project(pid)
        ver = cur_version(cur_dataset(pid))
        if not ver:
            raise ApiError("Upload a dataset first", 404)
        if request.method == "POST":
            rep, props = store_inspection(ver["id"], read_version(ver))
            audit(pid, "dataset_inspected", {"version": ver["version"]})
        else:
            r = conn().execute("SELECT report,proposals FROM inspections WHERE dataset_version_id=?", (ver["id"],)).fetchone()
            rep, props = json.loads(r["report"]), json.loads(r["proposals"])
        return jsonify(report=rep, proposals=props, version=ver)

    @app.get("/api/projects/<int:pid>/variable-mapping")
    @login_required
    def get_mapping(pid):
        project(pid)
        ds = cur_dataset(pid)
        if not ds:
            raise ApiError("Upload a dataset first", 404)
        v, m = cur_mapping(ds)
        return jsonify(mapping=m, mapping_version=v, order=list(m.keys()))

    @app.post("/api/projects/<int:pid>/variable-mapping")
    @login_required
    def save_mapping(pid):
        project(pid)
        ds = cur_dataset(pid)
        if not ds:
            raise ApiError("Upload a dataset first", 404)
        d = body().get("mapping")
        v, old = cur_mapping(ds)
        if not isinstance(d, dict) or set(d) != set(old):
            raise ApiError("Mapping must contain exactly the dataset's columns")
        new = {}
        for col, s in d.items():
            t, r = s.get("type"), s.get("role", "none")
            if t not in VAR_TYPES:
                raise ApiError(f"Invalid type for '{col}'")
            if r not in VAR_ROLES:
                raise ApiError(f"Invalid role for '{col}'")
            if r in ("outcome", "exposure", "covariate") and t in ("id", "text", "ignore", "date"):
                raise ApiError(f"'{col}': a variable of type '{t}' cannot be an {r}")
            codes = [str(c).strip() for c in (s.get("missing_codes") or []) if str(c).strip()]
            new[col] = {"label": (s.get("label") or col)[:120], "type": t, "role": r, "units": (s.get("units") or "")[:30],
                        "missing_codes": codes, "positive_level": s.get("positive_level") or None,
                        "reference_level": s.get("reference_level") or None}
        if new == old:
            return jsonify(mapping_version=v, changed=False)
        conn().execute("INSERT INTO mappings(dataset_id,version,mapping,created_at) VALUES(?,?,?,?)", (ds["id"], v + 1, json.dumps(new), now()))
        conn().commit()
        audit(pid, "variable_mapping_saved", {"version": v + 1})
        touch(pid)
        return jsonify(mapping_version=v + 1, changed=True)

    @app.get("/api/projects/<int:pid>/levels")
    @login_required
    def levels(pid):
        """Observed levels of categorical-type variables (after applying the current mapping), for level pickers."""
        project(pid)
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        if not ver:
            raise ApiError("No dataset", 404)
        _, m = cur_mapping(ds)
        df = stats_engine.load_frame(ver["path"], m)
        out = {c: stats_engine._sort_levels(df[c].dropna().unique())[:40] for c, s in m.items() if s["type"] in ("binary", "categorical")}
        return jsonify(levels=out)

    @app.post("/api/projects/<int:pid>/cleaning/apply")
    @login_required
    def cleaning_apply(pid):
        project(pid)
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        if not ver:
            raise ApiError("Upload a dataset first", 404)
        ids = body().get("proposal_ids") or []
        r = conn().execute("SELECT proposals FROM inspections WHERE dataset_version_id=?", (ver["id"],)).fetchone()
        props = {p["id"]: p for p in json.loads(r["proposals"])}
        chosen = [props[i] for i in ids if i in props]
        if not chosen:
            raise ApiError("No valid proposals selected")
        df, log = apply_proposals(read_version(ver), chosen)
        newv = ver["version"] + 1
        path = os.path.join(os.path.dirname(ver["path"]), f"v{newv}.csv")
        df.to_csv(path, index=False)
        cur = conn().execute("INSERT INTO dataset_versions(dataset_id,version,path,sha256,parent_id,note,n_rows,n_cols,created_at) "
                             "VALUES(?,?,?,?,?,?,?,?,?)", (ds["id"], newv, path, sha256_file(path), ver["id"],
                                                           f"Cleaned: {len(chosen)} approved operation(s)", len(df), df.shape[1], now()))
        conn().execute("INSERT INTO cleaning_ops(project_id,from_version_id,to_version_id,ops,user_id,created_at) VALUES(?,?,?,?,?,?)",
                       (pid, ver["id"], cur.lastrowid, json.dumps(log), session["uid"], now()))
        conn().commit()
        rep, props2 = store_inspection(cur.lastrowid, pd.read_csv(path, low_memory=False))
        audit(pid, "cleaning_applied", {"from_version": ver["version"], "to_version": newv, "ops": [o["description"] for o in log]})
        touch(pid)
        return jsonify(version=newv, operations=log, report=rep, proposals=props2)

    # ------------------------------------------------------------------ plan / analysis
    def plan_public(plan):
        return plan and {"id": plan["id"], "version": plan["version"], "status": plan["status"], "plan": plan["plan"],
                         "dataset_version_id": plan["dataset_version_id"], "mapping_version": plan["mapping_version"],
                         "approved_at": plan["approved_at"]}

    @app.get("/api/projects/<int:pid>/analysis-plan")
    @login_required
    def get_plan(pid):
        project(pid)
        return jsonify(plan=plan_public(latest_plan(pid)))

    @app.post("/api/projects/<int:pid>/analysis-plan")
    @login_required
    def make_plan(pid):
        p = project(pid)
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        mver, mapping = cur_mapping(ds)
        if not ver:
            raise ApiError("Upload a dataset first")
        if not p["design"]:
            raise ApiError("Confirm the study design first")
        w = workflow(pid)
        for k in ("variable_mapping", "data_cleaning"):
            if not next(x for x in w["steps"] if x["key"] == k)["done"]:
                raise ApiError(f"Approve '{k.replace('_', ' ')}' before generating the plan", 409)
        plan = generate_plan(mapping, p["design"], p["alpha"])
        last = latest_plan(pid)
        cur = conn().execute("INSERT INTO plans(project_id,version,dataset_version_id,mapping_version,plan,status,created_at) VALUES(?,?,?,?,?,?,?)",
                             (pid, (last["version"] + 1) if last else 1, ver["id"], mver, json.dumps(plan), "draft", now()))
        conn().commit()
        audit(pid, "plan_generated", {"items": len(plan["items"])})
        return jsonify(plan=plan_public(latest_plan(pid))), 201

    @app.put("/api/projects/<int:pid>/analysis-plan")
    @login_required
    def edit_plan(pid):
        project(pid)
        plan = latest_plan(pid)
        if not plan:
            raise ApiError("No plan", 404)
        ds = cur_dataset(pid)
        _, mapping = cur_mapping(ds)
        d = body()
        pl = plan["plan"]
        by_id = {i["id"]: i for i in pl["items"]}
        for ch in d.get("items", []):
            it = by_id.get(ch.get("id"))
            if not it:
                continue
            if "include" in ch:
                it["include"] = bool(ch["include"])
            if "method_override" in ch:
                if ch["method_override"] not in (None, "", "auto", "parametric", "nonparametric"):
                    raise ApiError("method_override must be auto, parametric or nonparametric")
                it["method_override"] = ch["method_override"] or "auto"
            if "higher_is_positive" in ch:
                it["higher_is_positive"] = ch["higher_is_positive"]
        for add in d.get("add_items", []):
            t = add.get("type")
            vars_ = [add.get("outcome"), add.get("predictor")] + list(add.get("predictors") or [])
            vars_ = [v for v in vars_ if v]
            if t not in ("bivariate", "regression", "diagnostic") or any(v not in mapping for v in vars_):
                raise ApiError("Invalid added analysis")
            n = len(pl["items"]) + 1
            while f"a{n}" in by_id:
                n += 1
            it = {"id": f"a{n}", "type": t, "include": True, "title": add.get("title") or f"Custom: {t} ({', '.join(vars_)})",
                  "rationale": "Added by the researcher.", "decision_rule": "As for automatically planned analyses of this type."}
            for k in ("outcome", "predictor", "predictors"):
                if add.get(k):
                    it[k] = add[k]
            pl["items"].append(it)
            by_id[it["id"]] = it
        if "alpha" in d:
            a = float(d["alpha"])
            if not 0 < a < 0.5:
                raise ApiError("alpha must be between 0 and 0.5")
            pl["alpha"] = a
        if plan["status"] == "approved":   # editing an approved plan creates a new draft version
            conn().execute("INSERT INTO plans(project_id,version,dataset_version_id,mapping_version,plan,status,created_at) VALUES(?,?,?,?,?,?,?)",
                           (pid, plan["version"] + 1, plan["dataset_version_id"], plan["mapping_version"], json.dumps(pl), "draft", now()))
        else:
            conn().execute("UPDATE plans SET plan=? WHERE id=?", (json.dumps(pl), plan["id"]))
        conn().commit()
        audit(pid, "plan_edited", {})
        return jsonify(plan=plan_public(latest_plan(pid)))

    def run_job(app_cfg, run_id):
        c = db.connect(app_cfg["DB_PATH"])
        try:
            r = db.row(c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
            plan = json.loads(c.execute("SELECT plan FROM plans WHERE id=?", (r["plan_id"],)).fetchone()["plan"])
            ver = c.execute("SELECT * FROM dataset_versions WHERE id=?", (r["dataset_version_id"],)).fetchone()
            ds_id = ver["dataset_id"]
            mapping = json.loads(c.execute("SELECT mapping FROM mappings WHERE dataset_id=? AND version=?", (ds_id, r["mapping_version"])).fetchone()["mapping"])
            c.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
            c.commit()
            df = stats_engine.load_frame(ver["path"], mapping)
            res = stats_engine.run_plan(df, mapping, plan, r["outdir"])
            c.execute("UPDATE runs SET status='done', results=?, environment=?, finished_at=? WHERE id=?",
                      (json.dumps(res), json.dumps(res["environment"]), now(), run_id))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            c.execute("UPDATE runs SET status='failed', error=?, finished_at=? WHERE id=?", (str(e), now(), run_id))
        c.commit()
        c.close()

    @app.post("/api/projects/<int:pid>/analyze")
    @login_required
    def analyze(pid):
        project(pid)
        ds = cur_dataset(pid)
        ver = cur_version(ds)
        mver, _ = cur_mapping(ds)
        plan = latest_plan(pid)
        if not plan or plan["status"] != "approved":
            raise ApiError("The analysis plan must be approved before running analyses", 409)
        if plan["dataset_version_id"] != ver["id"] or plan["mapping_version"] != mver:
            raise ApiError("The approved plan is stale (data or mapping changed). Regenerate and re-approve it.", 409)
        cur = conn().execute("INSERT INTO runs(project_id,plan_id,dataset_version_id,mapping_version,status,outdir,created_at) VALUES(?,?,?,?,?,?,?)",
                             (pid, plan["id"], ver["id"], mver, "queued", "", now()))
        rid = cur.lastrowid
        outdir = os.path.join(pdir(pid), "runs", f"r{rid}")
        conn().execute("UPDATE runs SET outdir=? WHERE id=?", (outdir, rid))
        conn().commit()
        audit(pid, "analysis_started", {"run_id": rid, "plan_version": plan["version"], "dataset_version": ver["version"]})
        threading.Thread(target=run_job, args=(dict(app.config), rid), daemon=True).start()
        return jsonify(run_id=rid, status="queued"), 202

    @app.get("/api/projects/<int:pid>/results")
    @login_required
    def results(pid):
        project(pid)
        run = latest_run(pid, request.args.get("run_id", type=int))
        if not run:
            return jsonify(run=None)
        plan = db.row(conn().execute("SELECT version,status FROM plans WHERE id=?", (run["plan_id"],)).fetchone())
        approved = [a for a in approvals(pid) if a["kind"] == "final_results" and a["ref"].get("run_id") == run["id"]]
        return jsonify(run={k: run[k] for k in ("id", "status", "error", "created_at", "finished_at", "plan_id", "dataset_version_id", "mapping_version")},
                       results=run["results"], plan=plan, approved=bool(approved), approval=approved[-1] if approved else None)

    @app.get("/api/projects/<int:pid>/runs/<int:rid>/figures/<name>")
    @login_required
    def figure(pid, rid, name):
        project(pid)
        run = latest_run(pid, rid)
        if not run or not re.fullmatch(r"[A-Za-z0-9_\-]+\.png", name):
            raise ApiError("Not found", 404)
        return send_from_directory(run["outdir"], name, mimetype="image/png")

    # ------------------------------------------------------------------ exports
    def export_ctx(pid, run_id=None):
        p = project(pid)
        run = latest_run(pid, run_id)
        if not run or run["status"] != "done":
            raise ApiError("No completed analysis to export", 409)
        ds = cur_dataset(pid)
        ver = db.row(conn().execute("SELECT * FROM dataset_versions WHERE id=?", (run["dataset_version_id"],)).fetchone())
        ds = db.row(conn().execute("SELECT * FROM datasets WHERE id=?", (ver["dataset_id"],)).fetchone())
        mapping = json.loads(conn().execute("SELECT mapping FROM mappings WHERE dataset_id=? AND version=?", (ds["id"], run["mapping_version"])).fetchone()["mapping"])
        plan = db.row(conn().execute("SELECT * FROM plans WHERE id=?", (run["plan_id"],)).fetchone(), ("plan",))
        cleaning = [db.row(c, ("ops",)) for c in conn().execute("SELECT * FROM cleaning_ops WHERE project_id=? ORDER BY id", (pid,)).fetchall()]
        return {"project": p, "user": user(), "dataset": ds, "version": ver, "plan": plan, "run": run, "results": run["results"],
                "approvals": approvals(pid), "mapping": mapping, "figures_dir": run["outdir"], "cleaning": cleaning}

    @app.get("/api/projects/<int:pid>/exports")
    @login_required
    def exports_list(pid):
        project(pid)
        run = latest_run(pid)
        ok = bool(run and run["status"] == "done")
        base = f"/api/projects/{pid}/exports/"
        return jsonify(available=ok, files=[
            {"name": "Statistical report (DOCX)", "url": base + "report.docx"},
            {"name": "Result tables (XLSX)", "url": base + "tables.xlsx"},
            {"name": "Reproducible package (ZIP: engine, plan, mapping, data, verify script)", "url": base + "reproducible.zip"}] if ok else [])

    @app.get("/api/projects/<int:pid>/exports/<fname>")
    @login_required
    def export_file(pid, fname):
        ctx = export_ctx(pid)
        safe = re.sub(r"[^A-Za-z0-9]+", "_", ctx["project"]["title"])[:40]
        if fname == "report.docx":
            data, mt = reports.build_docx(ctx), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif fname == "tables.xlsx":
            data, mt = reports.build_xlsx(ctx), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif fname == "reproducible.zip":
            data, mt = reports.build_repro_zip(ctx), "application/zip"
        else:
            raise ApiError("Unknown export", 404)
        audit(pid, "exported", {"file": fname})
        return send_file(io.BytesIO(data), mimetype=mt, as_attachment=True, download_name=f"THOLAN_{safe}_{fname}")

    # ------------------------------------------------------------------ tools
    @app.post("/api/tools/sample-size")
    @login_required
    def sample_size_api():
        d = body()
        return jsonify(sample_size.calculate(d.get("method"), d.get("params") or {}))

    @app.post("/api/literature/search")
    @login_required
    def lit_search():
        d = body()
        try:
            return jsonify(literature.search_pubmed(d.get("query", ""), d.get("retmax", 20), d.get("article_type"),
                                                    d.get("year_from"), d.get("year_to")))
        except requests.RequestException as e:
            raise ApiError(f"Could not reach PubMed ({type(e).__name__}). Check your internet connection.", 502)

    @app.post("/api/references/verify")
    @login_required
    def verify_refs():
        lines = [l.strip() for l in (body().get("references") or "").splitlines() if l.strip()][:30]
        if not lines:
            raise ApiError("Paste at least one reference (one per line)")

        def search(q):
            try:
                return literature.search_pubmed(q, 3)["results"]
            except requests.RequestException:
                return []
        return jsonify(results=[literature.verify_reference(l, search=search) for l in lines])

    @app.get("/api/projects/<int:pid>/literature")
    @login_required
    def lit_list(pid):
        project(pid)
        rows = conn().execute("SELECT * FROM literature WHERE project_id=? ORDER BY id DESC", (pid,)).fetchall()
        return jsonify(items=[db.row(r, ("pub_types",)) for r in rows])

    @app.post("/api/projects/<int:pid>/literature")
    @login_required
    def lit_save(pid):
        project(pid)
        a = body()
        if not a.get("title"):
            raise ApiError("title required")
        if a.get("pmid") and conn().execute("SELECT 1 FROM literature WHERE project_id=? AND pmid=?", (pid, a["pmid"])).fetchone():
            raise ApiError("Already in the library", 409)
        conn().execute("INSERT INTO literature(project_id,pmid,doi,title,authors,journal,year,abstract,pub_types,source,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (pid, a.get("pmid"), a.get("doi"), a["title"], a.get("authors"), a.get("journal"), a.get("year"),
                        a.get("abstract"), json.dumps(a.get("pub_types") or []), a.get("source", "PubMed"), a.get("note", "")))
        conn().commit()
        audit(pid, "literature_saved", {"pmid": a.get("pmid"), "doi": a.get("doi")})
        return jsonify(ok=True), 201

    @app.delete("/api/projects/<int:pid>/literature/<int:lid>")
    @login_required
    def lit_del(pid, lid):
        project(pid)
        conn().execute("DELETE FROM literature WHERE id=? AND project_id=?", (lid, pid))
        conn().commit()
        return jsonify(ok=True)

    # ------------------------------------------------------------------ static
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:p>")
    def static_files(p):
        return send_from_directory(STATIC, p)

    return app
