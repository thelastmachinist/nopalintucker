"""Every OSINT collector in one big file. Yes, one file. It's the junk drawer, embrace it.

Each tool is a plain function that saves what it finds as `sources` (and, where there's
text, a transcript file under data/text/) and returns a list of dicts for printing.
TOOLS at the bottom is the registry the CLI and the agent both read.

Scope: public record about a public figure's career and the organizations around it.
Broadcasts, published writing, court filings, corporate/nonprofit filings, news coverage,
and organizational web infrastructure. Nothing here looks up private people's accounts,
emails, phone numbers, breaches or faces, and it should stay that way.
"""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse

import requests

from . import db

UA = os.environ.get("TF_USER_AGENT", "tuckerfile-research/0.1 (public-records journalism harness)")
TEXT_DIR = os.path.join(db.DATA, "text")
MEDIA_DIR = os.path.join(db.DATA, "media")
os.makedirs(TEXT_DIR, exist_ok=True)
os.makedirs(MEDIA_DIR, exist_ok=True)

S = requests.Session()
S.headers["User-Agent"] = UA


def _get(url, **kw):
    kw.setdefault("timeout", 60)
    for attempt in range(3):
        r = S.get(url, **kw)
        if r.status_code in (429, 502, 503, 504):
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def _safe(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120]


def _hms(sec):
    sec = int(float(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def have(binary):
    return shutil.which(binary) is not None


# ======================================================================
# Internet Archive TV News Archive (closed captions of cable news)
# ======================================================================

def tvnews(query='title:("Tucker Carlson Tonight")', collection="TV-FOXNEWSW", rows=100, pages=1, captions=False):
    """Search the TV News Archive. --captions tries to pull caption text (often restricted; we note that)."""
    out = []
    for page in range(1, pages + 1):
        params = {
            "q": f"collection:({collection}) AND {query}" if collection else query,
            "fl[]": ["identifier", "title", "date"],
            "rows": rows,
            "page": page,
            "output": "json",
            "sort[]": "date asc",
        }
        docs = _get("https://archive.org/advancedsearch.php", params=params).json()["response"]["docs"]
        if not docs:
            break
        for d in docs:
            ident = d["identifier"]
            url = f"https://archive.org/details/{ident}"
            text_path, note = None, None
            if captions:
                text_path, note = _tvnews_captions(ident)
            db.upsert_source(url, "tvnews", d.get("title"), d.get("date"), text_path,
                             {"identifier": ident, "captions": note})
            out.append({"url": url, "title": d.get("title"), "date": d.get("date"), "captions": note})
    return out


def _tvnews_captions(ident):
    try:
        meta = _get(f"https://archive.org/metadata/{ident}").json()
    except Exception as e:
        return None, f"metadata error: {e}"
    files = [f["name"] for f in meta.get("files", [])]
    order = (".cc5.srt", ".align.srt", ".cc1.srt", ".srt", ".vtt", ".cc5.txt", ".cc1.txt")
    cand = sorted((f for f in files if f.endswith(order)), key=lambda f: next(i for i, s in enumerate(order) if f.endswith(s)))
    if not cand:
        return None, "no caption file listed (watch it on the details page)"
    raw, name = "", None
    for name in cand:
        try:
            raw = _get(f"https://archive.org/download/{ident}/{urllib.parse.quote(name)}").text
        except Exception:
            raw = ""
        if raw.strip():
            break
    if not raw.strip():
        return None, "caption files restricted for download (captions are still readable on the details page)"
    lines = _srt_or_vtt_to_lines(raw) if name.endswith((".srt", ".vtt")) else [f"[??:??:??] {l}" for l in raw.splitlines() if l.strip()]
    path = os.path.join(TEXT_DIR, _safe(ident) + ".txt")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
    return path, f"ok ({name})"


# ======================================================================
# Wayback Machine: find old pages, pull their text, and preserve new ones
# ======================================================================

def wayback(url_pattern, frm=None, to=None, limit=200, fetch=False):
    """CDX search, e.g. 'dailycaller.com/2010/*' or 'tuckercarlson.com/*'. --fetch extracts page text."""
    params = {"url": url_pattern, "output": "json", "limit": limit, "filter": "statuscode:200",
              "collapse": "urlkey"}
    if frm:
        params["from"] = frm
    if to:
        params["to"] = to
    rows = _get("https://web.archive.org/cdx/search/cdx", params=params).json()
    if not rows:
        return []
    hdr, out = rows[0], []
    for r in rows[1:]:
        d = dict(zip(hdr, r))
        snap = f"https://web.archive.org/web/{d['timestamp']}/{d['original']}"
        text_path = None
        if fetch and "html" in d.get("mimetype", ""):
            text_path = _fetch_page_text(f"https://web.archive.org/web/{d['timestamp']}id_/{d['original']}",
                                         f"wb_{d['timestamp']}_{d['original']}")
            time.sleep(1)
        published = f"{d['timestamp'][:4]}-{d['timestamp'][4:6]}-{d['timestamp'][6:8]}"
        db.upsert_source(snap, "wayback", d["original"], published, text_path, d)
        out.append({"url": snap, "original": d["original"], "date": published, "text": bool(text_path)})
    return out


def _fetch_page_text(url, name):
    from bs4 import BeautifulSoup
    try:
        html = _get(url).text
    except Exception:
        return None
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "header", "aside"]):
        t.decompose()
    text = "\n".join(l.strip() for l in soup.get_text("\n").splitlines() if len(l.strip()) > 2)
    path = os.path.join(TEXT_DIR, _safe(name) + ".txt")
    open(path, "w", encoding="utf-8").write(text)
    return path


