"""Local model (Ollama, inside the sandbox) wired to the harness through MCP.

The model never touches the database directly: it lists and calls tools on the MCP server
(tf/mcp_server.py) like any other MCP client. Used by the GUI chat window and the local ticket worker.
"""
import asyncio
import collections
import json
import time
import os
import re
import socket

import requests
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from . import db

OLLAMA = os.environ.get("OLLAMA_HOST", "127.0.0.1:11535")
MCP_URL = os.environ.get("TF_MCP_URL", "http://127.0.0.1:8766/mcp")


def model():
    return os.environ.get("TF_LOCAL_MODEL", "hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M")


def keep_alive():
    # How long the model stays in VRAM after its last request ("-1" = always). Other GPU work needs the card back.
    return os.environ.get("TF_LOCAL_KEEPALIVE", "15m")


RULES = """Rules you must follow:
- Use the tools to look things up. Never invent findings, quotes, dates, URLs or ticket numbers.
- When you cite something, give the finding # or the source URL (with timestamp if there is one).
- If the archive doesn't contain the answer, say so plainly and suggest a ticket or a collector to run.
- Quotes are exact words only, and only from primary sources. Keep context; a guest's words are not the host's unless
  he endorses them; a commentator's summary is not anyone's words.
- Public record only: no personal contact details, home addresses, family members, private accounts, or private individuals."""

def chat_system():
    from .focus import focus
    return ("You are the research assistant inside nopalintucker, a crowdsourced public-records investigation.\n"
            f"Investigation focus: {focus()}\n"
            "The user asks about the tickets, findings and archived sources. Look things up with the tools and answer "
            "concisely.\n" + RULES)


def worker_system():
    from .focus import focus
    return f"""You are a research worker inside nopalintucker, a crowdsourced public-records investigation.
Investigation focus: {focus()}
Your findings become the Record, a master timeline. Work exactly ONE ticket, then stop. Stay on the focus.

How to research a company or business connection:
1. Check what's already here: search_archive and list_sources.
2. Primary records first: private_offerings (SEC Form D: private fundraises, lists executives/directors/promoters),
   filings_search (all SEC filings), opencorporates (registries: officers and companies), nonprofits (990s),
   wikidata and littlesis (ownership, founders, board roles), court_search.
3. Then official pages and announcements: web_search / news_search for press releases, company About/Team pages,
   sponsor pages. collect_page them (and preserve_page important ones); wayback_lookup for old or deleted pages.
4. Business reporting is fine as a lead, and as a source when nothing primary exists: say "reported by <outlet>" in the
   claim and use confidence medium or low.
5. Videos and transcripts are rarely needed. Only collect_video (transcribe=false unless you truly need the words)
   if the ticket is about something said on air, and only from the original publisher.
6. File each solid fact with add_finding: careful claim, source_url, event_date, confidence, and quote = the exact
   excerpt (6+ words) from the source that supports it (REQUIRED; it's checked). Only cite URLs you actually got from
   a search or collected; made-up or unopenable URLs are rejected. No trivial findings ("X is a company"): each one
   states a role, ownership, investment, transaction, filing or date. Check relationship direction (who employs whom).
   One fact per finding.
   Name the companies and people precisely; every name in the claim must appear in that source (it's checked).
   event_date = when it happened (deal, filing, announcement date). For an ongoing state ("X owns Y"), use the date
   the source reports it as of (usually its publication date), not a founding date. Wikipedia/news = medium at most.
7. Don't bulk-collect. Cover EVERY part of the ticket's question. A ticket is done only when findings answer it;
   for any part you can't answer, create_ticket with parent_id set to this ticket, small and specific.
8. Finish with resolve_ticket: "done" with a one-paragraph summary, or "stuck" saying what's missing.
""" + RULES


CHAT_SYSTEM = None   # built per call (chat_system); kept for compatibility
WORKER_SYSTEM = None


class LocalLLMError(RuntimeError):
    pass


def status():
    """Is Ollama up, is the model pulled, is it loaded in VRAM?"""
    out = {"ollama": False, "model": model(), "pulled": False, "loaded": False}
    try:
        requests.get(f"http://{OLLAMA}/api/version", timeout=2).raise_for_status()
        out["ollama"] = True
        tags = requests.get(f"http://{OLLAMA}/api/tags", timeout=5).json().get("models", [])
        out["pulled"] = any(m["name"] == model() or m.get("model") == model() for m in tags)
        ps = requests.get(f"http://{OLLAMA}/api/ps", timeout=5).json().get("models", [])
        out["loaded"] = any(m["name"] == model() for m in ps)
    except Exception as e:
        out["error"] = str(e)
    return out


