#!/usr/bin/env python3
"""tuckerfile: one messy CLI for a crowdsourced public-records investigation.

  python harness.py seed                       # starter tickets
  python harness.py tools                      # what's available / installed
  python harness.py collect youtube url=https://www.youtube.com/@TuckerCarlson/videos limit=20 subs=true
  python harness.py search "globalist|soros"
  python harness.py agent --once               # let Claude work a ticket
  python harness.py board                      # data/board.html
  python harness.py gui                        # point-and-click GUI at http://127.0.0.1:8765
"""
import argparse
import inspect
import json
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tf import analyze, board, db, osint  # noqa: E402

ME = os.environ.get("TF_WORKER", f"human@{socket.gethostname()}")

SEED = [
    # (title, body, kind, priority)
    ("Index Tucker Carlson Tonight in the TV News Archive (2016–2023)",
     "Run `collect tvnews captions=true pages=10` and note which years have caption text vs. video-only. "
     "Open follow-up tickets per year that needs manual review.", "collect", 1),
    ("Collect the Tucker Carlson Network / YouTube episode list with captions",
     "Run `collect youtube url=https://www.youtube.com/@TuckerCarlson/videos limit=500 subs=true`. "
     "Then run `guests` and `ner` and attach the top-guest list as a finding.", "collect", 1),
    ("Darryl Cooper interview (Sept 2024): timestamped transcript of WWII / Holocaust segments",
     "Find the primary video, transcribe it, and file findings with exact quotes + timestamps for the segments "
     "on Churchill, WWII and the camps. Include how Carlson framed and responded to each claim.", "transcribe", 1),
    ("Nick Fuentes interview (Oct 2025): timestamped transcript and Carlson's responses",
     "Primary video, transcript, findings with timestamps. Specifically capture any statements about Jews or "
     "Israel by either party and whether Carlson challenged them.", "transcribe", 1),
    ("Locate the NYT 2022 analysis of Tucker Carlson Tonight episodes and extract its leads",
     "Find the published analysis of 'replacement'-related rhetoric across Tucker Carlson Tonight episodes. "
     "Extract methodology and any cited episode dates; open a verify ticket per cited segment.", "research", 2),
    ("Build a dated list of on-air 'replacement' rhetoric with primary clips",
     "Use `search \"replace|replacement|demographic\"` across tvnews/youtube text. Each hit becomes a finding "
     "only after checking context in the transcript.", "research", 2),
    ("Archive Daily Caller-era writing by Carlson via the Wayback Machine",
     "Find his author/columns pages, run `collect wayback url_pattern=... fetch=true`, and search the text for "
     "themes relevant to the investigation.", "collect", 2),
    ("Career timeline skeleton: employers, shows, companies",
     "Run `collect wikidata name=\"Tucker Carlson\"` and `collect littlesis name=\"Tucker Carlson\"`. Verify each "
     "role against a primary or reputable source and file as findings.", "research", 2),
    ("Court records naming Carlson or his shows",
     "Run `collect courts` for RECAP dockets and opinions (e.g. McDougal v. Fox News; the 2023 Grossberg suit). "
     "Summarize what each filing says about the show, citing docket entries.", "research", 3),
    ("Corporate & nonprofit footprint of Tucker Carlson Network and related entities",
     "Use `edgar`, `nonprofits`, `fec` and, for organization domains only, `certs`/`rdap`. Who funds it, who is "
     "on record as officers/investors in public filings.", "research", 3),
]


def p(rows):
    if isinstance(rows, (dict, list)):
        print(json.dumps(rows, indent=2, ensure_ascii=False, default=str))
    else:
        print(rows)