def preserve(url):
    """Ask the Wayback Machine to save a page now, so evidence can't quietly disappear."""
    r = S.get(f"https://web.archive.org/save/{url}", timeout=120, allow_redirects=True)
    loc = r.url if "/web/" in r.url else r.headers.get("Content-Location", "")
    snap = loc if loc.startswith("http") else f"https://web.archive.org{loc}" if loc else None
    if snap:
        db.upsert_source(snap, "wayback", url, time.strftime("%Y-%m-%d"), None, {"preserved_from": url})
    return [{"url": url, "status": r.status_code, "snapshot": snap}]


def page(url):
    """Grab any live web page's text as a source (news article, transcript page, press release)."""
    path = _fetch_page_text(url, "web_" + url)
    db.upsert_source(url, "web", url, time.strftime("%Y-%m-%d"), path, {})
    return [{"url": url, "text": bool(path)}]


# ======================================================================
# YouTube / podcasts (yt-dlp, feedparser, Parakeet ASR)
# ======================================================================

def _ydl_opts(**extra):
    opts = {"quiet": True}
    if os.environ.get("TF_YT_COOKIES"):  # a cookies.txt, if YouTube starts 429-ing you
        opts["cookiefile"] = os.environ["TF_YT_COOKIES"]
    opts.update(extra)
    return opts


def youtube(url, limit=50, subs=False, transcribe=False, engine="parakeet"):
    """List a channel/playlist (or one video). subs=true pulls captions; transcribe=true runs Parakeet on the audio if captions fail."""
    import yt_dlp
    with yt_dlp.YoutubeDL(_ydl_opts(extract_flat="in_playlist", playlistend=limit)) as y:
        info = y.extract_info(url, download=False)
    entries = info.get("entries") or [info]
    out = []
    for e in list(entries)[:limit]:
        if e.get("_type") == "playlist" or e.get("ie_key") == "YoutubeTab":
            continue  # channel "tabs" (Videos/Shorts/Live); point at the /videos URL instead
        vid = e.get("id")
        vurl = f"https://www.youtube.com/watch?v={vid}"
        text_path = _yt_subs(vurl, vid) if subs else None
        if transcribe and not text_path:
            audio = _yt_audio(vurl, vid)
            text_path = _transcribe(audio, f"yt_{vid}", engine) if audio else None
        date = e.get("upload_date")
        if date and len(date) == 8:
            date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        db.upsert_source(vurl, "youtube", e.get("title"), date, text_path,
                         {"channel": e.get("channel") or info.get("channel"), "duration": e.get("duration")})
        if not text_path and (subs or transcribe):
            db.upsert_source(vurl, "youtube", None, None, None,
                             {"channel": e.get("channel") or info.get("channel"), "duration": e.get("duration"),
                              "transcript_error": LAST_MEDIA_ERROR.get(vid, "no captions available")})
        out.append({"url": vurl, "title": e.get("title"), "channel": e.get("channel") or info.get("channel"),
                    "date": date, "duration_min": round((e.get("duration") or info.get("duration") or 0) / 60),
                    "subs": bool(text_path)})
    return out


