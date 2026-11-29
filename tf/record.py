"""The Record: every finding, compiled into one sourced timeline article.

Findings are the only content. Each entry is a finding (claim, exact quote, primary source,
confidence), placed by when it happened. Eras are navigation scaffolding (edit ERAS freely).
Era summaries are optional, compiled by the local model from that era's findings only, and every
sentence must cite a finding as [#id] or it is dropped.
"""
import collections
import html
import json
import os
import re
import time
import urllib.parse

from . import db

TITLE = "Tucker Carlson: The Record"
SUBJECT = "Tucker Carlson"

# Approximate career periods, for navigation only. Start dates are inclusive; edit as the record grows.
ERAS = [
    ("early", "Print journalism and early TV", "0000-01-01", "2000-12-31"),
    ("cnn", "CNN and Crossfire", "2001-01-01", "2005-05-31"),
    ("msnbc", "MSNBC", "2005-06-01", "2009-04-30"),
    ("caller", "The Daily Caller and Fox News contributor years", "2009-05-01", "2016-11-13"),
    ("fox", "Tucker Carlson Tonight (Fox News)", "2016-11-14", "2023-04-24"),
    ("independent", "Independent: X and the Tucker Carlson Network", "2023-04-25", "9999-12-31"),
]

CITE_RX = re.compile(r"\[#(\d+)\]")


def _norm_date(d):
    """'2019' -> ('2019-01-01', 'year'); '2019-03' -> ('2019-03-01','month'); '2019-03-05' -> (.., 'day')."""
    d = (d or "").strip()[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return d, "day"
    if re.fullmatch(r"\d{4}-\d{2}", d):
        return d + "-01", "month"
    if re.fullmatch(r"\d{4}", d):
        return d + "-01-01", "year"
    m = re.match(r"(\d{4})(\d{2})(\d{2})$", d)  # 20190305
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "day"
    return None, None


def _pretty_date(iso, precision):
    y, m, d = iso.split("-")
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
              "November", "December"]
    if precision == "year":
        return y
    if precision == "month":
        return f"{months[int(m) - 1]} {y}"
    return f"{months[int(m) - 1]} {int(d)}, {y}"


def _base_url(u):
    return re.sub(r"(&t=\d+s|#start/.*)$", "", u or "")


def build_data():
    con = db.connect()
    findings = [dict(r) for r in con.execute("select * from findings where claim is not null and retracted is null order by id")]
    sources = {r["url"]: dict(r) for r in con.execute("select url, title, kind, published from sources")}
    summaries = {r["era"]: dict(r) for r in con.execute("select * from record_sections")}

    entries, undated = [], []
    for f in findings:
        src = sources.get(f["source_url"]) or sources.get(_base_url(f["source_url"])) or {}
        iso, prec = _norm_date(f.get("event_date"))
        date_from = "finding"
        if not iso:
            iso, prec = _norm_date(src.get("published"))
            date_from = "source"
        e = {
            "id": f["id"], "claim": f["claim"], "quote": f["quote"], "url": f["source_url"],
            "domain": urllib.parse.urlparse(f["source_url"]).netloc.replace("www.", ""),
            "timestamp": f["timestamp"], "confidence": f["confidence"] or "medium", "ticket_id": f["ticket_id"],
            "added_by": f["added_by"], "source_title": src.get("title"), "source_kind": src.get("kind"),
            "reviewed": f.get("reviewed", 1) != 0, "quote_check": f.get("quote_check"),
        }
        if iso:
            e.update(date=iso, precision=prec, date_label=_pretty_date(iso, prec), date_from=date_from)
            entries.append(e)
        else:
            undated.append(e)
    entries.sort(key=lambda e: (e["date"], e["id"]))

    eras = []
    for key, title, start, end in ERAS:
        es = [e for e in entries if start <= e["date"] <= end]
        if not es and key not in summaries:
            continue
        lo, hi = start[:4], end[:4]
        rng = (f"to {hi}" if lo == "0000" else f"{lo}–present" if hi == "9999" else f"{lo}–{hi}")
        eras.append({"key": key, "title": title, "range": rng, "entries": es,
                     "summary": (summaries.get(key) or {}).get("summary"),
                     "compiled_at": (summaries.get(key) or {}).get("compiled_at")})

    refs, ref_order = collections.OrderedDict(), []
    for e in entries + undated:
        b = _base_url(e["url"])
        if b not in refs:
            refs[b] = {"url": b, "title": e["source_title"] or b, "domain": e["domain"], "findings": []}
        refs[b]["findings"].append(e["id"])

    return {"total": len(findings), "dated": len(entries), "undated": undated, "eras": eras,
            "overview": (summaries.get("overview") or {}).get("summary"),
            "refs": list(refs.values()), "contributors": len({f["added_by"] for f in findings if f["added_by"]}),
            "span": (entries[0]["date"][:4], entries[-1]["date"][:4]) if entries else None,
            "built": time.strftime("%Y-%m-%d %H:%M")}


