"""The harness's tool surface, defined once. The MCP server (tf/mcp_server.py) publishes these,
and every model (the local one, Claude via the plugin) reaches them through MCP.

Every function takes plain JSON-able args and returns a string, so any model can use it.
The rules that matter are enforced here in code, not only in prompts:
  - no finding without a primary-source URL and a date check
  - a quote must actually appear in the source text when we can check it
  - findings made through these tools (i.e. by models) are marked unreviewed
  - child tickets are capped so an unattended loop can't explode the queue
"""
import difflib
import json
import os
import re

from . import analyze, db, osint

MAX = int(os.environ.get("TF_TOOL_CHARS", "12000"))
MAX_CHILDREN = 5
MAX_DEPTH = 4

# Channels that originally publish the subject's own words (his shows, his networks, his employers). Quoting a person
# from a video on any other channel needs an explicit, visible override. Add guests' own shows etc. via TF_PRIMARY_CHANNELS.
PRIMARY_CHANNELS = ["Tucker Carlson", "Tucker Carlson Network", "TCN", "Fox News", "Fox News Channel", "FOX News",
                    "Fox Business", "The Daily Caller", "Daily Caller", "MSNBC", "CNN", "PBS", "C-SPAN", "NBC News",
                    "CBS News", "ABC News", "Fox News Archive"]


def primary_channels():
    extra = [c.strip() for c in os.environ.get("TF_PRIMARY_CHANNELS", "").split(",") if c.strip()]
    return [c.lower() for c in PRIMARY_CHANNELS + extra]


def _video_channel(url):
    base = re.sub(r"(&t=\d+s|#start/.*)$", "", url)
    row = db.connect().execute("select kind, meta from sources where url in (?, ?)", (url, base)).fetchone()
    if not row or row["kind"] not in ("youtube", "podcast", "media"):
        return None, False
    try:
        meta = json.loads(row["meta"] or "{}")
    except ValueError:
        meta = {}
    return meta.get("channel") or "", True


def _out(obj):
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= MAX else s[:MAX] + f"\n... [truncated; {len(s)} chars total, narrow the query]"


def _source_id(url):
    row = db.connect().execute("select id, text_path from sources where url=?", (url,)).fetchone()
    return (row["id"], bool(row["text_path"])) if row else (None, False)


# ------------------------------------------------------------------ tickets

def list_tickets(status: str = "", limit: int = 50) -> str:
    """List investigation tickets (id, status, priority, kind, title). status: open, claimed, stuck, done, wontfix, or empty for all."""
    rows = db.list_tickets(status or None, limit=limit)
    return _out([{k: r[k] for k in ("id", "status", "priority", "kind", "title", "claimed_by", "parent_id")} for r in rows])


def get_ticket(ticket_id: int) -> str:
    """Read one ticket in full, with all findings filed on it."""
    t = db.get_ticket(ticket_id)
    return _out({"ticket": t, "findings": db.list_findings(ticket_id)} if t else f"no ticket #{ticket_id}")


def _similar_open_ticket(title):
    """Near-identical title among open/claimed tickets. Different numbers (part 2, 2019 vs 2020, ep 87) = different ticket."""
    norm = lambda s: re.sub(r"[^a-z0-9 ]", "", s.lower())
    nums = lambda s: set(re.findall(r"\d+", s))
    for t in db.list_tickets(limit=5000):
        if (t["status"] in ("open", "claimed") and nums(t["title"]) == nums(title)
                and difflib.SequenceMatcher(None, norm(t["title"]), norm(title)).ratio() > 0.88):
            return t
    return None


def create_ticket(title: str, body: str, kind: str = "question", priority: int = 2, parent_id: int = 0,
                  worker: str = "mcp") -> str:
    """Open a new ticket for something unresolved. Make the body self-contained: what's known, links, exactly what's needed.
    kind: question, collect, verify, transcribe, research. priority: 1 urgent, 2 normal, 3 whenever.
    parent_id: the ticket this came out of (max 5 children per ticket, 4 levels deep)."""
    if parent_id:
        if db.count_children(parent_id) >= MAX_CHILDREN:
            return f"rejected: ticket #{parent_id} already has {MAX_CHILDREN} child tickets; finish or resolve instead"
        if db.ticket_depth(parent_id) >= MAX_DEPTH:
            return "rejected: ticket chain is too deep; note the open question in your resolution instead"
    dup = _similar_open_ticket(title)
    if dup:
        return f"rejected: ticket #{dup['id']} already covers this ({dup['title']!r})"
    return f"ticket #{db.create_ticket(title, body, kind, priority, worker, parent_id or None)} created"


