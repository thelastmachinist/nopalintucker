"""A Claude worker that claims tickets, digs through the archive, files cited findings,
and opens new tickets for whatever it can't figure out.

Runs on your machine/VM with your own API key (ANTHROPIC_API_KEY, or `ant auth login`).
Uses the Anthropic SDK's tool runner (beta) plus Anthropic's server-side web search/fetch.
"""
import json
import os
import socket

import anthropic
from anthropic import beta_tool

from . import analyze, db, osint

MODEL = os.environ.get("TF_MODEL", "claude-opus-5-5")
MAX_RESULT = 15000

SYSTEM = """You are a research worker on Tuckerfile, a crowdsourced public-records investigation into \
Tucker Carlson's career: what he has said on air and in print, who he has platformed, and the \
organizations and money around his media ventures. A particular focus is documenting antisemitic \
rhetoric, conspiracy theories and the people he amplifies, accurately and with full context.

You work one ticket at a time. Rules:
1. No source, no finding. Every finding needs a primary-source URL and an event_date (when it was said or \
happened), because findings make up the Record, the master timeline. Sources: broadcast clip, transcript, archived \
page, court filing, corporate/nonprofit filing. Add a timestamp for audio/video. Quote exactly; never \
paraphrase inside the quote field.
2. Be fair and precise. Separate what was said (quote) from your interpretation (claim). Include the \
surrounding context when it changes the meaning. If a guest said it and Carlson didn't push back, say \
exactly that; don't attribute the guest's words to him. Mark confidence honestly.
3. Public record only. Do not look up or record personal contact details, home addresses, family \
members, private accounts, or anything about private individuals (staff, relatives, random social media \
users). Public figures' public statements and public roles are in scope.
4. When you hit something you can't resolve (an unclear reference, a clip you can't find, a claim that \
needs a second source), open a new ticket with a precise, self-contained description and link it to \
your current ticket as parent. Small, concrete tickets are best.
5. Finish by calling resolve_ticket: 'done' if the question is answered with findings, 'stuck' if not \
(explain what you tried and what is missing).
6. Use run_collector to pull new material into the archive (transcripts, archived pages, filings), then \
search_archive/read_source to read it. web_search/web_fetch are for finding primary sources; still cite \
the primary source, not a summary of it."""


def _clip(obj):
    s = json.dumps(obj, ensure_ascii=False, default=str) if not isinstance(obj, str) else obj
    return s if len(s) <= MAX_RESULT else s[:MAX_RESULT] + f"\n... [truncated, {len(s)} chars total]"


def make_tools(worker, ticket_id):
    @beta_tool
    def search_archive(pattern: str, kind: str = "") -> str:
        """Regex-search every transcript and page in the local archive. Returns citeable hits with links.

        Args:
            pattern: Case-insensitive regex, e.g. "globalist|soros".
            kind: Optional source kind filter: youtube, tvnews, wayback, podcast, web, court.
        """
        return _clip(analyze.search(pattern, kind or None, limit=60))

    @beta_tool
    def list_sources(kind: str = "", query: str = "") -> str:
        """List archived sources (id, title, date, url, has_text).

        Args:
            kind: Optional kind filter (youtube, tvnews, wayback, podcast, web, court, filing, nonprofit, news, infra).
            query: Optional substring to match in title or URL.
        """
        rows = db.list_sources(kind or None, query or None, limit=80)
        return _clip([{"id": r["id"], "kind": r["kind"], "title": r["title"], "date": r["published"],
                       "url": r["url"], "has_text": bool(r["text_path"])} for r in rows])

    @beta_tool
    def read_source(source_id: int, start_line: int = 0, n_lines: int = 120) -> str:
        """Read a slice of a source's transcript/text.

        Args:
            source_id: Source id from list_sources or search_archive.
            start_line: First line to read.
            n_lines: How many lines (max 400).
        """
        return _clip(analyze.read_text(source_id, start_line, min(n_lines, 400)) or "no text for that source")

    @beta_tool
    def run_collector(tool: str, args_json: str = "{}") -> str:
        """Run an OSINT collector to pull new public material into the archive.

        Tools and their main args:
        tvnews(query, collection, rows, captions) | wayback(url_pattern, frm, to, limit, fetch) | preserve(url) |
        page(url) | youtube(url, limit, subs, transcribe) | podcast(feed_url, limit, transcribe) | transcribe(path_or_url) [Parakeet ASR] |
        gdelt(query, start, end) | courts(query, kind) | edgar(query, forms, start, end) |
        nonprofits(query, filings) | fec(query) | littlesis(name) | wikidata(name) |
        certs(domain) | rdap(domain) | subdomains(domain, tool) — the last three for organization domains only.

        Args:
            tool: Collector name from the list above.
            args_json: JSON object of keyword arguments, e.g. {"url": "https://...", "subs": true}.
        """
        fn = osint.TOOLS.get(tool)
        if not fn or tool in ("exif", "keyframes"):
            return f"unknown collector {tool!r}"
        try:
            return _clip(fn(**json.loads(args_json or "{}")))
        except Exception as e:
            return f"collector error: {type(e).__name__}: {e}"

    @beta_tool
    def add_finding(claim: str, source_url: str, event_date: str = "", quote: str = "", timestamp: str = "",
                    confidence: str = "medium") -> str:
        """Record a cited finding on the current ticket. It goes onto the Record timeline.

        Args:
            claim: One or two sentences: what this shows, stated carefully.
            source_url: Primary-source URL (ideally the timestamped link from search_archive).
            event_date: When it was said or happened: YYYY-MM-DD (or YYYY-MM / YYYY). Not today's date.
            quote: Exact words, if it's a quote.
            timestamp: HH:MM:SS for audio/video, or a date.
            confidence: low, medium or high.
        """
        try:
            from . import tools as T
            return T.add_finding(claim, source_url, event_date, ticket_id, quote, timestamp, confidence, worker)
        except ValueError as e:
            return f"rejected: {e}"

    @beta_tool
    def create_ticket(title: str, body: str, kind: str = "question", priority: int = 2) -> str:
        """Open a new ticket for something you couldn't resolve. It becomes a child of the current ticket.

        Args:
            title: Short, specific title.
            body: Self-contained description: what's known, links, exactly what's needed.
            kind: question, collect, verify, transcribe or research.
            priority: 1 urgent, 2 normal, 3 whenever.
        """
        tid = db.create_ticket(title, body, kind, priority, worker, ticket_id)
        return f"ticket #{tid} created"

    @beta_tool
    def resolve_ticket(status: str, resolution: str) -> str:
        """Close out the current ticket.

        Args:
            status: done (answered, with findings) or stuck (couldn't answer; explain).
            resolution: Summary of what was found or what's missing.
        """
        if status not in ("done", "stuck"):
            return "status must be done or stuck"
        db.set_status(ticket_id, status, resolution)
        return f"ticket #{ticket_id} marked {status}"

    return [search_archive, list_sources, read_source, run_collector, add_finding, create_ticket, resolve_ticket]


