"""Point-and-click GUI for the harness. Flask + one HTML page + background jobs.

    python harness.py gui            # http://127.0.0.1:8765
"""
import inspect
import io
import json
import os
import sys
import threading
import time
import traceback
import uuid

from flask import Flask, jsonify, request, send_file

from . import analyze, board, db, osint

app = Flask(__name__)
SETTINGS_PATH = os.path.join(db.DATA, "settings.json")
SETTING_KEYS = ["ANTHROPIC_API_KEY", "COURTLISTENER_TOKEN", "FEC_API_KEY", "TF_WORKER", "TF_USER_AGENT", "TF_MODEL",
                "TF_LOCAL_MODEL", "TF_LOCAL_KEEPALIVE", "TF_LOCAL_CTX", "TF_AUTOPILOT_AUTOSTART",
                "TF_AUTOPILOT_NEW", "TF_AUTOPILOT_DAILY_NEW", "TF_PRIMARY_CHANNELS", "TF_FOCUS",
                "OPENCORPORATES_API_TOKEN"]
SECRET_KEYS = {"ANTHROPIC_API_KEY", "COURTLISTENER_TOKEN", "FEC_API_KEY", "OPENCORPORATES_API_TOKEN"}


# ------------------------------------------------------------------ settings

def load_settings():
    try:
        s = json.load(open(SETTINGS_PATH, encoding="utf-8"))
    except Exception:
        s = {}
    for k, v in s.items():
        if v:
            os.environ[k] = v
    return s


def save_settings(new):
    s = load_settings()
    for k in SETTING_KEYS:
        if k in new and new[k] != "••••":  # untouched masked field
            s[k] = new[k].strip()
            if s[k]:
                os.environ[k] = s[k]
            else:
                os.environ.pop(k, None)
    os.makedirs(db.DATA, exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    try:
        os.chmod(SETTINGS_PATH, 0o600)
    except OSError:
        pass


def worker_name():
    return os.environ.get("TF_WORKER") or "gui"


# ------------------------------------------------------------------ jobs (collectors, agent, ner run in threads)

JOBS = {}


class _ThreadLog(io.TextIOBase):
    """stdout proxy: prints from a job thread land in that job's log; everything else goes to the console."""

    def __init__(self, real):
        self.real = real

    def write(self, s):
        job = getattr(threading.current_thread(), "tf_job", None)
        if job is not None:
            job["log"].append(s if s in ("\n", "") or s.startswith("\n") else time.strftime("%H:%M:%S ") + s)
        else:
            self.real.write(s)
        return len(s)

    def flush(self):
        self.real.flush()


sys.stdout = _ThreadLog(sys.stdout)


def start_job(label, fn, *args, **kwargs):
    jid = uuid.uuid4().hex[:8]
    job = {"id": jid, "label": label, "status": "running", "log": [], "result": None, "started": time.time()}
    JOBS[jid] = job

    def run():
        threading.current_thread().tf_job = job
        try:
            job["result"] = fn(*args, **kwargs)
            job["status"] = "done"
        except Exception as e:
            job["log"].append("\n" + traceback.format_exc())
            job["result"] = {"error": f"{type(e).__name__}: {e}"}
            job["status"] = "error"

    threading.Thread(target=run, daemon=True).start()
    return jid


# ------------------------------------------------------------------ API

@app.get("/api/tickets")
def api_tickets():
    return jsonify(db.list_tickets(request.args.get("status") or None, limit=2000))


@app.post("/api/tickets")
def api_ticket_new():
    d = request.json
    tid = db.create_ticket(d["title"], d.get("body", ""), d.get("kind", "question"), int(d.get("priority", 2)),
                           worker_name(), d.get("parent_id") or None)
    return jsonify({"id": tid})


@app.post("/api/seed")
def api_seed():
    from .seed import SEED
    ids = [db.create_ticket(t, b, k, p, "seed") for t, b, k, p in SEED]
    return jsonify({"created": len(ids)})


@app.get("/api/tickets/<int:tid>")
def api_ticket(tid):
    return jsonify({"ticket": db.get_ticket(tid), "findings": db.list_findings(tid)})


@app.post("/api/tickets/<int:tid>/claim")
def api_claim(tid):
    return jsonify(db.claim_next(worker_name(), tid=tid) or {"error": "not claimable"})


@app.post("/api/tickets/<int:tid>/status")
def api_status(tid):
    d = request.json
    db.set_status(tid, d["status"], d.get("resolution") or None)
    return jsonify({"ok": True})


@app.get("/api/findings")
def api_findings():
    return jsonify(db.list_findings(request.args.get("ticket", type=int)))


@app.post("/api/findings")
def api_finding_new():
    d = request.json
    try:
        fid = db.add_finding(d["claim"], d["source_url"], d.get("ticket_id") or None, d.get("timestamp") or None,
                             d.get("quote") or None, d.get("confidence", "medium"), worker_name(),
                             d.get("event_date") or None)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"id": fid})


