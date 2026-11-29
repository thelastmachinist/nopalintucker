# nopalintucker

A disgusting amalgamation of scripts and OSINT tools. I will not be putting any effort into moderating this, so only run it in a virtual machine and at your own discretion.

---

## tuckerfile (the harness)

A deliberately messy, crowdsourced public-records investigation harness. Lots of OSINT
collectors in one place, a ticket queue anyone can work (humans or Claude agents, on any
box), and one rule:

> **No source, no finding.** Every finding needs a primary-source URL, plus a timestamp for audio/video.

## Investigation focus

Every model (the autopilot, the chat window, the ticket planner, Claude via the plugin) follows one focus statement,
editable in **Settings > Investigation focus** (`tf/focus.py`). The default is **Tucker Carlson's connections to
private companies**: companies he founded, owns or invested in; who funds his ventures; partners, officers and board
roles; sponsors and commercial deals; sales of stakes; and money flows. That means primary records first: SEC
filings (`private_offerings` for Form D private fundraises, `filings_search`), business registries (`opencorporates`,
token in Settings), nonprofit 990s, `wikidata` and `littlesis` ownership data, court records, and official pages and
press releases. Broadcasts and transcription are off by default (`collect_video(transcribe=false)`), and bulk
collection is capped.

## The Record: where everything ends up

Every finding is compiled into **one long, sourced timeline article**: *Tucker Carlson: The Record*.
Entries are placed by **when it happened** (`event_date`), grouped by career era and year. Each one
shows the claim, the exact quote, a link to the primary source (at the timestamp), a confidence badge,
and its finding number. It also has a contents sidebar, filtering by text and confidence, an "Undated"
section for findings that still need a date, and a numbered references list.

- **GUI**: the **Record** tab (or `/record` for the full page). **Save snapshot** writes a self-contained
  HTML copy inside the sandbox (`data/exports/`).
- **Era summaries** (optional): "Compile era summaries" has the local model write a short encyclopedic
  summary for each era, plus a lede, **from that era's findings only**. Every sentence must cite a
  finding (`[#12]`, rendered as a footnote link). Sentences without a valid citation are removed
  automatically, and summaries are labeled as model-compiled.
- **Eras** are approximate career periods used only for navigation. Edit `ERAS` in `tf/record.py`.
- CLI: `python harness.py record [--compile]`. MCP: `record_overview`, `date_finding`.
- Findings without an `event_date` fall back to their source's date (e.g. the broadcast date), marked "(date of source)".

## Windows: one-click sandbox with a GUI (no terminal)

`windows/install.ps1` creates a **separate** WSL distro called `nopalintucker` (your other distros
aren't touched), installs everything inside it, and adds a **Desktop shortcut** plus two Start menu entries:

- **nopalintucker**: starts the GUI in the background and opens it in your browser (http://127.0.0.1:8765)
- **Stop nopalintucker**: shuts the sandbox down

Install once (right-click `windows\install.ps1` > "Run with PowerShell", or run this in PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File windows\install.ps1
```

What the sandbox can't do:
- **Read or write your Windows files.** No C: drive mount, and it can't launch Windows programs or use the Windows PATH (`/etc/wsl.conf`).
- **Use admin rights.** It runs as an unprivileged `tf` user with no sudo.
- **Leak data onto Windows.** Data, keys and transcripts stay inside the distro's own disk.

Caveats: WSL settings in `%USERPROFILE%\.wslconfig` (memory, networking, firewall) apply to every distro,
and all WSL distros share one network stack, so the sandbox's localhost is shared with your other distros.

The GUI covers everything the CLI does: ticket board, collectors (with live job logs), search with
timestamped links, findings, spaCy analysis, the Claude agent, settings (API keys), sync, and
updating the code. To remove it all, run `windows\uninstall.ps1`, which deletes the distro and its data.

## Tools over MCP

Every tool is published by one MCP server inside the sandbox at `http://127.0.0.1:8766/mcp`, started
alongside the GUI. That covers tickets, findings, archive search and reading, entities, and all the
collectors. Every model uses the same server, and the rules that matter (no finding without a source
URL, no collectors that look up people's accounts) are enforced in the tools themselves, not just in prompts.

```
local model (Ollama) ─┐
Claude Code / Desktop ─┼─ MCP ─▶ tf/mcp_server.py ─▶ tickets · findings · archive · collectors
any MCP client ───────┘
```

## Local model + chat window

The sandbox runs [`gemma-4-12B-it-uncensored-heretic`](https://huggingface.co/llmfan46/gemma-4-12B-it-uncensored-heretic)
(Q4_K_M GGUF, about 8.5 GB) on your GPU with Ollama, installed per-user inside the sandbox on a private port (11535).

- **Chat**: the 💬 button at the bottom right of the GUI. Ask about tickets, findings and sources; it
  looks things up with the MCP tools and cites what it finds.
- **Ticket worker**: on the Agent tab, choose the engine "local model". It claims tickets, files cited findings and opens child tickets.
- **Settings**: model name, how long it stays in VRAM (`15m` by default; `-1` keeps it loaded), and context size (8K). Gemma 4's thinking mode is off for speed (set `TF_LOCAL_THINK=true` to turn it on).
- CLI: `python harness.py ask "what do we have on the Fuentes interview?"` and `python harness.py agent --engine local`.

The model uses about 9 GB of VRAM while loaded. If another app needs the card, lower the keep-alive.

## Autopilot (the local model, running forever)

Agent tab, **Autopilot > Start**, or tick "start automatically whenever the sandbox starts". From then on:

```
claim ticket ─▶ search web/YouTube/news/archive ─▶ collect + transcribe ─▶ read ─▶ file cited findings ─▶ resolve
     ▲                                                                                                    │
     └──────────────────── fresh memory (new conversation; the database is the only memory) ◀─────────────┘
queue empty? ─▶ read the Record, write up to 3 new tickets for its gaps (max 40/day) ─▶ continue
```

Guardrails for running unattended:
- **Quotes are checked** against the source text (fuzzy, to allow for captions). A quote that isn't there is rejected.
- **Machine findings are marked "unreviewed"** on the Record until a person clicks "mark reviewed" (Findings tab).
  The Record has a "Reviewed by a person only" filter for anything you publish.
- Child tickets are capped (5 per ticket, 4 levels deep), near-duplicate tickets are rejected, and errors mark a ticket
  "stuck" for a human instead of stopping the loop. The Record's era summaries are recompiled every 10 tickets.
- It runs at 32K context, fully on the GPU (about 9.3 GB). Old tool results are trimmed so the ticket and rules always stay in view.

Its tools (29 over MCP) include `web_search`, `news_search`, `youtube_search`, `wikipedia`, `collect_video` (with
Parakeet transcription), `collect_page`, `preserve_page`, `wayback_lookup`, `tv_news_search`, `court_search` and
`filings_search`, on top of the ticket, finding, archive and Record tools. CLI: `python harness.py autopilot`.

## Claude plugin (Claude Code / desktop app)

This repo is also a Claude Code plugin marketplace. The plugin connects Claude to the sandbox's MCP
server and adds a `work-tickets` skill, so it uses your Claude plan instead of an API key. With the sandbox running:

```
/plugin marketplace add thelastmachinist/nopalintucker
/plugin install nopalintucker@nopalintucker
```

Then ask Claude to "work the next nopalintucker ticket" or run `/nopalintucker:work-tickets`.

## Quick start (CLI)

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