SERVER_TOOLS = [
    {"type": "web_search_20260209", "name": "web_search", "max_uses": 8},
    {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 8},
]


def work_ticket(ticket, worker, max_iterations=40, verbose=True):
    from .focus import focus
    client = anthropic.Anthropic()
    tools = make_tools(worker, ticket["id"]) + SERVER_TOOLS
    prior = db.list_findings(ticket["id"])
    msg = (f"Ticket #{ticket['id']} [{ticket['kind']}] {ticket['title']}\n\n{ticket['body']}\n\n"
           f"Existing findings on this ticket: {json.dumps(prior, default=str) if prior else 'none'}")
    kwargs = dict(model=MODEL, max_tokens=16000, system=SYSTEM + "\n\nCurrent investigation focus (takes precedence "
                  "over the general description above): " + focus(), tools=tools,
                  messages=[{"role": "user", "content": msg}],
                  output_config={"effort": "high"}, max_iterations=max_iterations)
    def messages():
        # Server-side fallback: if a turn gets declined, the API retries on a fallback model.
        # Older SDKs / accounts may reject the param; then run without it.
        got_any = False
        try:
            runner = client.beta.messages.tool_runner(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            for m in runner:
                got_any = True
                yield m
        except (TypeError, anthropic.BadRequestError) as e:
            if got_any:
                raise
            print(f"  (fallbacks unavailable: {str(e)[:120]}; running without)")
            yield from client.beta.messages.tool_runner(**kwargs)

    last = None
    for message in messages():
        last = message
        if verbose:
            for b in message.content:
                if b.type == "text" and b.text.strip():
                    print(f"  🤖 {b.text.strip()[:400]}")
                elif b.type == "tool_use":
                    print(f"  🔧 {b.name}({json.dumps(b.input)[:160]})")
                elif b.type == "server_tool_use":
                    print(f"  🌐 {b.name}({json.dumps(b.input)[:160]})")

    t = db.get_ticket(ticket["id"])
    if t["status"] == "claimed":  # model stopped without resolving
        why = getattr(last, "stop_reason", "?")
        db.set_status(ticket["id"], "stuck", f"worker {worker} ended without resolving (stop_reason={why})")
    return db.get_ticket(ticket["id"])


def loop(worker=None, kind=None, once=False, tid=None):
    worker = worker or f"agent@{socket.gethostname()}"
    while True:
        t = db.claim_next(worker, kind=kind, tid=tid)
        if not t:
            print("no open tickets. go make some: python harness.py ticket new ...")
            return
        print(f"\n🎟️  #{t['id']} {t['title']}")
        res = work_ticket(t, worker)
        print(f"  → {res['status']}: {res.get('resolution') or ''}")
        if once or tid:
            return