def kv(args):
    """Parse key=value collector args; true/false/ints get converted. Very scientific."""
    out = {}
    for a in args:
        k, _, v = a.partition("=")
        if v.lower() in ("true", "false"):
            v = v.lower() == "true"
        elif v.isdigit():
            v = int(v)
        out[k.replace("-", "_")] = v
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("seed")
    sub.add_parser("tools")

    t = sub.add_parser("ticket")
    tsub = t.add_subparsers(dest="tcmd", required=True)
    tn = tsub.add_parser("new")
    tn.add_argument("title")
    tn.add_argument("--body", default="")
    tn.add_argument("--kind", default="question")
    tn.add_argument("--priority", type=int, default=2)
    tn.add_argument("--parent", type=int)
    tl = tsub.add_parser("list")
    tl.add_argument("--status")
    ts = tsub.add_parser("show")
    ts.add_argument("id", type=int)
    tc = tsub.add_parser("claim")
    tc.add_argument("id", type=int, nargs="?")
    tc.add_argument("--kind")
    for name in ("done", "stuck", "reopen", "wontfix"):
        x = tsub.add_parser(name)
        x.add_argument("id", type=int)
        x.add_argument("resolution", nargs="?", default=None)

    fa = sub.add_parser("finding")
    fa.add_argument("--ticket", type=int)
    fa.add_argument("--claim", required=True)
    fa.add_argument("--url", required=True)
    fa.add_argument("--quote")
    fa.add_argument("--ts")
    fa.add_argument("--conf", default="medium")
    fl = sub.add_parser("findings")
    fl.add_argument("--ticket", type=int)

    c = sub.add_parser("collect")
    c.add_argument("tool", choices=sorted(osint.TOOLS))
    c.add_argument("args", nargs="*", help="key=value pairs")

    sr = sub.add_parser("sources")
    sr.add_argument("--kind")
    sr.add_argument("--q")

    s = sub.add_parser("search")
    s.add_argument("pattern")
    s.add_argument("--kind")
    s.add_argument("--file-tickets", action="store_true", help="open a verify ticket per hit")

    n = sub.add_parser("ner")
    n.add_argument("--kind")
    n.add_argument("--redo", action="store_true")
    e = sub.add_parser("entities")
    e.add_argument("--label", choices=analyze.LABELS)
    e.add_argument("--limit", type=int, default=40)
    m = sub.add_parser("mentions")
    m.add_argument("entity")
    g = sub.add_parser("guests")
    g.add_argument("--csv")
    g.add_argument("--min", type=int, default=1)
    g.add_argument("--file-tickets", action="store_true", help="open a research ticket per frequent guest")
    sub.add_parser("timeline")

    a = sub.add_parser("agent")
    a.add_argument("--once", action="store_true")
    a.add_argument("--ticket", type=int)
    a.add_argument("--kind")
    a.add_argument("--worker")

    b = sub.add_parser("board")
    b.add_argument("--out")

    gu = sub.add_parser("gui")
    gu.add_argument("--host", default="127.0.0.1")
    gu.add_argument("--port", type=int, default=8765)

    sy = sub.add_parser("sync")
    sy.add_argument("direction", choices=["export", "import"])
    sy.add_argument("dir")

    args = ap.parse_args()

    if args.cmd == "seed":
        for title, body, kind, pr in SEED:
            print("created", db.create_ticket(title, body, kind, pr, "seed"), title)

    elif args.cmd == "tools":
        for name, fn in sorted(osint.TOOLS.items()):
            sig = str(inspect.signature(fn))
            print(f"  {name:11s}{sig}\n             {(fn.__doc__ or '').strip().splitlines()[0]}")
        print("\nbinaries:", {b: osint.have(b) for b in ("exiftool", "ffmpeg", "subfinder", "amass", "yt-dlp")})
        print("ANTHROPIC key/profile needed for `agent`. Optional: COURTLISTENER_TOKEN, FEC_API_KEY, TF_USER_AGENT")

    elif args.cmd == "ticket":
        if args.tcmd == "new":
            print("created ticket", db.create_ticket(args.title, args.body, args.kind, args.priority, ME, args.parent))
        elif args.tcmd == "list":
            for r in db.list_tickets(args.status, limit=500):
                print(f"#{r['id']:<4} {r['status']:8s} p{r['priority']} {r['kind']:10s} {r['title']}")
        elif args.tcmd == "show":
            p(db.get_ticket(args.id))
            p(db.list_findings(args.id))
        elif args.tcmd == "claim":
            p(db.claim_next(ME, kind=args.kind, tid=args.id) or "nothing to claim")
        else:
            status = {"reopen": "open"}.get(args.tcmd, args.tcmd)
            db.set_status(args.id, status, args.resolution)
            print(f"#{args.id} → {status}")

    elif args.cmd == "finding":
        print("finding", db.add_finding(args.claim, args.url, args.ticket, args.ts, args.quote, args.conf, ME))
    elif args.cmd == "findings":
        p(db.list_findings(args.ticket))

    elif args.cmd == "collect":
        rows = osint.TOOLS[args.tool](**kv(args.args))
        p(rows)
        print(f"\n{len(rows)} rows from {args.tool}", file=sys.stderr)

    elif args.cmd == "sources":
        for r in db.list_sources(args.kind, args.q, limit=500):
            print(f"#{r['id']:<5} {r['kind']:9s} {r['published'] or '':10s} {'T' if r['text_path'] else ' '} "
                  f"{(r['title'] or '')[:70]}  {r['url']}")

    elif args.cmd == "search":
        hits = analyze.search(args.pattern, args.kind)
        for h in hits:
            print(f"\n[{h['date']}] {h['title']}\n  {h['link']}\n  …{h['text']}…")
            if args.file_tickets:
                db.create_ticket(f"Verify & contextualize: \"{h['text'][:70]}…\"",
                                 f"Hit for /{args.pattern}/ in {h['link']} ({h['date']}).\nRead the surrounding "
                                 f"transcript (source #{h['source_id']}), confirm the exact quote, who said it, and "
                                 f"the context. File a finding or mark wontfix if it's benign.", "verify", 2, ME)
        print(f"\n{len(hits)} hits", file=sys.stderr)

    elif args.cmd == "ner":
        print("processed", analyze.ner(args.kind, args.redo), "sources")
    elif args.cmd == "entities":
        for r in analyze.top_entities(args.label, args.limit):
            print(f"{r['c']:6d} ×  {r['srcs']:4d} src  {r['label']:8s} {r['text']}")
    elif args.cmd == "mentions":
        p(analyze.who_mentions(args.entity))
    elif args.cmd == "guests":
        rows = analyze.guests(min_count=args.min, out_csv=args.csv)
        for r in rows[:60]:
            print(f"{r['appearances']:4d}  {r['guest']:30s} {r['first']} → {r['last']}")
            if args.file_tickets:
                db.create_ticket(f"Guest profile: {r['guest']}",
                                 f"Appeared {r['appearances']}× ({r['first']}→{r['last']}), e.g. {r['example']}. "
                                 "Document the guest's public record (public statements, affiliations) and what "
                                 "they said on the show, with timestamps. Public role only, no personal details.",
                                 "research", 3, ME)
    elif args.cmd == "timeline":
        for r in analyze.timeline():
            print(f"{r['published'] or r['timestamp'] or '????':12s} [{r['confidence']}] {r['claim']}\n{'':14s}{r['source_url']}")

    elif args.cmd == "agent":
        from tf import agent
        agent.loop(args.worker, args.kind, args.once, args.ticket)

    elif args.cmd == "board":
        print("wrote", board.build(args.out))

    elif args.cmd == "gui":
        from tf import web
        web.serve(args.host, args.port)

    elif args.cmd == "sync":
        if args.direction == "export":
            db.export_jsonl(args.dir)
            print("exported to", args.dir)
        else:
            p(db.import_jsonl(args.dir))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, AssertionError) as e:
        sys.exit(f"error: {e}")
    except Exception as e:  # network collectors fail in creative ways; keep it readable
        sys.exit(f"error: {type(e).__name__}: {e}")
