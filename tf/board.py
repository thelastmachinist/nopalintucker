"""Spit out a static HTML ticket board + findings ledger. Open it in a browser, or host it anywhere."""
import html
import os
import time

from . import db

CSS = """
:root{--bg:#f6f5f1;--card:#fff;--ink:#1b1b1b;--mute:#6b6b6b;--line:#e3e0d8;--accent:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#141414;--card:#1e1e1e;--ink:#eee;--mute:#999;--line:#333;--accent:#ff6b5e}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif;padding:16px}
h1{font:800 28px/1 Georgia,serif;margin:8px 0 4px}h1 span{color:var(--accent)}
.sub{color:var(--mute);margin-bottom:20px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
.col h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--mute);margin:0 0 8px}
.t{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px;margin-bottom:8px}
.t b{display:block}.t small{color:var(--mute)}.p1{border-left:3px solid var(--accent)}
table{width:100%;border-collapse:collapse;margin-top:28px;background:var(--card)}
td,th{border-bottom:1px solid var(--line);padding:8px;text-align:left;vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:var(--mute)}a{color:var(--accent)}
q{font-style:italic}.wrap{overflow-x:auto}
"""


def build(out=None):
    out = out or os.path.join(db.DATA, "board.html")
    e = html.escape
    tickets = db.list_tickets(limit=5000)
    cols = {s: [t for t in tickets if t["status"] == s] for s in ("open", "claimed", "stuck", "done")}
    parts = [f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>Tuckerfile Board</title><style>{CSS}</style>",
             "<h1>tucker<span>file</span></h1>",
             f"<div class=sub>{len(tickets)} tickets · {len(db.list_findings(limit=100000))} cited findings · "
             f"built {time.strftime('%Y-%m-%d %H:%M')}</div><div class=cols>"]
    for status, ts in cols.items():
        parts.append(f"<div class=col><h2>{status} ({len(ts)})</h2>")
        for t in ts:
            meta = f"#{t['id']} · {t['kind']} · p{t['priority']}"
            if t["claimed_by"] and status == "claimed":
                meta += f" · {e(t['claimed_by'])}"
            res = f"<br><small>{e((t['resolution'] or '')[:220])}</small>" if t.get("resolution") else ""
            parts.append(f"<div class='t p{t['priority']}'><b>{e(t['title'])}</b><small>{meta}</small>{res}</div>")
        parts.append("</div>")
    parts.append("</div><div class=wrap><table><tr><th>#</th><th>Claim</th><th>Quote</th><th>Source</th><th>Conf.</th><th>By</th></tr>")
    for f in db.list_findings(limit=100000):
        parts.append(
            f"<tr><td>{f['id']}<br><small>t{f['ticket_id'] or '-'}</small></td><td>{e(f['claim'])}</td>"
            f"<td>{'<q>' + e(f['quote']) + '</q>' if f['quote'] else ''}</td>"
            f"<td><a href='{e(f['source_url'])}' target=_blank rel=noopener>source</a> {e(f['timestamp'] or '')}</td>"
            f"<td>{e(f['confidence'])}</td><td>{e(f['added_by'] or '')}</td></tr>")
    parts.append("</table></div>")
    open(out, "w", encoding="utf-8").write("".join(parts))
    return out