@app.get("/api/tools")
def api_tools():
    out = []
    for name, fn in sorted(osint.TOOLS.items()):
        params = []
        for p in inspect.signature(fn).parameters.values():
            default = None if p.default is inspect.Parameter.empty else p.default
            params.append({"name": p.name, "default": default, "required": p.default is inspect.Parameter.empty,
                           "type": "bool" if isinstance(default, bool) else "int" if isinstance(default, int) else "str"})
        out.append({"name": name, "doc": (fn.__doc__ or "").strip(), "params": params})
    return jsonify(out)


@app.post("/api/collect")
def api_collect():
    d = request.json
    fn = osint.TOOLS[d["tool"]]
    args = {k: v for k, v in (d.get("args") or {}).items() if v not in ("", None)}
    return jsonify({"job": start_job(f"collect {d['tool']}", fn, **args)})


@app.post("/api/agent")
def api_agent():
    d = request.json or {}
    tid = d.get("ticket_id") or None
    once = bool(d.get("once", True))
    engine = d.get("engine", "local")
    label = (f"{engine} agent on #{tid}" if tid else
             f"{engine} agent: next ticket" if once else f"{engine} agent: whole queue")
    if engine == "claude":
        from . import agent
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return jsonify({"error": "Add your Anthropic API key in Settings first (or use the local model)."}), 400
        return jsonify({"job": start_job(label, agent.loop, f"claude:{worker_name()}", None, once, tid)})
    from . import local_llm
    st = local_llm.status()
    if not st["ollama"] or not st["pulled"]:
        return jsonify({"error": f"local model not ready: {st}"}), 400
    return jsonify({"job": start_job(label, local_llm.loop, f"local:{worker_name()}", None, once, tid)})


@app.post("/api/chat")
def api_chat():
    from . import local_llm
    msgs = [m for m in (request.json or {}).get("messages", []) if m.get("role") in ("user", "assistant")][-20:]
    if not msgs:
        return jsonify({"error": "empty chat"}), 400
    return jsonify({"job": start_job("chat", local_llm.chat, msgs)})


@app.get("/api/local/status")
def api_local_status():
    from . import local_llm
    return jsonify(local_llm.status())


@app.post("/api/ner")
def api_ner():
    return jsonify({"job": start_job("spaCy entities", analyze.ner)})


@app.get("/api/jobs")
def api_jobs():
    return jsonify([{k: j[k] for k in ("id", "label", "status", "started")}
                    for j in sorted(JOBS.values(), key=lambda j: -j["started"])][:30])