LAST_MEDIA_ERROR = {}


def _yt_subs(vurl, vid):
    import yt_dlp
    base = os.path.join(MEDIA_DIR, f"yt_{vid}")
    opts = _ydl_opts(skip_download=True, writesubtitles=True, writeautomaticsub=True,
                     subtitleslangs=["en", "en-US", "en-orig"], subtitlesformat="vtt", outtmpl=base)
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([vurl])
    except Exception as e:
        LAST_MEDIA_ERROR[vid] = f"captions: {str(e)[:160]}"
        return None
    vtts = [f for f in os.listdir(MEDIA_DIR) if f.startswith(f"yt_{vid}") and f.endswith(".vtt")]
    if not vtts:
        return None
    lines = _srt_or_vtt_to_lines(open(os.path.join(MEDIA_DIR, vtts[0]), encoding="utf-8").read())
    path = os.path.join(TEXT_DIR, f"yt_{vid}.txt")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
    return path


def _yt_audio(vurl, vid):
    import yt_dlp
    opts = _ydl_opts(format="bestaudio/best", outtmpl=os.path.join(MEDIA_DIR, f"yta_{vid}.%(ext)s"))
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(vurl, download=True)
            return y.prepare_filename(info)
    except Exception as e:
        print(f"  audio download failed: {e}")
        LAST_MEDIA_ERROR[vid] = (LAST_MEDIA_ERROR.get(vid, "") + f" | audio: {str(e)[:160]}").strip(" |")
        return None


def _srt_or_vtt_to_lines(raw):
    """Collapse rolling auto-captions into '[HH:MM:SS] text' lines, de-duplicated."""
    out, seen, cur_ts = [], set(), "00:00:00"
    for line in raw.splitlines():
        m = re.match(r"(\d{1,2}):(\d{2}):(\d{2})[.,]\d+\s+-->", line)
        if m:
            cur_ts = f"{int(m.group(1)):02d}:{m.group(2)}:{m.group(3)}"
            continue
        txt = re.sub(r"<[^>]+>", "", line).strip()
        if not txt or txt.isdigit() or txt.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            continue
        if txt in seen:
            continue
        seen.add(txt)
        if len(seen) > 50:
            seen = set(list(seen)[-20:])
        out.append(f"[{cur_ts}] {txt}")
    return out


def podcast(feed_url, limit=20, transcribe=False, engine="parakeet"):
    """Read a podcast RSS feed. transcribe=true downloads audio and runs Parakeet locally (fast on CPU)."""
    import feedparser
    feed = feedparser.parse(feed_url)
    out = []
    for e in feed.entries[:limit]:
        audio = next((l.href for l in e.get("links", []) if l.get("rel") == "enclosure"), None)
        page_url = e.get("link") or audio
        if not page_url:
            continue
        text_path = _transcribe(audio, e.get("title", "ep"), engine) if (transcribe and audio) else None
        db.upsert_source(page_url, "podcast", e.get("title"), e.get("published"), text_path,
                         {"audio": audio, "feed": feed_url})
        out.append({"url": page_url, "title": e.get("title"), "transcribed": bool(text_path)})
    return out


def transcribe(path_or_url, engine="parakeet"):
    """Transcribe any local audio/video file or direct media URL (Parakeet by default, engine=whisper as fallback)."""
    p = _transcribe(path_or_url, os.path.basename(path_or_url), engine)
    if p and path_or_url.startswith("http"):
        db.upsert_source(path_or_url, "media", os.path.basename(path_or_url), None, p, {})
    return [{"input": path_or_url, "transcript": p}]


# NVIDIA Parakeet TDT 0.6B via onnx-asr: no torch/NeMo, runs fine on CPU, much faster than Whisper.
# v2 = English (best for this), v3 = 25 European languages. Override with TF_ASR_MODEL.
ASR_MODEL = os.environ.get("TF_ASR_MODEL", "nemo-parakeet-tdt-0.6b-v2")
_asr = None