# ------------------------------------------------------------------ compiling summaries (local model)

def _clean_summary(text, valid):
    """Keep only sentences that cite at least one finding from this era; strip citations to anything else."""
    text = re.sub(r"\[#?(\d+(?:\s*,\s*#?\d+)+)\]",
                  lambda m: "".join(f"[#{x.strip().lstrip('#')}]" for x in m.group(1).split(",")), text)
    text = re.sub(r"\[(\d+)\]", r"[#\1]", text)
    # "He did B. [#2] Then..." -> "He did B [#2]. Then..." so the citation stays with its own sentence
    text = re.sub(r"([.!?])((?:\s*\[#\d+\])+)", lambda m: " " + m.group(2).strip() + m.group(1), text)
    kept_pars, dropped = [], 0
    for par in re.split(r"\n\s*\n", text.strip()):
        sents = re.split(r"(?<=[.!?])\s+", par.strip())
        merged = []
        for s in sents:  # a citation that ended up after the period belongs to the previous sentence
            if merged and re.fullmatch(r"(\s*\[#\d+\]\s*)+[.]?", s):
                merged[-1] += " " + s.strip()
            else:
                merged.append(s)
        keep = []
        for s in merged:
            ids = [int(i) for i in CITE_RX.findall(s)]
            if not any(i in valid for i in ids):
                dropped += 1
                continue
            s = CITE_RX.sub(lambda m: m.group(0) if int(m.group(1)) in valid else "", s)
            keep.append(re.sub(r"\s+([.!?,])", r"\1", re.sub(r"\s{2,}", " ", s)).strip())
        if keep:
            kept_pars.append(" ".join(keep))
    return "\n\n".join(kept_pars), dropped


ERA_PROMPT = """Below are verified findings about {subject} from the period "{era}" ({range}). Write a neutral, \
encyclopedic summary of this period in 1 to 3 short paragraphs, in chronological order.

Strict rules:
- Use ONLY facts stated in these findings. Add nothing from your own knowledge.
- The period name is just a navigation label: never state facts based on it (e.g. where he worked).
- End every sentence with the finding numbers it relies on, like this: "He said X on air [#12]." or "[#12][#15]."
- Quote only words that appear in a finding's quote field. Attribute words to whoever said them.
- Do not speculate about motives. No headings, no lists, no preamble.

Findings:
{items}"""


def _items(entries):
    lines = []
    for e in entries:
        q = f' | quote: "{e["quote"]}"' if e.get("quote") else ""
        lines.append(f'[#{e["id"]}] ({e["date_label"]}; confidence {e["confidence"]}) {e["claim"]}{q}')
    return "\n".join(lines)


def compile_summaries(era_key=None, emit=print):
    """Have the local model write era summaries (and an overview) from findings only."""
    from . import local_llm
    data = build_data()
    con = db.connect()
    done = []
    for era in data["eras"]:
        if era_key and era["key"] != era_key:
            continue
        es = era["entries"]
        if not es:
            continue
        emit(f"✍️  {era['title']} ({len(es)} findings)")
        pieces, dropped = [], 0
        for i in range(0, len(es), 100):  # long eras are summarized in chronological chunks, nothing cut off
            chunk = es[i:i + 100]
            prompt = ERA_PROMPT.format(subject=SUBJECT, era=era["title"], range=era["range"], items=_items(chunk))
            raw = local_llm._ollama_chat([{"role": "user", "content": prompt}])["content"]
            part, d = _clean_summary(raw, {e["id"] for e in chunk})
            pieces.append(part)
            dropped += d
        text = "\n\n".join(p for p in pieces if p)
        if dropped:
            emit(f"   dropped {dropped} sentence(s) without a valid citation")
        con.execute("insert or replace into record_sections(era, summary, finding_ids, model, compiled_at) values(?,?,?,?,?)",
                    (era["key"], text, json.dumps([e["id"] for e in es]), local_llm.model(), time.time()))
        con.commit()
        done.append(era["key"])

    if not era_key:
        data = build_data()
        parts = [f"{e['title']} ({e['range']}): {e['summary']}" for e in data["eras"] if e.get("summary")]
        valid = {x["id"] for e in data["eras"] for x in e["entries"]}
        if parts:
            emit("✍️  overview")
            prompt = (f"Here are period summaries of the public record of {SUBJECT}, with finding citations like [#12]. "
                      "Write a 1-paragraph neutral lede for an encyclopedic timeline article. Use only these facts and "
                      "keep the [#id] citation at the end of every sentence.\n\n" + "\n\n".join(parts))
            raw = local_llm._ollama_chat([{"role": "user", "content": prompt}])["content"]
            text, _ = _clean_summary(raw, valid)
            con.execute("insert or replace into record_sections(era, summary, finding_ids, model, compiled_at) values(?,?,?,?,?)",
                        ("overview", text, "[]", local_llm.model(), time.time()))
            con.commit()
    return {"compiled": done}


