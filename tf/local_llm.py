"""Local model (Ollama, inside the sandbox) wired to the harness through MCP.

The model never touches the database directly: it lists and calls tools on the MCP server
(tf/mcp_server.py) like any other MCP client. Used by the GUI chat window and the local ticket worker.
"""
import asyncio
import json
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
- Quotes are exact words only. Keep context; a guest's words are not the host's unless he endorses them.
- Public record only: no personal contact details, home addresses, family members, private accounts, or private individuals."""

CHAT_SYSTEM = """You are the research assistant inside nopalintucker, a crowdsourced public-records investigation into \
Tucker Carlson's career (broadcasts, writing, guests he platforms, court records, money). The user asks you about the \
tickets, findings and archived sources. Answer concisely.
""" + RULES

WORKER_SYSTEM = """You are a research worker inside nopalintucker, a crowdsourced public-records investigation into \
Tucker Carlson's career. Work exactly one ticket: research it with the tools, file each solid result with add_finding \
(primary-source URL and event_date, when it was said or happened, required: findings become the master timeline), open child tickets (create_ticket with parent_id) for anything you can't resolve, and \
finish by calling resolve_ticket with status done or stuck and a short summary.
""" + RULES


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

def _ollama_chat(messages, tools=None):
    body = {"model": model(), "messages": messages, "stream": False, "keep_alive": keep_alive(),
            "options": {"num_ctx": int(os.environ.get("TF_LOCAL_CTX", "8192")), "temperature": 0.3},
            # Gemma 4 "thinks" by default: thousands of hidden tokens per answer, sometimes leaving no answer at
            # all within the context. Off unless TF_LOCAL_THINK=true.
            "think": os.environ.get("TF_LOCAL_THINK", "false").lower() == "true"}
    if tools:
        body["tools"] = tools
    r = requests.post(f"http://{OLLAMA}/api/chat", json=body, timeout=900)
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


async def _run(messages, system, emit, max_steps=15):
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

            for _ in range(max_steps):
                try:
                    msg = await asyncio.to_thread(_ollama_chat, msgs, tool_defs if native else None)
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
                    emit(f"🔧 {name}({json.dumps(args, ensure_ascii=False)[:200]})")
                    try:
                        res = await session.call_tool(name, args)
                        text = "\n".join(getattr(b, "text", "") for b in getattr(res, "content", []) or [])
                    except Exception as e:
                        text = f"tool error: {e}"
                    text = text[:12000]
                    if native:
                        msgs.append({"role": "tool", "tool_name": name, "content": text})
                    else:
                        msgs.append({"role": "user", "content": f"<tool_result name=\"{name}\">\n{text}\n</tool_result>"})
            return "(stopped after too many tool steps; ask a narrower question)"


def chat(messages, emit=print):
    """messages: [{"role": "user"|"assistant", "content": str}, ...]. Returns the model's answer."""
    return asyncio.run(_run(messages, CHAT_SYSTEM, emit))


def work_ticket(ticket, worker, emit=print):
    prompt = (f"Ticket #{ticket['id']} [{ticket['kind']}] {ticket['title']}\n\n{ticket['body']}\n\n"
              f"Existing findings: {json.dumps(db.list_findings(ticket['id']), default=str) or 'none'}\n"
              f"Use worker=\"{worker}\" and ticket_id={ticket['id']} in your tool calls.")
    answer = asyncio.run(_run([{"role": "user", "content": prompt}], WORKER_SYSTEM, emit, max_steps=30))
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
