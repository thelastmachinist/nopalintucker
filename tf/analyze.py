"""Make sense of the pile: quote search with citations, spaCy entities, the guest graph."""
import collections
import csv
import json
import os
import re

from . import db


def cite_link(source, ts):
    """Turn a source + '[HH:MM:SS]' into a link that opens at that moment, where the platform allows it."""
    url = source["url"]
    if not ts or "?" in ts:
        return url
    h, m, s = (int(x) for x in ts.split(":"))
    sec = h * 3600 + m * 60 + s
    if source["kind"] == "youtube":
        return f"{url}&t={sec}s"
    if source["kind"] == "tvnews":
        return f"{url}#start/{sec}/end/{sec + 60}"
    return url


def _sources_with_text(kind=None):
    for s in db.list_sources(kind=kind, limit=100000):
        if s.get("text_path") and os.path.exists(s["text_path"]):
            yield s


def search(pattern, kind=None, context=1, limit=200):
    """Regex across every transcript and page we have. Each hit comes back citeable."""
    rx = re.compile(pattern, re.I)
    hits = []
    for s in _sources_with_text(kind):
        lines = open(s["text_path"], encoding="utf-8", errors="replace").read().splitlines()
        for i, line in enumerate(lines):
            if not rx.search(line):
                continue
            m = re.match(r"\[([0-9?:]+)\]", line)
            ts = m.group(1) if m else None
            ctx = " ".join(re.sub(r"^\[[0-9?:]+\]\s*", "", l) for l in lines[max(0, i - context): i + context + 1])
            hits.append({"source_id": s["id"], "title": s["title"], "date": s["published"], "timestamp": ts,
                         "link": cite_link(s, ts), "text": ctx})
            if len(hits) >= limit:
                return hits
    return hits


def read_text(source_id, start=0, n=80):
    s = db.get_source(source_id)
    if not s or not s.get("text_path"):
        return None
    lines = open(s["text_path"], encoding="utf-8", errors="replace").read().splitlines()
    try:
        meta = json.loads(s.get("meta") or "{}")
    except ValueError:
        meta = {}
    return {"source": s["url"], "title": s["title"], "channel": meta.get("channel"), "published": s.get("published"),
            "kind": s.get("kind"), "total_lines": len(lines), "lines": lines[start:start + n]}


# --------------------------------------------------------------------- spaCy

_nlp = None


def nlp():
    global _nlp
    if _nlp is None:
        import spacy
        try:
            _nlp = spacy.load("en_core_web_sm")
        except OSError:
            raise SystemExit("run: python -m spacy download en_core_web_sm")
        _nlp.max_length = 3_000_000
    return _nlp


LABELS = ("PERSON", "ORG", "NORP", "GPE", "EVENT", "WORK_OF_ART", "LAW")


def ner(kind=None, redo=False):
    """Extract named entities from every text we have and cache counts in the entities table."""
    con = db.connect()
    done = {r[0] for r in con.execute("select distinct source_id from entities")}
    n = 0
    for s in _sources_with_text(kind):
        if s["id"] in done and not redo:
            continue
        raw = open(s["text_path"], encoding="utf-8", errors="replace").read()
        raw = re.sub(r"\[[0-9?:]+\]\s*", "", raw)
        counts = collections.Counter()
        for chunk in [raw[i:i + 500_000] for i in range(0, len(raw), 500_000)]:
            for ent in nlp()(chunk).ents:
                if ent.label_ in LABELS:
                    counts[(ent.label_, ent.text.strip())] += 1
        con.execute("delete from entities where source_id=?", (s["id"],))
        con.executemany("insert into entities values(?,?,?,?)",
                        [(s["id"], lab, txt, c) for (lab, txt), c in counts.items()])
        con.commit()
        n += 1
    return n


def top_entities(label=None, limit=40):
    con = db.connect()
    sql = "select label, text, sum(count) c, count(distinct source_id) srcs from entities"
    args = []
    if label:
        sql += " where label=?"
        args.append(label)
    sql += " group by label, text order by c desc limit ?"
    args.append(limit)
    return [dict(r) for r in con.execute(sql, args)]


def who_mentions(entity, limit=50):
    """Which sources mention an entity, most first. Pair with `search` to read the context."""
    con = db.connect()
    rows = con.execute(
        "select s.id, s.title, s.published, s.url, e.count from entities e join sources s on s.id=e.source_id"
        " where e.text like ? order by e.count desc limit ?", (f"%{entity}%", limit)).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------- guests

def guests(kind="youtube", min_count=1, out_csv=None):
    """Guess guests from episode titles with spaCy PERSON tags. Rough, so verify before you publish anything."""
    host_names = {"tucker", "tucker carlson", "carlson"}
    counter, eps = collections.Counter(), collections.defaultdict(list)
    for s in db.list_sources(kind=kind, limit=100000):
        title = s.get("title") or ""
        for ent in nlp()(title).ents:
            name = ent.text.strip()
            if ent.label_ == "PERSON" and name.lower() not in host_names and len(name) > 3:
                counter[name] += 1
                eps[name].append((s["published"], s["url"], title))
    rows = [{"guest": g, "appearances": c, "first": min(e[0] or "" for e in eps[g]),
             "last": max(e[0] or "" for e in eps[g]), "example": eps[g][0][1]}
            for g, c in counter.most_common() if c >= min_count]
    if out_csv:
        with open(out_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["guest"])
            w.writeheader()
            w.writerows(rows)
    return rows


def timeline():
    """Every finding plus every dated source, in date order, roughly: the backbone of a story."""
    con = db.connect()
    rows = con.execute(
        "select f.id, f.claim, f.source_url, f.timestamp, f.confidence, s.published from findings f"
        " left join sources s on s.url = f.source_url where f.retracted is null"
        " order by coalesce(f.event_date, s.published, f.timestamp, '')").fetchall()
    return [dict(r) for r in rows]
