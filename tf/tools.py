"""The harness's tool surface, defined once. The MCP server (tf/mcp_server.py) publishes these,
and every model (the local one, Claude via the plugin) reaches them through MCP.

Every function takes plain JSON-able args and returns a string, so any model can use it.
The scope rules live here in code where it matters (e.g. no finding without a source URL),
not only in prompts.
"""
import json

from . import analyze, db, osint

MAX = 12000


def _out(obj):
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= MAX else s[:MAX] + f"\n... [truncated; {len(s)} chars total, narrow the query]"


# ------------------------------------------------------------------ tickets

def list_tickets(status: str = "", limit: int = 50) -> str:
    """List investigation tickets (id, status, priority, kind, title). status: open, claimed, stuck, done, wontfix, or empty for all."""
    rows = db.list_tickets(status or None, limit=limit)
    return _out([{k: r[k] for k in ("id", "status", "priority", "kind", "title", "claimed_by", "parent_id")} for r in rows])


def get_ticket(ticket_id: int) -> str:
    """Read one ticket in full, with all findings filed on it."""
    t = db.get_ticket(ticket_id)
    return _out({"ticket": t, "findings": db.list_findings(ticket_id)} if t else f"no ticket #{ticket_id}")


def create_ticket(title: str, body: str, kind: str = "question", priority: int = 2, parent_id: int = 0,
                  worker: str = "mcp") -> str:
    """Open a new ticket for something unresolved. Make the body self-contained: what's known, links, exactly what's needed.
    kind: question, collect, verify, transcribe, research. priority: 1 urgent, 2 normal, 3 whenever."""
    return f"ticket #{db.create_ticket(title, body, kind, priority, worker, parent_id or None)} created"


def claim_ticket(ticket_id: int = 0, worker: str = "mcp") -> str:
    """Claim a ticket to work on (ticket_id=0 claims the next open ticket by priority)."""
    t = db.claim_next(worker, tid=ticket_id or None)
    return _out(t or "nothing claimable")


def resolve_ticket(ticket_id: int, status: str, resolution: str) -> str:
    """Close out a ticket. status: done (answered, with findings), stuck (couldn't answer; say what's missing), wontfix, or open (release it)."""
    if status not in ("done", "stuck", "wontfix", "open"):
        return "status must be done, stuck, wontfix or open"
    db.set_status(ticket_id, status, resolution)
    return f"ticket #{ticket_id} -> {status}"


# ------------------------------------------------------------------ findings

def list_findings(ticket_id: int = 0, limit: int = 100) -> str:
    """List cited findings (claim, quote, source_url, timestamp, confidence), newest first, optionally for one ticket."""
    return _out(db.list_findings(ticket_id or None, limit=limit))


def add_finding(claim: str, source_url: str, event_date: str = "", ticket_id: int = 0, quote: str = "",
                timestamp: str = "", confidence: str = "medium", worker: str = "mcp") -> str:
    """Record a cited finding; it goes straight onto the Record timeline. source_url must be a primary source (clip,
    transcript, archived page, filing), ideally the timestamped link from search_archive. event_date = when it was said or
    happened (YYYY-MM-DD, or YYYY-MM / YYYY if that's all you know); not today's date. quote = exact words only.
    Separate what was said (quote) from interpretation (claim)."""
    try:
        fid = db.add_finding(claim, source_url, ticket_id or None, timestamp or None, quote or None, confidence, worker,
                             event_date or None)
    except ValueError as e:
        return f"rejected: {e}"
    return f"finding #{fid} saved" + ("" if event_date else " (undated: add event_date with date_finding so it lands on the timeline)")


def date_finding(finding_id: int, event_date: str) -> str:
    """Set when a finding's event happened (YYYY-MM-DD, YYYY-MM or YYYY), moving it onto the Record timeline."""
    try:
        db.set_finding_date(finding_id, event_date)
    except ValueError as e:
        return f"rejected: {e}"
    return f"finding #{finding_id} dated {event_date}"


def timeline() -> str:
    """All findings in date order: the backbone of a story."""
    return _out(analyze.timeline())


def record_overview() -> str:
    """The Record (the master timeline): each era with its date range, number of findings, and compiled summary."""
    from . import record
    data = record.build_data()
    return _out({"total_findings": data["total"], "undated": len(data["undated"]),
                 "eras": [{"era": e["title"], "range": e["range"], "findings": len(e["entries"]),
                           "summary": (e.get("summary") or "")[:1500]} for e in data["eras"]]})


# ------------------------------------------------------------------ archive

def search_archive(pattern: str, kind: str = "") -> str:
    """Case-insensitive regex search over every transcript and saved page. Each hit has a link that opens at the timestamp.
    kind filters by source type: youtube, tvnews, podcast, wayback, web, media."""
    try:
        return _out(analyze.search(pattern, kind or None, limit=60))
    except Exception as e:
        return f"search error: {e}"


def list_sources(kind: str = "", query: str = "") -> str:
    """List archived sources (id, kind, title, date, url, has_text). query matches title or URL."""
    rows = db.list_sources(kind or None, query or None, limit=80)
    return _out([{"id": r["id"], "kind": r["kind"], "title": r["title"], "date": r["published"], "url": r["url"],
                  "has_text": bool(r["text_path"])} for r in rows])


def read_source(source_id: int, start_line: int = 0, n_lines: int = 120) -> str:
    """Read a slice of a source's transcript or text (max 400 lines per call)."""
    return _out(analyze.read_text(source_id, start_line, min(n_lines, 400)) or "no text for that source")


def top_entities(label: str = "", limit: int = 40) -> str:
    """Most-mentioned people/orgs/groups/places across the archive (run extract_entities first). label: PERSON, ORG, NORP, GPE, EVENT."""
    return _out(analyze.top_entities(label or None, limit))


def mentions(entity: str) -> str:
    """Which sources mention an entity, most mentions first."""
    return _out(analyze.who_mentions(entity))


def extract_entities() -> str:
    """Run spaCy entity extraction over any sources not processed yet."""
    return f"processed {analyze.ner()} sources"


# ------------------------------------------------------------------ collectors

def list_collectors() -> str:
    """Describe every OSINT collector and its arguments (use with run_collector)."""
    import inspect
    return _out({n: {"args": str(inspect.signature(f)), "doc": (f.__doc__ or "").strip().splitlines()[0]}
                 for n, f in osint.TOOLS.items() if n not in ("exif", "keyframes")})


def run_collector(tool: str, args_json: str = "{}") -> str:
    """Pull new public material into the archive with a collector (see list_collectors), e.g.
    tool="youtube", args_json='{"url": "https://www.youtube.com/watch?v=...", "subs": true, "transcribe": true}'.
    certs/rdap/subdomains are for organization domains only."""
    fn = osint.TOOLS.get(tool)
    if not fn or tool in ("exif", "keyframes"):
        return f"unknown collector {tool!r}; see list_collectors"
    try:
        args = json.loads(args_json or "{}") if isinstance(args_json, str) else dict(args_json)
        return _out(fn(**args))
    except Exception as e:
        return f"collector error: {type(e).__name__}: {e}"


ALL = [list_tickets, get_ticket, create_ticket, claim_ticket, resolve_ticket,
       list_findings, add_finding, date_finding, timeline, record_overview,
       search_archive, list_sources, read_source, top_entities, mentions, extract_entities,
       list_collectors, run_collector]