@app.get("/api/jobs/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    if not j:
        return jsonify({"error": "no such job"}), 404
    return jsonify({**j, "log": "".join(j["log"])[-20000:]})


@app.get("/api/search")
def api_search():
    q = request.args.get("q", "")
    if not q:
        return jsonify([])
    try:
        return jsonify(analyze.search(q, request.args.get("kind") or None, limit=300))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/sources")
def api_sources():
    rows = db.list_sources(request.args.get("kind") or None, request.args.get("q") or None, limit=500)
    for r in rows:
        r["has_text"] = bool(r.pop("text_path", None))
        r.pop("meta", None)
    return jsonify(rows)


@app.get("/api/sources/<int:sid>/text")
def api_source_text(sid):
    return jsonify(analyze.read_text(sid, request.args.get("start", 0, type=int), 2000) or {"error": "no text"})


@app.get("/api/analysis")
def api_analysis():
    try:
        guests = analyze.guests()[:60]
    except BaseException as e:  # spaCy model missing raises SystemExit
        guests = [{"guest": f"(guests unavailable: {e})", "appearances": 0, "first": "", "last": ""}]
    return jsonify({"entities": analyze.top_entities(request.args.get("label") or None, 60),
                    "guests": guests, "timeline": analyze.timeline()})


@app.get("/api/focus")
def api_focus():
    from .focus import DEFAULT_FOCUS, focus
    return jsonify({"focus": focus(), "default": DEFAULT_FOCUS})


@app.get("/api/settings")
def api_settings_get():
    s = load_settings()
    return jsonify({k: ("••••" if k in SECRET_KEYS and s.get(k) else s.get(k, "")) for k in SETTING_KEYS})


@app.post("/api/settings")
def api_settings_post():
    save_settings(request.json)
    return jsonify({"ok": True})


@app.post("/api/sync/<direction>")
def api_sync(direction):
    path = os.path.join(db.DATA, "shared")
    if direction == "export":
        db.export_jsonl(path)
        return jsonify({"ok": True, "dir": path})
    return jsonify(db.import_jsonl(path))


def _update():
    import subprocess
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    for cmd in (["git", "-C", root, "pull", "--ff-only"],
                [sys.executable, "-m", "pip", "install", "-q", "-r", os.path.join(root, "requirements.txt")]):
        res = subprocess.run(cmd, capture_output=True, text=True)
        print("$", " ".join(cmd[:4]), "\n", res.stdout, res.stderr)
        if res.returncode:
            raise RuntimeError(f"{cmd[0]} failed")
    return {"ok": True, "next": "Stop the GUI server and start it again from the Start menu to load the new code."}


@app.post("/api/update")
def api_update():
    return jsonify({"job": start_job("update code", _update)})


@app.get("/record")
def record_page():
    from . import record
    return record.render()


@app.post("/api/record/compile")
def api_record_compile():
    from . import local_llm, record
    st = local_llm.status()
    if not st["ollama"] or not st["pulled"]:
        return jsonify({"error": f"local model not ready: {st}"}), 400
    era = (request.json or {}).get("era") or None
    return jsonify({"job": start_job("compile the Record", record.compile_summaries, era)})


@app.post("/api/record/snapshot")
def api_record_snapshot():
    from . import record
    return jsonify({"path": record.save_snapshot()})


@app.post("/api/findings/<int:fid>/date")
def api_finding_date(fid):
    try:
        db.set_finding_date(fid, (request.json or {}).get("event_date", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True})


@app.get("/api/autopilot")
def api_autopilot():
    from . import autopilot
    return jsonify(autopilot.status())


@app.post("/api/autopilot/<action>")
def api_autopilot_action(action):
    from . import autopilot, local_llm
    if action == "start":
        st = local_llm.status()
        if not st["ollama"] or not st["pulled"]:
            return jsonify({"error": f"local model not ready: {st}"}), 400
        return jsonify({"started": autopilot.start()})
    if action == "stop":
        autopilot.stop()
        return jsonify({"ok": True})
    return jsonify({"error": "unknown action"}), 400


@app.post("/api/findings/<int:fid>/retract")
def api_finding_retract(fid):
    db.retract_finding(fid, (request.json or {}).get("reason") or "retracted in the GUI")
    return jsonify({"ok": True})


@app.post("/api/findings/<int:fid>/review")
def api_finding_review(fid):
    db.mark_reviewed(fid, bool((request.json or {}).get("reviewed", True)))
    return jsonify({"ok": True})


@app.get("/board")
def board_page():
    return send_file(board.build())


@app.post("/api/shutdown")
def api_shutdown():
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify({"ok": True})


@app.get("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "gui.html"))


def serve(host="127.0.0.1", port=8765):
    load_settings()
    db.connect()
    if os.environ.get("TF_AUTOPILOT_AUTOSTART", "").lower() in ("1", "true", "yes", "on"):
        from . import autopilot

        def _later():  # give Ollama and the MCP server a moment to come up
            time.sleep(20)
            autopilot.start()
        threading.Thread(target=_later, daemon=True).start()
    print(f"nopalintucker GUI on http://{host}:{port}")
    app.run(host=host, port=port, threaded=True, debug=False)
