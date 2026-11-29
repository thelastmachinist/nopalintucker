"""Starter tickets: the private-company investigation. Each one asks a question that cited findings can answer."""

SEED = [
    # (title, body, kind, priority)
    ("Who owns and funds Tucker Carlson Network (TCN)?",
     "Identify the operating company (or companies) behind TCN, when it was formed, its officers, and every investor or "
     "funder on record. Start with filings_search / private_offerings (SEC Form D lists related persons), official "
     "announcements and press releases, then business reporting for leads. One finding per fact, dated.", "research", 1),
    ("The Daily Caller: founding partners, early funders, and Carlson's exit",
     "Who co-founded the Daily Caller with Carlson, who funded it at launch, and when and to whom did Carlson sell his "
     "stake? Find the dates, parties and any reported terms, with primary sources where they exist (filings, official "
     "statements, archived About/Team pages via wayback_lookup).", "research", 1),
    ("Companies where Carlson is or was an officer, director or registered agent",
     "Search business registries (opencorporates, if a token is set; otherwise web_search for state registry records) "
     "and SEC filings for entities listing Tucker Carlson as an officer, director, member or agent. For each: entity "
     "name, jurisdiction, role, dates, and the record URL.", "research", 1),
    ("Consumer product brands tied to Carlson",
     "Identify product brands Carlson founded, co-owns or fronts (reporting mentions a nicotine-pouch brand, among "
     "others). For each: operating company, co-founders, investors, launch date, and where his ownership is documented.",
     "research", 1),
    ("Investors and investment firms around Carlson's ventures",
     "Which investment firms and individual investors have put money into Carlson's companies? Document each investment "
     "(who, which company, when, how much if public) from filings, announcements and business reporting, and the "
     "investors' own public business roles.", "research", 2),
    ("Sponsors and advertisers of Carlson's shows since 2023",
     "Which companies sponsor or advertise on Carlson's shows and site since he left Fox? Find official sponsor "
     "listings, ad reads referenced on official pages, and any equity or affiliate relationships with those sponsors.",
     "research", 2),
    ("Trademarks filed by or for Carlson's businesses",
     "Find trademark filings (USPTO and others) whose owner is Carlson or one of his companies: mark, owner entity, filing "
     "date, status. Use web_search for the USPTO/TSDR records and cite the record pages.", "research", 2),
    ("The live events and touring business",
     "Which company runs Carlson's live tours and events, who are its partners and promoters, and how are the events "
     "sold? Cite official event pages, ticketing pages and filings.", "research", 2),
    ("Carlson's employment and contracts with media companies (CNN, MSNBC, Fox)",
     "What is on public record about his contracts, compensation and separation terms with past media employers? Court "
     "filings, official statements and contemporaneous business reporting.", "research", 3),
    ("Nonprofits and foundations connected to Carlson or his companies",
     "Find nonprofits where Carlson or his companies are officers, donors or grantees (ProPublica 990s via the "
     "nonprofits collector). Record roles, years and amounts from the filings.", "research", 3),
]
