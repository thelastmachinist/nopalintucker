"""Autopilot: the local model works the queue forever, one ticket at a time.

    claim a ticket ─▶ research with the tools ─▶ file cited findings ─▶ resolve
          ▲                                                              │
          └──── fresh memory (new conversation, nothing carried over) ◀──┘
    queue empty? ─▶ read the Record, write a few new tickets for its gaps ─▶ continue

Guardrails for running unattended:
  - every ticket starts from a clean context; the only memory is the database
  - errors mark the ticket stuck and the loop carries on; stuck tickets are left for humans
  - new tickets: only when the queue is empty, at most TF_AUTOPILOT_NEW per round and TF_AUTOPILOT_DAILY_NEW per day,
    duplicates rejected; child tickets are capped per ticket and by depth (tf/tools.py)
  - everything it files is marked unreviewed, and quotes are checked against the source text
  - the Record's era summaries are recompiled every TF_AUTOPILOT_RECOMPILE finished tickets
"""
import collections
import json
import os
import threading
import time

from . import db, local_llm, record

WORKER = "autopilot"
LOG = collections.deque(maxlen=500)
STATE = {"running": False, "current": None, "done": 0, "stuck": 0, "created": 0, "errors": 0,
         "started": None, "last_event": None, "phase": "stopped"}
_thread = None
_stop = threading.Event()
_created_today = {"day": None, "n": 0}


def emit(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    LOG.append(line)
    STATE["last_event"] = line
    print(line)


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


GEN_PROMPT = """You plan research for nopalintucker, a crowdsourced public-records investigation.
Investigation focus: {focus}
Findings feed the Record, a master timeline.

Current state of the Record:
{overview}

Existing tickets (don't duplicate these):
{titles}

Propose up to {n} NEW tickets that move the investigation forward on its focus: specific companies, investors,
deals, filings, officers, sponsors or money flows to pin down, especially leads raised by existing findings and
ticket resolutions. Each ticket must be ONE specific question that cited findings can answer from public records
(filings, registries, official pages, court records, business reporting). No "collect everything" tickets, no
broadcasts or opinions unless tied to a business relationship. Public record only: no personal contact details,
home addresses, family members' private lives, private accounts or private individuals.

Reply with JSON only: {{"tickets": [{{"title": "...", "body": "what's known, where to look, exactly what to find", \
"kind": "research|verify", "priority": 1|2|3}}]}}"""


def generate_tickets():
    day = time.strftime("%Y-%m-%d")
    if _created_today["day"] != day:
        _created_today.update(day=day, n=0)
    room = min(_env_int("TF_AUTOPILOT_NEW", 3), _env_int("TF_AUTOPILOT_DAILY_NEW", 40) - _created_today["n"])
    if room <= 0:
        emit("daily new-ticket limit reached; idling")
        return 0
    data = record.build_data()
    overview = json.dumps({"findings": data["total"], "undated": len(data["undated"]),
                           "eras": [{"era": e["title"], "range": e["range"], "findings": len(e["entries"])}
                                    for e in data["eras"]]}) if data["total"] else "empty: no findings yet"
    titles = "\n".join(f"- [{t['status']}] {t['title']}" for t in db.list_tickets(limit=300)) or "(none)"
    STATE["phase"] = "planning new tickets"
    emit("queue empty: planning new tickets from the Record's gaps")
    from .focus import focus
    raw = local_llm._ollama_chat([{"role": "user", "content": GEN_PROMPT.format(focus=focus(), overview=overview,
                                                                               titles=titles, n=room)}],
                                 fmt="json")["content"]
    try:
        items = json.loads(raw).get("tickets", [])
    except (json.JSONDecodeError, AttributeError):
        emit("couldn't parse the model's ticket plan; will retry later")
        return 0
    from . import tools
    made = 0
    for it in items[:room]:
        if not isinstance(it, dict) or not it.get("title") or not it.get("body"):
            continue
        res = tools.create_ticket(str(it["title"])[:200], str(it["body"])[:2000], str(it.get("kind") or "research"),
                                  int(it.get("priority") or 2) if str(it.get("priority")) in ("1", "2", "3") else 2, 0, WORKER)
        emit(f"  {res}: {it['title'][:90]}")
        if res.startswith("ticket #"):
            made += 1
    _created_today["n"] += made
    STATE["created"] += made
    return made


def run(stop=None):
    stop = stop or _stop
    STATE.update(running=True, started=time.time(), phase="starting")
    emit("autopilot started")
    findings_at_compile = len(db.list_findings(limit=100000))
    idle = 0
    while not stop.is_set():
        try:
            st = local_llm.status()
            if not (st["ollama"] and st["pulled"]):
                STATE["phase"] = "waiting for the local model"
                emit(f"local model not ready ({st.get('error') or st}); retrying in 60s")
                stop.wait(60)
                continue
            t = db.claim_next(WORKER)
            if not t:
                made = generate_tickets()
                if not made:
                    idle = min(idle + 1, 6)
                    STATE["phase"] = "idle"
                    stop.wait(60 * idle)  # back off: 1, 2, ... 6 minutes
                continue
            idle = 0
            STATE.update(current={"id": t["id"], "title": t["title"]}, phase=f"working #{t['id']}")
            emit(f"🎟️  #{t['id']} {t['title']}")
            t0 = time.time()
            try:
                # fresh memory: work_ticket starts a brand-new conversation; nothing carries over between tickets
                res = local_llm.work_ticket(t, WORKER, emit)
            except Exception as e:
                STATE["errors"] += 1
                db.set_status(t["id"], "stuck", f"autopilot error: {type(e).__name__}: {str(e)[:300]}")
                res = db.get_ticket(t["id"])
                emit(f"  ⚠️  error: {type(e).__name__}: {str(e)[:200]}")
            STATE["done" if res["status"] == "done" else "stuck"] += 1
            emit(f"  → #{t['id']} {res['status']} in {int(time.time() - t0)}s: {(res.get('resolution') or '')[:160]}")
            STATE["current"] = None
            n_findings = len(db.list_findings(limit=100000))
            if n_findings > findings_at_compile:  # new findings: bring the Record's summaries up to date (~10 s)
                STATE["phase"] = "updating the Record"
                emit(f"  📜 {n_findings - findings_at_compile} new finding(s): updating the Record")
                try:
                    record.compile_summaries(emit=emit)
                except Exception as e:
                    emit(f"  record compile failed: {e}")
                findings_at_compile = n_findings
        except Exception as e:  # never let one bad iteration kill the loop
            STATE["errors"] += 1
            emit(f"⚠️  loop error: {type(e).__name__}: {e}")
            stop.wait(30)
    STATE.update(running=False, current=None, phase="stopped")
    emit("autopilot stopped")


def start():
    global _thread
    if _thread and _thread.is_alive():
        return False
    _stop.clear()
    _thread = threading.Thread(target=run, args=(_stop,), daemon=True, name="autopilot")
    _thread.start()
    return True


def stop():
    _stop.set()
    STATE["phase"] = "stopping after the current step"
    emit("stop requested (finishes the current step first)")


def status():
    return {**STATE, "log": list(LOG)[-80:], "created_today": _created_today["n"]}