# ------------------------------------------------------------------ rendering

CSS = """
:root{--bg:#faf9f6;--paper:#fff;--ink:#16161a;--mute:#6b6a66;--line:#e6e2d8;--accent:#9b1c16;--soft:#f3efe6;
--hi:#2e7d32;--md:#a06800;--lo:#9b1c16;--serif:"Iowan Old Style","Palatino Linotype",Georgia,serif}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#111112;--paper:#18181a;--ink:#ebe9e4;--mute:#9a978f;--line:#2c2b29;--accent:#ff7a6e;--soft:#211f1c;--hi:#7bc77f;--md:#e0a94a;--lo:#ff7a6e}}
:root[data-theme=dark]{--bg:#111112;--paper:#18181a;--ink:#ebe9e4;--mute:#9a978f;--line:#2c2b29;--accent:#ff7a6e;--soft:#211f1c;--hi:#7bc77f;--md:#e0a94a;--lo:#ff7a6e}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.65 system-ui,-apple-system,Segoe UI,sans-serif}
.wrap{display:grid;grid-template-columns:250px minmax(0,1fr);gap:48px;max-width:1180px;margin:0 auto;padding:32px 24px 80px}
@media(max-width:900px){.wrap{grid-template-columns:1fr;gap:16px;padding:20px 16px 60px}nav.toc{position:static!important;max-height:none!important}}
nav.toc{position:sticky;top:20px;align-self:start;max-height:calc(100vh - 40px);overflow:auto;font-size:14px}
nav.toc h4{margin:0 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute)}
nav.toc a{display:flex;justify-content:space-between;gap:8px;padding:5px 8px;border-radius:6px;color:var(--ink);text-decoration:none}
nav.toc a:hover{background:var(--soft)}nav.toc a span{color:var(--mute);font-variant-numeric:tabular-nums}
.tools{margin-top:18px;display:flex;flex-direction:column;gap:8px}
.tools input,.tools select{width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:6px;background:var(--paper);color:var(--ink);font:inherit;font-size:14px}
header.top h1{font:700 44px/1.1 var(--serif);margin:0 0 10px;letter-spacing:-.5px}
@media(max-width:600px){header.top h1{font-size:32px}}
.byline{color:var(--mute);font-size:14px;border-bottom:1px solid var(--line);padding-bottom:16px;margin-bottom:24px}
.lede{font:19px/1.6 var(--serif);margin:0 0 28px}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 32px}
.stat{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-width:120px}
.stat b{display:block;font:700 22px/1.2 var(--serif)}.stat small{color:var(--mute)}
h2.era{font:700 30px/1.2 var(--serif);margin:56px 0 4px;padding-top:8px;scroll-margin-top:16px}
.range{color:var(--mute);font-size:14px;margin-bottom:16px}
.summary{font:17px/1.7 var(--serif);background:var(--paper);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:8px;padding:14px 18px;margin:0 0 22px}
.summary p{margin:0 0 10px}.summary p:last-child{margin:0}
.summary .ai{display:block;font:12px/1.4 system-ui,sans-serif;color:var(--mute);margin-top:8px}
sup a{color:var(--accent);text-decoration:none;font-size:11px;font-family:system-ui,sans-serif}
.year{font:700 15px/1 system-ui;color:var(--mute);margin:26px 0 10px 0;letter-spacing:.06em}
ol.tl{list-style:none;margin:0;padding:0 0 0 22px;border-left:2px solid var(--line)}
ol.tl>li{position:relative;margin:0 0 18px;padding-left:14px;scroll-margin-top:16px}
ol.tl>li::before{content:"";position:absolute;left:-30px;top:8px;width:12px;height:12px;border-radius:50%;background:var(--paper);border:2px solid var(--accent)}
ol.tl>li.c-low::before{border-style:dashed;border-color:var(--mute)}
ol.tl>li:target .card{box-shadow:0 0 0 2px var(--accent)}
.date{font-size:13px;font-weight:600;color:var(--accent);font-variant-numeric:tabular-nums}
.date em{font-weight:400;color:var(--mute);font-style:normal}
.card{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin-top:4px}
.claim{margin:0 0 6px}
blockquote{margin:8px 0;padding:6px 14px;border-left:3px solid var(--line);font:italic 16px/1.6 var(--serif);color:var(--ink)}
.meta{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:13px;color:var(--mute);margin-top:8px}
.meta a{color:var(--accent)}
.badge{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:1px 7px;border-radius:9px;border:1px solid}
.b-rev{color:var(--mute);border-color:var(--mute);border-style:dashed}.b-qv{color:var(--hi);border-color:var(--hi);text-transform:none}
.b-high{color:var(--hi);border-color:var(--hi)}.b-medium{color:var(--md);border-color:var(--md)}.b-low{color:var(--lo);border-color:var(--lo)}
.notice{background:var(--soft);border-radius:8px;padding:12px 16px;font-size:14px;color:var(--mute);margin:10px 0 20px}
ol.refs{font-size:14px;padding-left:28px}ol.refs li{margin:0 0 6px;word-break:break-word}ol.refs a{color:var(--ink)}
.hidden{display:none!important}
.empty{text-align:center;padding:60px 20px;color:var(--mute)}
"""

