"""Starter tickets."""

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
