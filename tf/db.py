"""SQLite store for tickets, sources and findings.

One file, no ORM, no migrations. If you change the schema, delete data/tuckerfile.db
or write a migration, your call. It's that kind of project.
"""
import json
import os
import sqlite3
import time
import uuid

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = os.environ.get("TF_DATA", os.path.join(ROOT, "data"))
DB_PATH = os.environ.get("TF_DB", os.path.join(DATA, "tuckerfile.db"))

STATUSES = ("open", "claimed", "stuck", "done", "wontfix")
CLAIM_TIMEOUT = 2 * 60 * 60  # claimed tickets go back to the pool after 2h of silence

SCHEMA = """
create table if not exists tickets(
  id integer primary key,
  uid text unique,
  title text not null,
  body text default '',
  kind text default 'question',          -- question | collect | verify | transcribe | research
  status text default 'open',
  priority integer default 2,            -- 1 = urgent, 3 = whenever
  claimed_by text,
  claimed_at real,
  created_by text,
  created_at real,
  updated_at real,
  parent_id integer,
  resolution text
);
create table if not exists sources(
  id integer primary key,
  uid text unique,
  url text unique not null,
  kind text,                             -- tvnews | youtube | wayback | podcast | court | web | media
  title text,
  published text,
  fetched_at real,
  text_path text,                        -- local transcript / extracted text, if any
  meta text                              -- json blob, anything goes
);
create table if not exists findings(
  id integer primary key,
  uid text unique,
  ticket_id integer,
  claim text not null,
  source_url text not null,
  timestamp text,                        -- "00:41:12" or a date, whatever pins it down
  quote text,
  confidence text default 'medium',      -- low | medium | high
  added_by text,
  added_at real
);
create table if not exists record_sections(
  era text primary key,                  -- era key from tf/record.py
  summary text,                          -- model-compiled prose, every sentence cites [#finding_id]
  finding_ids text,                      -- json list of the findings it was compiled from
  model text,
  compiled_at real
);
create table if not exists entities(
  source_id integer,
  label text,
  text text,
  count integer,
  primary key(source_id, label, text)
);
"""