def claim_ticket(ticket_id: int = 0, worker: str = "mcp") -> str:
    """Claim a ticket to work on (ticket_id=0 claims the next open ticket by priority). If it's already claimed by you,
    that's fine: just work it."""
    if ticket_id:
        cur = db.get_ticket(ticket_id)
        if cur and cur["status"] == "claimed":
            who = "you" if cur["claimed_by"] == worker else cur["claimed_by"]
            return f"ticket #{ticket_id} is already claimed by {who}; " + (
                "go ahead and work it (don't claim again)." if who == "you" else "pick another ticket.")
    t = db.claim_next(worker, tid=ticket_id or None)
    return _out(t or "nothing claimable")


def resolve_ticket(ticket_id: int, status: str, resolution: str) -> str:
    """Close out a ticket. status: done (answered, with findings), stuck (couldn't answer; say what's missing), wontfix, or open (release it)."""
    if status not in ("done", "stuck", "wontfix", "open"):
        return "status must be done, stuck, wontfix or open"
    if status == "done" and not db.list_findings(ticket_id):
        return ("rejected: no findings are filed on this ticket, so it isn't done. File findings with add_finding, or "
                "resolve it as \"stuck\" and say what's missing.")
    db.set_status(ticket_id, status, resolution)
    return f"ticket #{ticket_id} -> {status}"


# ------------------------------------------------------------------ findings

def list_findings(ticket_id: int = 0, limit: int = 100) -> str:
    """List cited findings (claim, quote, source_url, event_date, confidence), newest first, optionally for one ticket."""
    return _out(db.list_findings(ticket_id or None, limit=limit))


def _words(s):
    s = re.sub(r"\[[0-9?:]+\]", " ", s or "")
    return re.findall(r"[a-z0-9']+", s.lower().replace("’", "'"))


def source_text(source_url):
    """The text we have (or can fetch) for a source URL, or None."""
    base = re.sub(r"(&t=\d+s|#start/.*)$", "", source_url)
    con = db.connect()
    row = con.execute("select text_path from sources where url in (?, ?) and text_path is not null", (source_url, base)).fetchone()
    text = None
    if row and row["text_path"] and os.path.exists(row["text_path"]):
        text = open(row["text_path"], encoding="utf-8", errors="replace").read()
    elif "youtube.com" not in base and "youtu.be" not in base:
        try:
            path = osint._fetch_page_text(base, "qc_" + base)
            if path:
                text = open(path, encoding="utf-8", errors="replace").read()
                db.upsert_source(base, "web", base, None, path, {})
        except Exception:
            text = None
    if text and ("Undeclared Automated Tool" in text or "Request Rate Threshold Exceeded" in text):
        return None   # an SEC block page is not the document (set a contact User-Agent in Settings)
    return text


# Records and the entities' own channels; anything else (Wikipedia, news, blogs) is capped at medium confidence.
PRIMARY_HOSTS = ["sec.gov", "courtlistener.com", "uscourts.gov", "opencorporates.com", "uspto.gov", "fec.gov",
                 "irs.gov", "propublica.org", "archive.org", "tuckercarlson.com", "dailycaller.com", "foxnews.com",
                 "youtube.com", "sos.state", "sunbiz.org", "delaware.gov", "maine.gov", "littlesis.org"]

_NAME_STOP = {"The", "A", "An", "In", "On", "At", "By", "For", "Of", "And", "He", "She", "It", "They", "His", "Her",
              "Their", "This", "That", "These", "According", "January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December", "Inc", "LLC", "Corp", "Co", "Ltd",
              "Mr", "Ms", "Mrs", "Dr", "SEC", "US", "U.S", "American", "Form", "Filing",
              # roles and titles aren't entities ("Executive Officer, Director and Promoter of ...")
              "Executive", "Officer", "Officers", "Director", "Directors", "Promoter", "Chairman", "Chair", "President",
              "Founder", "Co-founder", "Cofounder", "CEO", "CFO", "COO", "Member", "Manager", "Managing", "Partner",
              "General", "Owner", "Investor", "Board", "Agent", "Registered", "Secretary", "Treasurer", "Host",
              "Editor", "Chief", "Vice", "Senior", "Contributor", "Shareholder", "Majority", "Minority"}