# ------------------------------------------------------------------ tool calling

def ctx():
    # 32K fits fully on a 12 GB card with this model (Gemma 4's sliding-window attention keeps the cache small)
    return int(os.environ.get("TF_LOCAL_CTX", "32768"))


def _budget_trim(msgs, tool_tokens):
    """Keep the conversation inside the context window: shrink the OLDEST tool results first, never the system
    prompt, the task, or the latest results. Otherwise Ollama silently drops the start (the rules and the ticket)."""
    limit = int(ctx() * 0.75) - tool_tokens
    est = lambda: sum(len(str(m.get("content") or "")) for m in msgs) // 3
    i = 2
    while est() > limit and i < len(msgs) - 3:
        m = msgs[i]
        if m.get("role") in ("tool", "user") and i > 1 and len(str(m.get("content") or "")) > 600:
            c = str(m["content"])
            m["content"] = c[:400] + f"\n[... older result trimmed to save memory; {len(c)} chars originally]"
        i += 1
    return msgs


def _ollama_chat(messages, tools=None, fmt=None):
    body = {"model": model(), "messages": messages, "stream": False, "keep_alive": keep_alive(),
            "options": {"num_ctx": ctx(), "temperature": 0.3},
            # Gemma 4 "thinks" by default: thousands of hidden tokens per answer, sometimes leaving no answer at
            # all within the context. Off unless TF_LOCAL_THINK=true.
            "think": os.environ.get("TF_LOCAL_THINK", "false").lower() == "true"}
    if tools:
        body["tools"] = tools
    if fmt:
        body["format"] = fmt
    r = requests.post(f"http://{OLLAMA}/api/chat", json=body, timeout=int(os.environ.get("TF_LOCAL_TIMEOUT", "300")))
    if r.status_code >= 400:
        raise LocalLLMError(r.text[:500])
    return r.json()["message"]


_TOOL_RX = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>|```(?:json|tool_call)?\s*(\{\s*\"name\".*?\})\s*```", re.S)


def _parse_text_calls(text):
    """Fallback for models/templates without native tool calling: <tool_call>{"name":..,"arguments":{..}}</tool_call>."""
    calls = []
    for m in _TOOL_RX.finditer(text or ""):
        try:
            d = json.loads(m.group(1) or m.group(2))
            if "name" in d:
                calls.append({"function": {"name": d["name"], "arguments": d.get("arguments", {})}})
        except json.JSONDecodeError:
            pass
    return calls


def _text_tool_prompt(tool_defs):
    lines = ["You can call tools. To call one, reply with ONLY this (one or more), then wait for the result:",
             '<tool_call>{"name": "tool_name", "arguments": {"arg": "value"}}</tool_call>', "", "Tools:"]
    for t in tool_defs:
        f = t["function"]
        props = ", ".join(f"{k}: {v.get('type', 'any')}" for k, v in f["parameters"].get("properties", {}).items())
        lines.append(f"- {f['name']}({props}): {f['description']}")
    lines.append("When you have the answer, reply normally without any tool_call.")
    return "\n".join(lines)