def connect():
    os.makedirs(DATA, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    # migrations (the schema grew after people already had databases)
    cols = {r[1] for r in con.execute("pragma table_info(findings)")}
    if "event_date" not in cols:  # when it happened / was said: YYYY, YYYY-MM or YYYY-MM-DD
        con.execute("alter table findings add column event_date text")
    if "quote_check" not in cols:  # verified | unchecked (mismatched quotes are rejected at the door)
        con.execute("alter table findings add column quote_check text")
    if "reviewed" not in cols:     # 1 = a human filed or checked it; 0 = machine-made, not yet reviewed
        con.execute("alter table findings add column reviewed integer default 1")
    if "retracted" not in cols:    # hidden from the Record and from workers; kept for the audit trail
        con.execute("alter table findings add column retracted text")
    con.commit()
    return con


def now():
    return time.time()


def new_uid():
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------- tickets

def create_ticket(title, body="", kind="question", priority=2, created_by="anon", parent_id=None):
    con = connect()
    t = now()
    cur = con.execute(
        "insert into tickets(uid,title,body,kind,priority,created_by,created_at,updated_at,parent_id)"
        " values(?,?,?,?,?,?,?,?,?)",
        (new_uid(), title, body, kind, priority, created_by, t, t, parent_id),
    )
    con.commit()
    return cur.lastrowid


def get_ticket(tid):
    con = connect()
    row = con.execute("select * from tickets where id=?", (tid,)).fetchone()
    return dict(row) if row else None


def list_tickets(status=None, limit=50):
    con = connect()
    release_stale(con)
    if status:
        rows = con.execute(
            "select * from tickets where status=? order by priority, id limit ?", (status, limit)
        ).fetchall()
    else:
        rows = con.execute("select * from tickets order by status, priority, id limit ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def release_stale(con):
    cutoff = now() - CLAIM_TIMEOUT
    con.execute(
        "update tickets set status='open', claimed_by=null, claimed_at=null, updated_at=?"
        " where status='claimed' and claimed_at < ?",
        (now(), cutoff),
    )
    con.commit()


def claim_next(worker, kind=None, tid=None):
    """Atomically grab the best open ticket (or a specific one). Returns the ticket or None."""
    con = connect()
    release_stale(con)
    con.execute("begin immediate")
    try:
        if tid:
            row = con.execute("select id from tickets where id=? and status in ('open','stuck')", (tid,)).fetchone()
        elif kind:
            row = con.execute(
                "select id from tickets where status='open' and kind=? order by priority, id limit 1", (kind,)
            ).fetchone()
        else:
            row = con.execute("select id from tickets where status='open' order by priority, id limit 1").fetchone()
        if not row:
            con.execute("rollback")
            return None
        t = now()
        con.execute(
            "update tickets set status='claimed', claimed_by=?, claimed_at=?, updated_at=? where id=?",
            (worker, t, t, row["id"]),
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return get_ticket(row["id"])


def set_status(tid, status, resolution=None):
    assert status in STATUSES, f"status must be one of {STATUSES}"
    con = connect()
    if status == "open":
        con.execute(
            "update tickets set status=?, claimed_by=null, claimed_at=null, updated_at=? where id=?",
            (status, now(), tid),
        )
    else:
        con.execute(
            "update tickets set status=?, resolution=coalesce(?, resolution), updated_at=? where id=?",
            (status, resolution, now(), tid),
        )
    con.commit()


# ---------------------------------------------------------------- findings

DATE_RX = __import__("re").compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


def add_finding(claim, source_url, ticket_id=None, timestamp=None, quote=None, confidence="medium", added_by="anon",
                event_date=None, reviewed=True, quote_check=None):
    """The one rule of the project: no source, no finding."""
    if not source_url or not (source_url.startswith("http://") or source_url.startswith("https://")):
        raise ValueError("findings need a primary-source URL (http/https). No source, no finding.")
    if confidence not in ("low", "medium", "high"):
        raise ValueError("confidence must be low, medium or high")
    if event_date and not DATE_RX.match(event_date.strip()):
        raise ValueError("event_date must be YYYY, YYYY-MM or YYYY-MM-DD (when it was said or happened)")
    con = connect()
    cur = con.execute(
        "insert into findings(uid,ticket_id,claim,source_url,timestamp,quote,confidence,added_by,added_at,event_date,"
        "reviewed,quote_check) values(?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_uid(), ticket_id, claim, source_url, timestamp, quote, confidence, added_by, now(),
         (event_date or "").strip() or None, 1 if reviewed else 0, quote_check),
    )
    con.commit()
    return cur.lastrowid


def set_finding_date(fid, event_date):
    if not DATE_RX.match((event_date or "").strip()):
        raise ValueError("event_date must be YYYY, YYYY-MM or YYYY-MM-DD")
    con = connect()
    con.execute("update findings set event_date=? where id=?", (event_date.strip(), fid))
    con.commit()


def retract_finding(fid, reason):
    con = connect()
    con.execute("update findings set retracted=? where id=?", ((reason or "retracted").strip(), fid))
    con.commit()


def mark_reviewed(fid, reviewed=True):
    con = connect()
    con.execute("update findings set reviewed=? where id=?", (1 if reviewed else 0, fid))
    con.commit()


def count_children(parent_id):
    return connect().execute("select count(*) from tickets where parent_id=?", (parent_id,)).fetchone()[0]


def ticket_depth(tid):
    depth, cur = 0, tid
    con = connect()
    while cur and depth < 20:
        row = con.execute("select parent_id from tickets where id=?", (cur,)).fetchone()
        cur = row["parent_id"] if row else None
        depth += 1
    return depth


def list_findings(ticket_id=None, limit=500):
    con = connect()
    if ticket_id:
        rows = con.execute("select * from findings where ticket_id=? and retracted is null order by id", (ticket_id,)).fetchall()
    else:
        rows = con.execute("select * from findings where retracted is null order by id desc limit ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- sources

def upsert_source(url, kind, title=None, published=None, text_path=None, meta=None):
    con = connect()
    existing = con.execute("select id from sources where url=?", (url,)).fetchone()
    m = json.dumps(meta or {}, default=str)
    if existing:
        con.execute(
            "update sources set kind=coalesce(?,kind), title=coalesce(?,title), published=coalesce(?,published),"
            " text_path=coalesce(?,text_path), meta=?, fetched_at=? where id=?",
            (kind, title, published, text_path, m, now(), existing["id"]),
        )
        sid = existing["id"]
    else:
        cur = con.execute(
            "insert into sources(uid,url,kind,title,published,fetched_at,text_path,meta) values(?,?,?,?,?,?,?,?)",
            (new_uid(), url, kind, title, published, now(), text_path, m),
        )
        sid = cur.lastrowid
    con.commit()
    return sid


def list_sources(kind=None, q=None, limit=100):
    con = connect()
    sql, args = "select * from sources where 1=1", []
    if kind:
        sql += " and kind=?"
        args.append(kind)
    if q:
        sql += " and (title like ? or url like ?)"
        args += [f"%{q}%", f"%{q}%"]
    sql += " order by published desc, id desc limit ?"
    args.append(limit)
    return [dict(r) for r in con.execute(sql, args).fetchall()]


def get_source(sid):
    row = connect().execute("select * from sources where id=?", (sid,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- sync (for many VMs)

def export_jsonl(outdir):
    """Dump everything to JSONL so workers can share state through a git repo / shared drive."""
    os.makedirs(outdir, exist_ok=True)
    con = connect()
    for table in ("tickets", "sources", "findings"):
        with open(os.path.join(outdir, f"{table}.jsonl"), "w", encoding="utf-8") as f:
            for r in con.execute(f"select * from {table}"):
                d = dict(r)
                d.pop("id", None)  # local ids don't travel; uids do
                if table == "sources":
                    d.pop("text_path", None)
                f.write(json.dumps(d, ensure_ascii=False) + "\n")


def import_jsonl(indir):
    """Merge someone else's export. Tickets: newest updated_at wins. Findings/sources: insert if new."""
    con = connect()
    counts = {}
    for table in ("sources", "tickets", "findings"):
        path = os.path.join(indir, f"{table}.jsonl")
        if not os.path.exists(path):
            continue
        n = 0
        for line in open(path, encoding="utf-8"):
            d = json.loads(line)
            cols = list(d.keys())
            if table == "tickets":
                cur = con.execute("select updated_at from tickets where uid=?", (d["uid"],)).fetchone()
                if cur and (cur["updated_at"] or 0) >= (d.get("updated_at") or 0):
                    continue
                if cur:
                    sets = ",".join(f"{c}=?" for c in cols if c != "uid")
                    con.execute(f"update tickets set {sets} where uid=?", [d[c] for c in cols if c != "uid"] + [d["uid"]])
                    n += 1
                    continue
            elif table == "sources":
                if con.execute("select 1 from sources where uid=? or url=?", (d["uid"], d["url"])).fetchone():
                    continue
            else:
                if con.execute("select 1 from findings where uid=?", (d["uid"],)).fetchone():
                    continue
            con.execute(
                f"insert into {table}({','.join(cols)}) values({','.join('?' * len(cols))})", [d[c] for c in cols]
            )
            n += 1
        counts[table] = n
    con.commit()
    return counts