JS = """
const q=document.getElementById('q'), conf=document.getElementById('conf'), rv=document.getElementById('revonly');
function apply(){const t=(q.value||'').toLowerCase(), c=conf.value, r=rv&&rv.checked;
 document.querySelectorAll('ol.tl>li').forEach(li=>{const okc = c==='all' || (c==='high' && li.dataset.c==='high') || (c==='medium' && li.dataset.c!=='low');
  li.classList.toggle('hidden', !(okc && (!r || li.dataset.r==='1') && (!t || li.textContent.toLowerCase().includes(t))));});
 document.querySelectorAll('.year').forEach(y=>{let n=y.nextElementSibling; y.classList.toggle('hidden', n && [...n.children].every(li=>li.classList.contains('hidden')));});}
q&&q.addEventListener('input',apply); conf&&conf.addEventListener('change',apply); rv&&rv.addEventListener('change',apply);
"""


def _cites_to_links(text):
    e = html.escape(text)
    e = CITE_RX.sub(lambda m: f'<sup><a href="#f{m.group(1)}">[{m.group(1)}]</a></sup>', e)
    return "".join(f"<p>{p}</p>" for p in re.split(r"\n\s*\n", e) if p.strip())


def _entry_html(e):
    esc = html.escape
    when = esc(e.get("date_label", "Undated"))
    if e.get("date_from") == "source":
        when += " <em>(date of source)</em>"
    quote = f"<blockquote>“{esc(e['quote'])}”</blockquote>" if e.get("quote") else ""
    ts = f" at {esc(e['timestamp'])}" if e.get("timestamp") and ":" in (e.get("timestamp") or "") else ""
    src = esc(e["source_title"] or e["domain"])
    ticket = f"<span>ticket #{e['ticket_id']}</span>" if e.get("ticket_id") else ""
    rev = "" if e.get("reviewed", True) else '<span class="badge b-rev" title="Filed by a model; not yet checked by a person">unreviewed</span>'
    qv = '<span class="badge b-qv" title="The quote was found in the source text">quote verified</span>' if e.get("quote_check") == "verified" else ""
    return (f'<li id="f{e["id"]}" data-c="{esc(e["confidence"])}" data-r="{1 if e.get("reviewed", True) else 0}" class="c-{esc(e["confidence"])}">'
            f'<div class="date">{when}</div><div class="card"><p class="claim">{esc(e["claim"])}</p>{quote}'
            f'<div class="meta"><a href="{esc(e["url"])}" target="_blank" rel="noopener">{src}</a>{ts}'
            f'<span class="badge b-{esc(e["confidence"])}">{esc(e["confidence"])}</span>{qv}{rev}'
            f'<span>finding #{e["id"]}</span>{ticket}</div></div></li>')