async def _run(messages, system, emit, max_steps=15, deadline=None):
    async with streamable_http_client(MCP_URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = (await session.list_tools()).tools
            tool_defs = [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                           "parameters": getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})}}
                         for t in listed]
            native = os.environ.get("TF_LOCAL_TOOLMODE", "auto") != "text"
            sys_msg = system if native else system + "\n\n" + _text_tool_prompt(tool_defs)
            msgs = [{"role": "system", "content": sys_msg}] + list(messages)

            tool_tokens = len(json.dumps(tool_defs)) // 3 if native else 0
            repeats = collections.Counter()
            rejections = 0
            for _ in range(max_steps):
                if deadline and time.time() > deadline:
                    emit("⏱️  time limit for this ticket reached")
                    return "(stopped: time limit reached for this ticket)"
                _budget_trim(msgs, tool_tokens)
                try:
                    t_model = time.time()
                    msg = await asyncio.to_thread(_ollama_chat, msgs, tool_defs if native else None)
                    if time.time() - t_model > 60:
                        emit(f"   (model took {time.time() - t_model:.0f}s)")
                except LocalLLMError as e:
                    if native and "tool" in str(e).lower():
                        emit("(model template has no native tool calling; switching to text tool calls)")
                        native = False
                        msgs[0] = {"role": "system", "content": system + "\n\n" + _text_tool_prompt(tool_defs)}
                        continue
                    raise
                calls = msg.get("tool_calls") or ([] if native else _parse_text_calls(msg.get("content", "")))
                if not calls and native:
                    calls = _parse_text_calls(msg.get("content", ""))  # some models print calls as text anyway
                msgs.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
                if not calls:
                    return (msg.get("content") or "").strip()
                for c in calls:
                    name = c["function"]["name"]
                    args = c["function"].get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    key = name + json.dumps(args, sort_keys=True)
                    repeats[key] += 1
                    emit(f"🔧 {name}({json.dumps(args, ensure_ascii=False)[:200]})")
                    if repeats[key] >= 4:
                        emit("🔁 same call repeated 4 times; stopping this ticket")
                        return "(stopped: kept repeating the same tool call)"
                    t0 = time.time()
                    try:
                        res = await session.call_tool(name, args, read_timeout_seconds=float(os.environ.get("TF_TOOL_TIMEOUT", "1500")))
                        text = "\n".join(getattr(b, "text", "") for b in getattr(res, "content", []) or [])
                    except Exception as e:
                        text = f"tool error: {e}"
                    if repeats[key] >= 2:
                        text = (f"NOTE: you already called {name} with exactly these arguments and got this result. "
                                f"Don't repeat it; do something different.\n\n") + text
                    if name == "add_finding":
                        rejections = rejections + 1 if "rejected" in text[:300] else 0
                        if rejections >= 3:
                            text += ("\n\nSTOP: that's 3 rejected findings in a row. Rewording won't fix it: the source "
                                     "doesn't support the claim. Search for a different source (web_search, news_search, "
                                     "private_offerings, opencorporates, wikidata) or resolve the ticket as stuck.")
                    emit(f"   ↳ {time.time() - t0:.0f}s: {' '.join(text.split())[:160]}")
                    if name == "add_finding" and rejections >= 6:
                        emit("🛑 6 rejected findings in a row; stopping this ticket")
                        return "(stopped: kept filing findings the sources don't support)"
                    cap = int(os.environ.get("TF_LOCAL_TOOL_CHARS", "6000"))
                    if len(text) > cap:
                        text = text[:cap] + f"\n[... cut at {cap} chars; narrow the query or page with read_source]"
                    if native:
                        msgs.append({"role": "tool", "tool_name": name, "content": text})
                    else:
                        msgs.append({"role": "user", "content": f"<tool_result name=\"{name}\">\n{text}\n</tool_result>"})
            return "(stopped after too many tool steps; ask a narrower question)"


def chat(messages, emit=print):
    """messages: [{"role": "user"|"assistant", "content": str}, ...]. Returns the model's answer."""
    return asyncio.run(_run(messages, chat_system(), emit))


def work_ticket(ticket, worker, emit=print):
    prior = [{k: f[k] for k in ("id", "claim", "event_date", "reviewed")} for f in db.list_findings(ticket["id"])]
    prompt = (f"Ticket #{ticket['id']} [{ticket['kind']}] {ticket['title']}\n\n{ticket['body']}\n\n"
              f"This ticket is ALREADY CLAIMED for you: don't call claim_ticket. Use worker=\"{worker}\" and "
              f"ticket_id={ticket['id']} in your tool calls.\n"
              + (f"Claims already filed on this ticket (reviewed=0 means nobody has checked them; they may be wrong). "
                 f"Don't re-file them; find primary sources yourself:\n{json.dumps(prior, default=str)}"
                 if prior else "No findings filed on this ticket yet."))
    minutes = int(os.environ.get("TF_LOCAL_TICKET_MINUTES", "30"))
    answer = asyncio.run(_run([{"role": "user", "content": prompt}], worker_system(), emit,
                              max_steps=int(os.environ.get("TF_LOCAL_MAX_STEPS", "40")),
                              deadline=time.time() + minutes * 60))
    emit(f"🤖 {answer[:600]}")
    t = db.get_ticket(ticket["id"])
    if t["status"] == "claimed":
        db.set_status(ticket["id"], "stuck", f"{worker} ended without resolving: {answer[:300]}")
    return db.get_ticket(ticket["id"])


def loop(worker=None, kind=None, once=False, tid=None, emit=print):
    worker = worker or f"local@{socket.gethostname()}"
    while True:
        t = db.claim_next(worker, kind=kind, tid=tid)
        if not t:
            emit("no open tickets")
            return
        emit(f"\n🎟️  #{t['id']} {t['title']}")
        res = work_ticket(t, worker, emit)
        emit(f"  → {res['status']}: {res.get('resolution') or ''}")
        if once or tid:
            return
