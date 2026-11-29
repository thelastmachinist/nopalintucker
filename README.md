# nopalintucker

A disgusting amalgamation of scripts and OSINT tools. I will not be putting any effort into moderating this, so only run it in a virtual machine and at your own discretion.

---

## tuckerfile (the harness)

A deliberately messy, crowdsourced public-records investigation harness. Lots of OSINT
collectors in one place, a ticket queue anyone can work (humans or Claude agents, on any
box), and one rule:

> **No source, no finding.** Every finding needs a primary-source URL, plus a timestamp for audio/video.

## Quick start

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_sm
python harness.py seed          # starter tickets
python harness.py tools         # what's wired up + which binaries you have
python harness.py ticket list
```

Or in a throwaway container / VM:

```bash
docker build -t tuckerfile .
docker run --rm -it -e ANTHROPIC_API_KEY -v "$PWD/data:/app/data" tuckerfile agent
```

## The loop

1. **Claim** a ticket: `python harness.py ticket claim` (or `ticket claim 7`)
2. **Collect** material: `python harness.py collect <tool> key=value ...`
3. **Read / search** it: `search "regex"`, `sources`, `entities`, `mentions "X"`, `guests`
4. **File findings**: `finding --ticket 7 --claim "..." --url "<timestamped link>" --quote "..." --ts 00:41:12`
5. **Open tickets** for anything you can't crack: `ticket new "Who is 'the guy from Davos' at 14:32 in ep 87?" --parent 7`
6. **Close**: `ticket done 7 "summary"` or `ticket stuck 7 "what's missing"`

Or let Claude do the whole loop: `python harness.py agent` (runs until the queue is empty) /
`agent --once` / `agent --ticket 7`. It uses your own API key and compute, `claude-opus-5-5` by
default (`TF_MODEL` to change). It can run collectors, search the archive, use web search and
fetch, file findings, and spawn child tickets. Server-side refusal fallback is on.

## Tools

| tool | what it does |
|---|---|
| `tvnews` | Internet Archive TV News Archive search; `captions=true` pulls caption text where it's open |
| `youtube` | yt-dlp channel/playlist listing; `subs=true` saves timestamped captions, `transcribe=true` runs Parakeet on the audio when YouTube blocks captions (set `TF_YT_COOKIES` to a cookies.txt if you get 429s) |
| `podcast` / `transcribe` | RSS feeds + local transcription with NVIDIA Parakeet TDT 0.6B (onnx-asr, CPU-friendly, timestamped; `TF_ASR_MODEL=nemo-parakeet-tdt-0.6b-v3` for non-English, `engine=whisper` fallback) |
| `wayback` | Wayback CDX search; `fetch=true` extracts page text (old columns, deleted pages) |
| `preserve` | Save a page to the Wayback Machine *now*, before it vanishes |
| `page` | Grab any live page's text as a source |
| `gdelt` | GDELT news coverage search |
| `courts` | CourtListener / RECAP dockets and opinions |
| `edgar` | SEC full-text filing search |
| `nonprofits` | ProPublica Nonprofit Explorer (990s, revenue, PDFs) |
| `fec` | FEC committees / PACs |
| `littlesis` | Power-mapping: jobs, boards, donations, ownership (family/social relations skipped) |
| `wikidata` | Career skeleton: employers, positions, memberships, with dates |
| `certs` / `rdap` / `subdomains` | crt.sh, RDAP, Subfinder/Amass (passive): **organization** domains only |
| `exif` | ExifTool metadata on submitted media (was this photo edited? when was it made?) |
| `keyframes` | ffmpeg scene frames for reverse-image search to find a clip's original |

Analysis: `search` (regex across all transcripts with links that open at the exact timestamp),
`ner` + `entities` + `mentions` (spaCy: people, orgs, groups, events), `guests` (guest list
from episode titles), `timeline` (every finding in date order), `board` (static HTML board at
`data/board.html`).

`search ... --file-tickets` and `guests --file-tickets` turn hits into verify/research tickets
for the crowd.

## Many workers, many machines

Each box keeps a local SQLite DB in `data/`. To share state, use any git repo or shared folder:

```bash
python harness.py sync export shared/   # then git add/commit/push shared/
python harness.py sync import shared/   # after pulling someone else's
```

Tickets merge by newest update; findings and sources are append-only.

## Scope (please keep it)

Public record about a public figure's career: broadcasts, published writing, guests, court
filings, corporate/nonprofit money, organizational infrastructure. **Not** private people,
personal accounts, contact details, breach data, family, or faces. The point is stuff you can
publish and defend. Misattribution sinks investigations and gets people sued.

Before publishing anything: two sources or a primary clip, full context, and who actually said
it (a guest's words aren't the host's unless he endorses them).
