---
description: Work nopalintucker investigation tickets with the nopalintucker MCP tools: claim a ticket, research it in the archive and with public-records collectors, file cited findings, open child tickets, resolve it.
when_to_use: When the user asks to work, triage or answer nopalintucker tickets, asks about findings in the investigation, or wants new material collected into the archive.
---

# Working nopalintucker tickets

The nopalintucker sandbox must be running (Start menu > **nopalintucker**). Its MCP server is at
`http://127.0.0.1:8766/mcp`. If the tools fail to connect, ask the user to start it.

## Loop

1. `list_tickets(status="open")`, then `claim_ticket(ticket_id, worker="claude")` (or ticket_id=0 for the next one).
2. `get_ticket` to read it and any findings already filed.
3. Research it:
   - `search_archive` (regex) and `read_source` for transcripts and pages already collected.
   - `list_collectors` then `run_collector` to pull in new public material (YouTube captions or Parakeet
     transcripts, TV News Archive, Wayback, courts, SEC, nonprofits, FEC, LittleSis, Wikidata).
4. File each solid result with `add_finding`: a primary-source URL (the timestamped link from
   `search_archive` when there is one), the exact quote, and a careful claim. One finding per fact.
5. Anything you can't resolve becomes `create_ticket(..., parent_id=<this ticket>)`: small, concrete, self-contained.
6. `resolve_ticket(ticket_id, "done" | "stuck", summary)`.

## Focus

Follow the investigation focus in the MCP server's instructions (by default: his connections to private companies,
meaning ownership, investors, funding, partners, officer/board roles, sponsors, money flows). Primary records first:
`private_offerings` (SEC Form D), `filings_search`, `opencorporates`, `nonprofits`, `wikidata`, `littlesis`, official
pages and press releases. Business reporting is a lead, or a source marked "reported by" when nothing primary exists.

## Rules

- No source, no finding. Quotes are exact words. Interpretation goes in the claim, not the quote.
- Primary sources only: quote people from the original publisher's upload, never a commentary or reaction video.
  `add_finding` rejects videos from channels that aren't on the original-publisher list; only a person can extend
  that list (GUI Settings). `youtube_search` marks and ranks `original_publisher=true` results first.
- Keep context. A guest's words aren't the host's unless he endorses them; say whether he pushed back.
- Public record only: no personal contact details, home addresses, family members, private accounts, or private individuals.
- `certs`, `rdap` and `subdomains` are for organization domains only.
