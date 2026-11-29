"""What the investigation is about. Every model prompt (worker, chat, ticket planner, MCP instructions) reads this,
so changing the focus re-aims the whole system. Override in the GUI (Settings > Investigation focus) or TF_FOCUS."""
import os

DEFAULT_FOCUS = (
    "Tucker Carlson's connections to private companies: companies he founded, owns, co-owns or invested in; who "
    "invested in or funded his ventures (his media companies, product brands, events business); business partners, "
    "officers, directors and board roles; sponsors, advertisers and commercial deals; sales of stakes and how they "
    "were valued; and money flowing between these people and entities. Primary records first: SEC filings (Form D "
    "private offerings), business registries, trademark and court filings, nonprofit 990s, official company pages and "
    "press releases; business reporting as leads. NOT his opinions or on-air political statements, unless they are "
    "part of a business relationship (e.g. promoting a company he has a stake in)."
)


def focus():
    return (os.environ.get("TF_FOCUS") or "").strip() or DEFAULT_FOCUS