def render(data=None):
    data = data or build_data()
    esc = html.escape
    toc = "".join(f'<a href="#era-{e["key"]}">{esc(e["title"])}<span>{len(e["entries"])}</span></a>' for e in data["eras"])
    if data["undated"]:
        toc += f'<a href="#undated">Undated<span>{len(data["undated"])}</span></a>'
    toc += f'<a href="#references">References<span>{len(data["refs"])}</span></a>'

    body = []
    for era in data["eras"]:
        body.append(f'<h2 class="era" id="era-{era["key"]}">{esc(era["title"])}</h2><div class="range">{esc(era["range"])} · '
                    f'{len(era["entries"])} finding{"s" if len(era["entries"]) != 1 else ""}</div>')
        if era.get("summary"):
            when = time.strftime("%Y-%m-%d", time.localtime(era["compiled_at"])) if era.get("compiled_at") else ""
            body.append(f'<div class="summary">{_cites_to_links(era["summary"])}<span class="ai">Compiled by the local model '
                        f'from the findings below on {when}; every sentence cites a finding. Check the citations before quoting.</span></div>')
        by_year = collections.OrderedDict()
        for e in era["entries"]:
            by_year.setdefault(e["date"][:4], []).append(e)
        for y, es in by_year.items():
            body.append(f'<div class="year">{y}</div><ol class="tl">' + "".join(_entry_html(e) for e in es) + "</ol>")
    if data["undated"]:
        body.append('<h2 class="era" id="undated">Undated</h2><div class="notice">These findings have no date yet, so they '
                    'can\'t be placed on the timeline. Add one with <code>date_finding</code> or a ticket.</div>'
                    '<ol class="tl">' + "".join(_entry_html(e) for e in data["undated"]) + "</ol>")
    refs = "".join(f'<li><a href="{esc(r["url"])}" target="_blank" rel="noopener">{esc(r["title"])}</a> '
                   f'<span style="color:var(--mute)">({esc(r["domain"])}; cited by '
                   + ", ".join(f'<a href="#f{i}">#{i}</a>' for i in r["findings"]) + ")</span></li>" for r in data["refs"])
    body.append(f'<h2 class="era" id="references">References</h2><ol class="refs">{refs}</ol>')

    if not data["total"]:
        main = ('<div class="empty"><h2 style="font-family:var(--serif)">The record is empty</h2>'
                '<p>Every cited finding filed on a ticket appears here, placed on the timeline by when it happened.</p></div>')
    else:
        span = f'{data["span"][0]}–{data["span"][1]}' if data["span"] else "—"
        lede = (f'<div class="lede">{_cites_to_links(data["overview"])}</div>' if data.get("overview") else
                f'<p class="lede">A sourced timeline of the public record of {SUBJECT}, compiled from findings filed by '
                f'contributors. Every entry links to a primary source.</p>')
        main = (lede + f'<div class="stats"><div class="stat"><b>{data["total"]}</b><small>findings</small></div>'
                f'<div class="stat"><b>{len(data["refs"])}</b><small>sources</small></div>'
                f'<div class="stat"><b>{span}</b><small>span</small></div>'
                f'<div class="stat"><b>{data["contributors"]}</b><small>contributors</small></div></div>' + "".join(body))

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(TITLE)}</title><style>{CSS}</style></head>
<body><div class="wrap"><nav class="toc"><h4>Contents</h4>{toc}
<div class="tools"><input id="q" placeholder="Filter the record…"><select id="conf"><option value="all">All confidence levels</option>
<option value="medium">Medium and high</option><option value="high">High only</option></select>
<label style="font-size:13px;color:var(--mute)"><input type="checkbox" id="revonly"> Reviewed by a person only</label></div></nav>
<main><header class="top"><h1>{esc(TITLE)}</h1><div class="byline">Compiled from {data["total"]} cited findings · last built {data["built"]}</div></header>
{main}</main></div><script>{JS}</script></body></html>"""


def save_snapshot():
    """Write a self-contained copy inside the sandbox (data/exports/)."""
    out = os.path.join(db.DATA, "exports")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, f"record-{time.strftime('%Y%m%d-%H%M')}.html")
    open(path, "w", encoding="utf-8").write(render())
    return path