def _names(claim):
    """Proper names in a claim (multi-word capitalized phrases and single distinctive names), minus parenthetical
    abbreviations like (TCN) and generic words. Deliberately simple: it only has to catch claims about entities the
    source never mentions."""
    c = re.sub(r"\([A-Z]{2,6}\)", " ", claim or "")
    c = re.sub(r'["\u201c\u201d]', " ", c)
    found = []
    for m in re.finditer(r"\b([A-Z][a-zA-Z&'.-]+(?:\s+&?\s*[A-Z][a-zA-Z&'.-]+)*)", c):
        # split each capitalized run at role/stop words, so "Executive Officer Daily Caller" -> "Daily Caller"
        chunk = []
        for w in m.group(1).split() + [None]:
            if w is None or w.strip(",.'") in _NAME_STOP:
                name = " ".join(chunk).strip(" .,'-")
                if len(name) >= 4 and name not in found:
                    found.append(name)
                chunk = []
            else:
                chunk.append(w)
    return found


def verify_quote(source_url, quote, text=None):
    """'verified' if the quote's words appear in the source text, 'mismatch' if we have the text and they don't,
    'unchecked' if there's no text to check against. Fuzzy on purpose: auto-captions are messy."""
    if not quote:
        return None
    text = text if text is not None else source_text(source_url)
    if not text:
        return "unchecked"
    q, t = _words(quote), _words(text)
    if len(q) < 4:
        return "verified" if " ".join(q) in " ".join(t) else "mismatch"
    grams = lambda w, n=3: {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
    qg = grams(q)
    hit = len(qg & grams(t)) / max(1, len(qg))
    return "verified" if hit >= 0.8 else "mismatch"


def add_finding(claim: str, source_url: str, event_date: str = "", ticket_id: int = 0, quote: str = "",
                timestamp: str = "", confidence: str = "medium", worker: str = "mcp") -> str:
    """Record a cited finding; it goes straight onto the Record timeline. source_url must be a primary source (clip,
    transcript, archived page, filing), ideally the timestamped link from search_archive. event_date = when it was said or
    happened (YYYY-MM-DD, or YYYY-MM / YYYY if that's all you know); not today's date. quote = exact words copied from
    the source (REQUIRED, 6+ words): the excerpt that supports the claim. It is checked against the source text, and
    the source must be openable. Every name in the claim must appear in the source. No trivial findings ("X is a
    company"): state a role, ownership, transaction, investment, filing or date that matters to the focus."""
    # primary sources only for what people said on video
    # Only a person can add a channel to the original-publisher list (Settings), so an unattended model can't wave a
    # commentary channel through.
    channel, is_video = _video_channel(source_url)
    note = ""
    if is_video and channel is not None and channel.lower() not in primary_channels():
        return (f"rejected: this video is from the channel {channel!r}, which isn't a known original publisher (the "
                f"subject's own shows/networks). Re-uploads, commentary and reaction channels are not primary sources. "
                f"Use youtube_search and pick a result with original_publisher=true, then collect_video it. If {channel!r} "
                f"really is the original publisher (e.g. the guest's own show), create_ticket asking a person to add it "
                f"to the original-publisher list in Settings.")
    # no duplicates
    norm = lambda s: re.sub(r"[^a-z0-9 ]", "", (s or "").lower())
    for f in db.list_findings(limit=5000):
        if (re.sub(r"(&t=\d+s|#start/.*)$", "", f["source_url"]) == re.sub(r"(&t=\d+s|#start/.*)$", "", source_url)
                and difflib.SequenceMatcher(None, norm(f["claim"]), norm(claim)).ratio() > 0.85):
            return f"rejected: finding #{f['id']} already records this from the same source"
    text = source_text(source_url)
    # model findings must prove themselves: an openable source and an exact supporting excerpt that checks out
    if not text:
        return ("rejected: couldn't open this source to check it (bad, blocked or made-up URL, or a video without a "
                "transcript). Use a URL from your search results, collect_page / collect_video it first, then cite it.")
    if len(_words(quote)) < 6:
        return ("rejected: quote is required: copy an exact excerpt (a sentence or two, 6+ words) from the source that "
                "supports the claim. Read it with read_source / search_archive first.")
    # grounding: every company/person/organization named in the claim must appear in the source
    if text:
        flat = re.sub(r"\s+", " ", text.lower())   # XML/forms split names across lines (first/last name fields)
        missing = [n for n in _names(claim) if re.sub(r"\s+", " ", n.lower()) not in flat]
        if missing:
            return (f"rejected: the source doesn't mention {', '.join(repr(m) for m in missing)}. Only claim what this "
                    f"source actually shows; find a source that names them (or drop them from the claim).")
    # secondary sources (encyclopedias, news, aggregators) top out at medium; primary records can be high
    host = re.sub(r"^www\.", "", (re.match(r"https?://([^/]+)", source_url) or [None, ""])[1].lower())
    if confidence == "high" and not any(host == d or host.endswith("." + d) for d in PRIMARY_HOSTS):
        confidence = "medium"
    check = verify_quote(source_url, quote, text) if quote else None
    if check == "mismatch":
        return ("rejected: that quote isn't in the source text. Copy the exact words from read_source/search_archive "
                "(or leave quote empty and describe it in the claim).")
    # words in quotation marks inside the claim must be real words from the source too
    for phrase in re.findall(r'["“]([^"”]{3,200})["”]', claim or ""):
        if len(_words(phrase)) >= 2 and verify_quote(source_url, phrase, text) == "mismatch":
            return (f"rejected: the claim puts \"{phrase}\" in quotation marks, but those words are not in the source. "
                    "Use the exact words, or drop the quotation marks and paraphrase.")
    try:
        fid = db.add_finding(claim + note, source_url, ticket_id or None, timestamp or None, quote or None, confidence,
                             worker, event_date or None, reviewed=False, quote_check=check)
    except ValueError as e:
        return f"rejected: {e}"
    note = "" if event_date else " (undated: add event_date with date_finding so it lands on the timeline)"
    return f"finding #{fid} saved (quote {check})" + note if check else f"finding #{fid} saved" + note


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
    """Case-insensitive regex search over every transcript and saved page in the archive. Each hit has a link that opens
    at the timestamp. kind filters by source type: youtube, tvnews, podcast, wayback, web, media."""
    try:
        return _out(analyze.search(pattern, kind or None, limit=40))
    except Exception as e:
        return f"search error: {e}"


def list_sources(kind: str = "", query: str = "") -> str:
    """List archived sources (id, kind, title, date, url, has_text). query matches title or URL."""
    rows = db.list_sources(kind or None, query or None, limit=60)
    return _out([{"id": r["id"], "kind": r["kind"], "title": r["title"], "date": r["published"], "url": r["url"],
                  "has_text": bool(r["text_path"])} for r in rows])


def read_source(source_id: int, start_line: int = 0, n_lines: int = 100) -> str:
    """Read a slice of a source's transcript or text (max 300 lines per call). Page through long ones with start_line."""
    res = analyze.read_text(source_id, start_line, min(n_lines, 300))
    if res:
        return _out(res)
    s = db.get_source(source_id)
    why = ""
    if s:
        try:
            why = json.loads(s.get("meta") or "{}").get("transcript_error", "")
        except ValueError:
            pass
    if not s:
        return (f"there is no source #{source_id}. Source ids come from list_sources or from search/collect results "
                f"(field 'source_id'); they are not SEC CIK numbers.")
    if s.get("kind") in ("youtube", "podcast", "media"):
        return (f"no transcript for source #{source_id}" + (f" ({why})" if why else "") + ". Don't retry. Try another "
                "upload (original_publisher=true), the podcast feed, or a transcript page (web_search + collect_page).")
    return f"no text saved for source #{source_id} yet: collect_page(\"{s['url']}\") first, then read_source again."


def top_entities(label: str = "", limit: int = 40) -> str:
    """Most-mentioned people/orgs/groups/places across the archive (run extract_entities first). label: PERSON, ORG, NORP, GPE, EVENT."""
    return _out(analyze.top_entities(label or None, limit))


def mentions(entity: str) -> str:
    """Which sources mention an entity, most mentions first."""
    return _out(analyze.who_mentions(entity))


def extract_entities() -> str:
    """Run spaCy entity extraction over any sources not processed yet."""
    return f"processed {analyze.ner()} sources"


# ------------------------------------------------------------------ discovery (find sources)

def _safe(fn, *a, **k):
    try:
        return _out(fn(*a, **k))
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


def web_search(query: str, max_results: int = 8) -> str:
    """Search the web for primary sources (videos, transcripts, articles, filings). Then collect what you find with
    collect_video / collect_page so it's in the archive and citeable."""
    return _safe(osint.web_search, query, max_results)


def news_search(query: str, max_results: int = 8) -> str:
    """Search news coverage (with dates). Good for leads; prefer citing the primary source the article points to."""
    return _safe(osint.news_search, query, max_results)


def youtube_search(query: str, limit: int = 8) -> str:
    """Search YouTube for videos (full episodes, interviews, clips). original_publisher=true marks the subject's own
    shows/networks: prefer those over re-uploads and commentary. Then collect_video the right one."""
    try:
        rows = osint.youtube_search(query, limit)
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"
    prim = primary_channels()
    # original episodes often don't surface in general search: also search the subject's own channel(s)
    seen = {r["url"] for r in rows}
    for ch in [c.strip() for c in os.environ.get("TF_SUBJECT_CHANNELS", "@TuckerCarlson").split(",") if c.strip()]:
        try:
            for r in osint.youtube_channel_search(query, ch, limit):
                if r["url"] not in seen:
                    rows.append(r); seen.add(r["url"])
        except Exception:
            pass
    for r in rows:
        r["original_publisher"] = (r.get("channel") or "").lower() in prim
    rows.sort(key=lambda r: not r["original_publisher"])
    return _out(rows)


def wikipedia(title: str) -> str:
    """Pull a Wikipedia article's text into the archive (then search_archive / read_source it). Use it for leads and
    dates; cite the primary sources it references where possible."""
    return _safe(osint.wikipedia, title)


# ------------------------------------------------------------------ collection (typed wrappers for small models)

def collect_video(url: str, transcribe: bool = False) -> str:
    """Pull one video into the archive with its captions as a timestamped transcript. Rarely needed for business
    research. transcribe=true also runs local Parakeet transcription when there are no captions (slow on long videos;
    only when you truly need the words). Returns the source id to read_source."""
    try:
        rows = osint.youtube(url, limit=1, subs=True, transcribe=transcribe)
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"
    out = []
    for r in rows:
        sid, has_text = _source_id(r["url"])
        row = {**r, "source_id": sid, "has_transcript": has_text,
               "original_publisher": (r.get("channel") or "").lower() in primary_channels()}
        if not has_text:
            row["transcript_error"] = osint.LAST_MEDIA_ERROR.get(r["url"].split("v=")[-1], "unknown")
            row["next"] = "no transcript: don't read_source this; try another upload, the podcast feed, or a transcript page"
        out.append(row)
    return _out(out or "nothing collected; check the URL")


def collect_page(url: str) -> str:
    """Save a web page's text into the archive (article, transcript page, press release). Returns the source id."""
    try:
        osint.page(url)
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"
    sid, has_text = _source_id(url)
    return _out({"url": url, "source_id": sid, "has_text": has_text})


def preserve_page(url: str) -> str:
    """Save a page to the Wayback Machine now, so the evidence can't disappear. Cite the snapshot URL it returns."""
    return _safe(osint.preserve, url)


def wayback_lookup(url_pattern: str, frm: str = "", to: str = "", limit: int = 50, fetch: bool = False) -> str:
    """Find archived copies of old or deleted pages (e.g. 'dailycaller.com/2011/*'). frm/to = YYYY. fetch=true saves their text."""
    return _safe(osint.wayback, url_pattern, frm or None, to or None, limit, fetch)


def tv_news_search(query: str, rows: int = 20) -> str:
    """Search the Internet Archive TV News Archive (cable news broadcasts, e.g. Tucker Carlson Tonight), e.g.
    query='title:("Tucker Carlson Tonight") AND date:[2019-01-01 TO 2019-01-31]'."""
    return _safe(osint.tvnews, query, "TV-FOXNEWSW", min(int(rows), 50))


def court_search(query: str) -> str:
    """Search court dockets and opinions (CourtListener; needs COURTLISTENER_TOKEN)."""
    return _safe(osint.courts, query)


def filings_search(query: str, forms: str = "") -> str:
    """Search the full text of SEC filings since 2001 (companies, investors, officers, deals). forms: optional, e.g.
    "D" (private offerings), "8-K", "S-1", "13D", "SC 13G"."""
    return _safe(osint.edgar, _phrase(query), forms or None)


def _phrase(q):
    """EDGAR full-text search ANDs loose words ("Tucker Carlson Network" matched a Fox proxy that never says it).
    Search a short unquoted query as an exact phrase."""
    q = (q or "").strip()
    return f'"{q}"' if q and '"' not in q and len(q.split()) <= 6 else q


def private_offerings(query: str) -> str:
    """SEC Form D filings: private fundraises by companies (amount offered/sold, date, and 'related persons': executive
    officers, directors and promoters). The best primary source for who's behind and funding a private company."""
    return _safe(osint.edgar, _phrase(query), "D")  # EDGAR full-text search takes one form code here; "D,D/A" returns nothing


def opencorporates(query: str, kind: str = "officers", jurisdiction: str = "") -> str:
    """Business registries (OpenCorporates). kind="officers": companies where a person is/was an officer, director or
    agent. kind="companies": find a company by name (status, incorporation date, jurisdiction). jurisdiction e.g. us_de."""
    return _safe(osint.opencorporates, query, kind, jurisdiction)


def wikidata(name: str) -> str:
    """Wikidata facts with dates for a person or company: employers, positions, owned by, founded by, subsidiaries,
    parent organization, owner of, CEO, chair, board members. Good for leads; cite primary records where possible."""
    return _safe(osint.wikidata, name)


def littlesis(name: str) -> str:
    """LittleSis power-mapping: a person's or organization's positions, board seats, ownership, donations and
    transactions with dates (family/social links excluded)."""
    return _safe(osint.littlesis, name)


def nonprofits(query: str, filings: bool = True) -> str:
    """ProPublica Nonprofit Explorer: find nonprofits and their 990 filings (revenue, PDFs with officers and grants)."""
    return _safe(osint.nonprofits, query, filings)


def list_collectors() -> str:
    """Describe every other collector and its arguments (use with run_collector)."""
    import inspect
    return _out({n: {"args": str(inspect.signature(f)), "doc": (f.__doc__ or "").strip().splitlines()[0]}
                 for n, f in osint.TOOLS.items() if n not in ("exif", "keyframes")})


def run_collector(tool: str, args_json: str = "{}") -> str:
    """Run any collector by name with JSON args (see list_collectors): podcast, transcribe, gdelt, nonprofits, fec,
    littlesis, wikidata, certs/rdap/subdomains (organization domains only), etc."""
    fn = osint.TOOLS.get(tool)
    if not fn or tool in ("exif", "keyframes"):
        return f"unknown collector {tool!r}; see list_collectors"
    try:
        args = json.loads(args_json or "{}") if isinstance(args_json, str) else dict(args_json)
        # no bulk collection: an unattended worker once spent 10 minutes indexing 1,000 broadcasts for zero findings
        for k, cap in (("pages", 1), ("rows", 50), ("limit", 50), ("maxrecords", 50)):
            if isinstance(args.get(k), int) and args[k] > cap:
                args[k] = cap
        return _out(fn(**args))
    except Exception as e:
        return f"collector error: {type(e).__name__}: {e}"


ALL = [list_tickets, get_ticket, create_ticket, claim_ticket, resolve_ticket,
       list_findings, add_finding, date_finding, timeline, record_overview,
       search_archive, list_sources, read_source, top_entities, mentions, extract_entities,
       web_search, news_search, youtube_search, wikipedia,
       private_offerings, filings_search, opencorporates, wikidata, littlesis, nonprofits, court_search,
       collect_page, preserve_page, wayback_lookup, collect_video, tv_news_search,
       list_collectors, run_collector]