def _parakeet():
    global _asr
    if _asr is None:
        import onnx_asr
        try:
            m = onnx_asr.load_model(ASR_MODEL, quantization="int8")
        except Exception:
            m = onnx_asr.load_model(ASR_MODEL)
        _asr = m.with_vad(onnx_asr.load_vad("silero"))
    return _asr


def _to_wav16k(src):
    out = os.path.splitext(src)[0] + ".16k.wav"
    if not os.path.exists(out):
        if not have("ffmpeg"):
            raise RuntimeError("ffmpeg is needed to convert audio for transcription")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-ac", "1", "-ar", "16000", out], check=True)
    return out


def _transcribe(src, name, engine="parakeet"):
    local = src
    if src.startswith("http"):
        local = os.path.join(MEDIA_DIR, _safe(name) + ".mp3")
        if not os.path.exists(local):
            with S.get(src, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(local, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
    lines = None
    if engine == "parakeet":
        try:
            lines = [f"[{_hms(s.start)}] {s.text.strip()}" for s in _parakeet().recognize(_to_wav16k(local)) if s.text.strip()]
        except ImportError:
            print('  (pip install "onnx-asr[cpu,hub]" for Parakeet; trying faster-whisper)')
    if lines is None:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            print('  no transcription engine: pip install "onnx-asr[cpu,hub]"')
            return None
        segs, _ = WhisperModel("small", device="auto", compute_type="int8").transcribe(local, vad_filter=True)
        lines = [f"[{_hms(s.start)}] {s.text.strip()}" for s in segs]
    path = os.path.join(TEXT_DIR, _safe(name) + ".txt")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
    return path


# ======================================================================
# News coverage (GDELT)
# ======================================================================

def gdelt(query='"Tucker Carlson"', start=None, end=None, maxrecords=250):
    """GDELT DOC 2.0 article search. start/end as YYYYMMDDHHMMSS (GDELT only goes back ~3 months for artlist w/o dates)."""
    params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": maxrecords, "sort": "datedesc"}
    if start:
        params["startdatetime"] = start
    if end:
        params["enddatetime"] = end
    r = _get("https://api.gdeltproject.org/api/v2/doc/doc", params=params)
    try:
        arts = r.json().get("articles", [])
    except ValueError:
        return [{"error": r.text[:200]}]
    out = []
    for a in arts:
        db.upsert_source(a["url"], "news", a.get("title"), a.get("seendate", "")[:8], None,
                         {"domain": a.get("domain"), "lang": a.get("language")})
        out.append({"url": a["url"], "title": a.get("title"), "domain": a.get("domain")})
    return out


# ======================================================================
# Courts (CourtListener / RECAP)
# ======================================================================

def courts(query='"Tucker Carlson"', kind="r", limit=50):
    """CourtListener search. kind: r = RECAP dockets, o = opinions. Set COURTLISTENER_TOKEN for higher limits."""
    headers = {}
    if not os.environ.get("COURTLISTENER_TOKEN"):
        return [{"error": "CourtListener needs a free API token: sign up at courtlistener.com, "
                          "then set COURTLISTENER_TOKEN"}]
    headers["Authorization"] = f"Token {os.environ['COURTLISTENER_TOKEN']}"
    data = _get("https://www.courtlistener.com/api/rest/v4/search/", params={"q": query, "type": kind},
                headers=headers).json()
    out = []
    for r in data.get("results", [])[:limit]:
        path = r.get("docket_absolute_url") or r.get("absolute_url") or ""
        url = "https://www.courtlistener.com" + path
        title = r.get("caseName") or r.get("case_name")
        db.upsert_source(url, "court", title, r.get("dateFiled"), None,
                         {"court": r.get("court"), "docket": r.get("docketNumber")})
        out.append({"url": url, "case": title, "filed": r.get("dateFiled"), "court": r.get("court")})
    return out


# ======================================================================
# Money & organizations: SEC EDGAR, ProPublica 990s, FEC committees, LittleSis, Wikidata
# ======================================================================

def edgar(query='"Tucker Carlson"', forms=None, start=None, end=None):
    """SEC full-text search (filings since 2001). SEC asks for a descriptive User-Agent: set TF_USER_AGENT."""
    params = {"q": query}
    if forms:
        params["forms"] = forms
    if start and end:
        params.update({"dateRange": "custom", "startdt": start, "enddt": end})
    data = _get("https://efts.sec.gov/LATEST/search-index", params=params).json()
    terms = [t for t in re.findall(r'"([^"]+)"', query)] or [query]
    out = []
    for i, h in enumerate(data.get("hits", {}).get("hits", [])):
        src = h["_source"]
        adsh, _, fname = h["_id"].partition(":")
        cik = (src.get("ciks") or ["0"])[0].lstrip("0")
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{fname}"
        title = f"{src.get('form')} — {', '.join(src.get('display_names', []))}"
        row = {"url": url, "title": title, "date": src.get("file_date")}
        text_path = None
        if i < 5:  # collect the top hits so they can be read and quoted right away
            text_path = _fetch_page_text(url, f"sec_{adsh}_{fname}")
            if text_path:
                flat = re.sub(r"\s+", " ", open(text_path, encoding="utf-8", errors="replace").read())
                for t in terms:
                    j = flat.lower().find(t.lower())
                    if j >= 0:
                        row["excerpt"] = flat[max(0, j - 200): j + 300]
                        break
                time.sleep(0.3)  # SEC fair-access: stay well under 10 requests/second
        sid = db.upsert_source(url, "filing", title, src.get("file_date"), text_path, {"form": src.get("form")})
        row["source_id"] = sid
        row["next"] = ("quote words from 'excerpt' or read_source(source_id)" if text_path
                       else "collect_page(url) to read it")
        out.append(row)
    return out


def nonprofits(query, filings=False):
    """ProPublica Nonprofit Explorer: find orgs, list their 990s (revenue, PDFs). Good for following foundation money."""
    orgs = _get("https://projects.propublica.org/nonprofits/api/v2/search.json", params={"q": query}).json()
    out = []
    for o in orgs.get("organizations", [])[:25]:
        url = f"https://projects.propublica.org/nonprofits/organizations/{o['ein']}"
        row = {"url": url, "name": o.get("name"), "state": o.get("state"), "ein": o["ein"]}
        if filings:
            detail = _get(f"https://projects.propublica.org/nonprofits/api/v2/organizations/{o['ein']}.json").json()
            row["filings"] = [{"year": f.get("tax_prd_yr"), "revenue": f.get("totrevenue"), "pdf": f.get("pdf_url")}
                              for f in detail.get("filings_with_data", [])[:10]]
        db.upsert_source(url, "nonprofit", o.get("name"), None, None, row)
        out.append(row)
    return out


def fec_committees(query, api_key=None):
    """FEC committees/PACs by name (committee-level money, not individual donors' home details)."""
    key = api_key or os.environ.get("FEC_API_KEY", "DEMO_KEY")
    data = _get("https://api.open.fec.gov/v1/committees/", params={"q": query, "api_key": key, "per_page": 50}).json()
    out = []
    for c in data.get("results", []):
        url = f"https://www.fec.gov/data/committee/{c['committee_id']}/"
        db.upsert_source(url, "fec", c.get("name"), c.get("first_file_date"), None,
                         {"type": c.get("committee_type_full"), "treasurer": c.get("treasurer_name")})
        out.append({"url": url, "name": c.get("name"), "type": c.get("committee_type_full")})
    return out


# LittleSis relationship categories. Family (4) and social (8) are skipped on purpose:
# we're mapping careers, money and institutions, not someone's relatives.
LITTLESIS_CATS = {1: "position", 2: "education", 3: "membership", 5: "donation", 6: "transaction",
                  7: "lobbying", 9: "professional", 10: "ownership", 11: "hierarchy", 12: "generic"}


def littlesis(name):
    """LittleSis power-mapping: who a public figure or org is connected to via jobs, boards, money."""
    found = _get("https://littlesis.org/api/entities/search", params={"q": name}).json().get("data", [])
    out = []
    for ent in found[:3]:
        eid = ent["id"]
        rels = _get(f"https://littlesis.org/api/entities/{eid}/relationships").json().get("data", [])
        for r in rels:
            a = r.get("attributes", {})
            cat = LITTLESIS_CATS.get(a.get("category_id"))
            if not cat:
                continue
            url = f"https://littlesis.org/relationships/{r['id']}"
            desc = a.get("description") or f"{a.get('description1', '')} / {a.get('description2', '')}"
            db.upsert_source(url, "littlesis", desc, a.get("start_date"), None, {"category": cat, "entity": ent["attributes"]["name"]})
            out.append({"url": url, "entity": ent["attributes"]["name"], "category": cat, "desc": desc,
                        "start": a.get("start_date"), "end": a.get("end_date")})
    return out


def wikidata(name):
    """Wikidata facts with dates, for a person or a company: employers, positions, memberships, education, owned by,
    founded by, subsidiaries, parent org, owner of, CEO, chair, board members, director/manager."""
    hits = _get("https://www.wikidata.org/w/api.php", params={
        "action": "wbsearchentities", "search": name, "language": "en", "format": "json", "limit": 1}).json()
    if not hits.get("search"):
        return []
    qid = hits["search"][0]["id"]
    q = f"""
    SELECT ?propLabel ?valueLabel ?start ?end WHERE {{
      VALUES ?p {{ p:P108 p:P39 p:P463 p:P69 p:P127 p:P112 p:P355 p:P749 p:P1830 p:P169 p:P488 p:P3320 p:P1037 }}
      wd:{qid} ?p ?st . ?st ?ps ?value .
      ?prop wikibase:claim ?p ; wikibase:statementProperty ?ps .
      OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }} ORDER BY ?start"""
    rows = _get("https://query.wikidata.org/sparql", params={"query": q, "format": "json"}).json()["results"]["bindings"]
    url = f"https://www.wikidata.org/wiki/{qid}"
    out = [{"url": url, "property": r["propLabel"]["value"], "value": r["valueLabel"]["value"],
            "start": r.get("start", {}).get("value", "")[:10], "end": r.get("end", {}).get("value", "")[:10]} for r in rows]
    db.upsert_source(url, "wikidata", name, None, None, {"career": out})
    return out


# ======================================================================
# Organizational web infrastructure (crt.sh, RDAP, Subfinder, Amass)
# For organization domains: networks, companies, PACs, sites that may be linked. Passive only.
# ======================================================================

def certs(domain):
    """Certificate Transparency (crt.sh): every hostname a domain has ever had a TLS cert for."""
    r = _get("https://crt.sh/", params={"q": f"%.{domain}", "output": "json"}, timeout=120)
    names = {}
    for c in r.json():
        for n in c.get("name_value", "").splitlines():
            n = n.strip().lstrip("*.").lower()
            if n and (n not in names or c.get("not_before", "") < names[n]):
                names[n] = c.get("not_before", "")
    url = f"https://crt.sh/?q=%25.{domain}"
    db.upsert_source(url, "infra", f"crt.sh {domain}", None, None, {"hosts": names})
    return [{"host": n, "first_seen": d[:10]} for n, d in sorted(names.items(), key=lambda x: x[1])]


def rdap(domain):
    """Registration facts via RDAP: registrar, created/expiry dates, nameservers (shared NS = possible link)."""
    d = _get(f"https://rdap.org/domain/{domain}").json()
    events = {e.get("eventAction"): e.get("eventDate", "")[:10] for e in d.get("events", [])}
    registrar = next((e.get("vcardArray", [None, [[None, None, None, "?"]]])[1][1][3]
                      for e in d.get("entities", []) if "registrar" in e.get("roles", [])
                      and e.get("vcardArray")), "?") if d.get("entities") else "?"
    ns = [n.get("ldhName") for n in d.get("nameservers", [])]
    url = f"https://rdap.org/domain/{domain}"
    row = {"domain": domain, "registrar": registrar, "created": events.get("registration"),
           "expires": events.get("expiration"), "nameservers": ns}
    db.upsert_source(url, "infra", f"rdap {domain}", events.get("registration"), None, row)
    return [row]


def subdomains(domain, tool="subfinder"):
    """Passive subdomain discovery with Subfinder or Amass (passive mode). Install the Go binaries first."""
    if tool == "subfinder":
        if not have("subfinder"):
            return [{"error": "subfinder not installed: go install github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest"}]
        cmd = ["subfinder", "-d", domain, "-silent"]
    else:
        if not have("amass"):
            return [{"error": "amass not installed: go install github.com/owasp-amass/amass/v4/...@master"}]
        cmd = ["amass", "enum", "-passive", "-d", domain]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    hosts = sorted({l.strip().split()[0] for l in res.stdout.splitlines() if domain in l})
    db.upsert_source(f"tool://{tool}/{domain}", "infra", f"{tool} {domain}", time.strftime("%Y-%m-%d"), None,
                     {"hosts": hosts})
    return [{"host": h} for h in hosts]


# ======================================================================
# Media verification (ExifTool, ffmpeg keyframes)
# ======================================================================

def exif(path):
    """Read metadata from a submitted photo/video/PDF to check where it came from and whether it was edited."""
    if have("exiftool"):
        res = subprocess.run(["exiftool", "-j", "-G", path], capture_output=True, text=True)
        try:
            data = json.loads(res.stdout)[0]
        except Exception:
            return [{"error": res.stderr or "exiftool returned nothing"}]
    else:
        from PIL import Image, ExifTags
        img = Image.open(path)
        data = {ExifTags.TAGS.get(k, k): str(v) for k, v in img.getexif().items()}
        data["_note"] = "Pillow fallback; install exiftool for full metadata"
    interesting = ("Create", "Modif", "Software", "Make", "Model", "Author", "Creator", "Producer", "History", "Duration")
    return [{k: v for k, v in data.items() if any(w.lower() in k.lower() for w in interesting)} or data]


def keyframes(video, threshold=0.4):
    """Pull scene-change frames from a clip with ffmpeg so they can be reverse-image-searched by hand."""
    if not have("ffmpeg"):
        return [{"error": "ffmpeg not installed"}]
    outdir = os.path.join(MEDIA_DIR, "frames_" + _safe(os.path.basename(video)))
    os.makedirs(outdir, exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", video, "-vf", f"select='gt(scene,{threshold})'",
                    "-vsync", "vfr", os.path.join(outdir, "f%04d.jpg")], check=False)
    frames = sorted(os.listdir(outdir))
    return [{"frames_dir": outdir, "count": len(frames),
             "next": "reverse-search a few frames (TinEye / Google Lens / Yandex) to find the original upload"}]


# ======================================================================
# Discovery: web, news and YouTube search, Wikipedia (finding primary sources to collect)
# ======================================================================

def web_search(query, max_results=8):
    """General web search (DuckDuckGo via ddgs, no API key). Use it to find primary sources, then collect them."""
    from ddgs import DDGS
    res = DDGS().text(query, max_results=int(max_results))
    return [{"title": r.get("title"), "url": r.get("href"), "snippet": (r.get("body") or "")[:300]} for r in res]


def news_search(query, max_results=8):
    """News article search (DuckDuckGo News): recent and archived coverage with dates."""
    from ddgs import DDGS
    res = DDGS().news(query, max_results=int(max_results))
    return [{"title": r.get("title"), "url": r.get("url") or r.get("href"), "date": (r.get("date") or "")[:10],
             "source": r.get("source"), "snippet": (r.get("body") or "")[:300]} for r in res]


def youtube_search(query, limit=8):
    """Search YouTube (via yt-dlp). Returns video URLs, channels, durations and dates; collect one with youtube()."""
    import yt_dlp
    with yt_dlp.YoutubeDL(_ydl_opts(extract_flat=True)) as y:
        info = y.extract_info(f"ytsearch{int(limit)}:{query}", download=False)
    return [{"url": f"https://www.youtube.com/watch?v={e.get('id')}", "title": e.get("title"),
             "channel": e.get("channel"), "duration_min": round((e.get("duration") or 0) / 60),
             "date": e.get("upload_date")} for e in info.get("entries", [])]


def youtube_channel_search(query, channel="@TuckerCarlson", limit=8):
    """Search inside one YouTube channel (e.g. the subject's own channel, where original episodes live)."""
    import yt_dlp
    url = f"https://www.youtube.com/{channel}/search?query={urllib.parse.quote(query)}"
    with yt_dlp.YoutubeDL(_ydl_opts(extract_flat=True, playlistend=int(limit))) as y:
        info = y.extract_info(url, download=False)
    name = info.get("channel") or info.get("uploader")
    return [{"url": f"https://www.youtube.com/watch?v={e.get('id')}", "title": e.get("title"),
             "channel": e.get("channel") or name, "duration_min": round((e.get("duration") or 0) / 60),
             "date": e.get("upload_date")} for e in list(info.get("entries") or [])[:int(limit)]]


def opencorporates(query, kind="officers", jurisdiction=""):
    """Business registries worldwide via OpenCorporates. kind='officers' finds roles a person holds (officer, director,
    agent) with the company; kind='companies' finds companies by name. Needs OPENCORPORATES_API_TOKEN (free for
    journalists). Personal addresses are dropped."""
    token = os.environ.get("OPENCORPORATES_API_TOKEN")
    if not token:
        return [{"error": "OpenCorporates needs an API token (free for journalists: opencorporates.com/api_accounts/new). "
                          "Add it in Settings. Meanwhile use web_search for state registry records and filings_search."}]
    params = {"q": query, "api_token": token, "per_page": 30}
    if jurisdiction:
        params["jurisdiction_code"] = jurisdiction
    data = _get(f"https://api.opencorporates.com/v0.4/{kind}/search", params=params).json()["results"]
    out = []
    if kind == "officers":
        for o in data.get("officers", []):
            o = o["officer"]; c = o.get("company") or {}
            row = {"name": o.get("name"), "position": o.get("position"), "start": o.get("start_date"),
                   "end": o.get("end_date"), "company": c.get("name"), "company_number": c.get("company_number"),
                   "jurisdiction": c.get("jurisdiction_code"), "url": o.get("opencorporates_url")}
            db.upsert_source(row["url"], "registry", f"{row['name']} - {row['position']} - {row['company']}",
                             row["start"], None, row)
            out.append(row)
    else:
        for c in data.get("companies", []):
            c = c["company"]
            row = {"name": c.get("name"), "number": c.get("company_number"), "jurisdiction": c.get("jurisdiction_code"),
                   "status": c.get("current_status"), "incorporated": c.get("incorporation_date"),
                   "dissolved": c.get("dissolution_date"), "type": c.get("company_type"), "url": c.get("opencorporates_url")}
            db.upsert_source(row["url"], "registry", row["name"], row["incorporated"], None, row)
            out.append(row)
    return out


def wikipedia(title):
    """Fetch a Wikipedia article's plain text into the archive (searchable). Good for timelines and leads to sources;
    cite the primary sources it points to, not Wikipedia itself, where you can."""
    r = _get("https://en.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "extracts|info", "explaintext": 1, "inprop": "url", "redirects": 1,
        "titles": title, "format": "json"}).json()
    page = next(iter(r["query"]["pages"].values()))
    if "missing" in page:
        return [{"error": f"no Wikipedia article titled {title!r}; try web_search"}]
    path = os.path.join(TEXT_DIR, _safe("wiki_" + page["title"]) + ".txt")
    open(path, "w", encoding="utf-8").write(page.get("extract", ""))
    url = page.get("fullurl") or f"https://en.wikipedia.org/wiki/{urllib.parse.quote(page['title'])}"
    db.upsert_source(url, "web", f"Wikipedia: {page['title']}", time.strftime("%Y-%m-%d"), path, {})
    return [{"url": url, "title": page["title"], "chars": len(page.get("extract", "")),
             "next": "search_archive or read_source to read it"}]


# ======================================================================
# registry
# ======================================================================

TOOLS = {
    "tvnews": tvnews, "wayback": wayback, "preserve": preserve, "page": page,
    "youtube": youtube, "podcast": podcast, "transcribe": transcribe,
    "gdelt": gdelt, "courts": courts,
    "edgar": edgar, "nonprofits": nonprofits, "fec": fec_committees, "littlesis": littlesis, "wikidata": wikidata,
    "certs": certs, "rdap": rdap, "subdomains": subdomains,
    "exif": exif, "keyframes": keyframes,
    "web_search": web_search, "news_search": news_search, "youtube_search": youtube_search, "wikipedia": wikipedia,
    "opencorporates": opencorporates,
}
