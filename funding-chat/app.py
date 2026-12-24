"""Funding chat server.  Start it with start.bat, or:  python app.py"""
import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import brain
from guard import RateLimit, redact
from store import Store

HERE = Path(__file__).resolve().parent
COOKIE = "funding_chat"
DAY = 86400
log = logging.getLogger("uvicorn.error")

ENV_TEMPLATE = """# Settings for the funding chat. Keep this file private.

# Password for http://localhost:8000/admin  (user name: ruben)
ADMIN_PASSWORD={password}

# Paste your Claude API key after the = sign, save, and restart.
# Leave it empty to run on the built-in quick answers.
ANTHROPIC_API_KEY=

# auto = Claude if there is a key, quick answers if not.
# Other choices: claude, ollama (free AI on this computer), basic
AI_MODE=auto
CLAUDE_MODEL=claude-opus-5-6
CLAUDE_EFFORT=low
OLLAMA_MODEL=llama3.1

# Spending guard: the most AI answers in any 24 hours, for everyone together.
MAX_AI_ANSWERS_PER_DAY=300
# The most questions one visitor can ask in 24 hours.
MAX_QUESTIONS_PER_VISITOR=50

HOST=127.0.0.1
PORT=8000
"""


def load_env(path):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, eq, value = line.strip().partition("=")
        value = value.strip().strip("\"'")
        if eq and value and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value)


def pick_brain():
    mode = os.environ.get("AI_MODE", "auto").lower()
    if mode == "claude" or (mode == "auto" and os.environ.get("ANTHROPIC_API_KEY")):
        return brain.Claude(os.environ.get("CLAUDE_MODEL", "claude-opus-5-6"),
                            os.environ.get("CLAUDE_EFFORT", "low"))
    if mode == "ollama":
        return brain.Ollama(os.environ.get("OLLAMA_MODEL", "llama3.1"),
                            os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    if mode in ("auto", "basic"):
        return None
    raise ValueError(f"AI_MODE is '{mode}'. Use auto, claude, ollama or basic.")


class Ask(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation: str | None = Field(default=None, max_length=64)


def client_ip(request):
    """The visitor's address. Behind Cloudflare Tunnel the connection comes from this computer."""
    peer = request.client.host if request.client else "?"
    if peer in ("127.0.0.1", "::1") or os.environ.get("TRUST_PROXY") == "1":
        return request.headers.get("cf-connecting-ip") or peer
    return peer


def create_app(facts_path, db_path, ai, admin_password, max_ai=300, max_visitor=50):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    facts, store = brain.Facts(facts_path), Store(db_path)
    per_ip, bad_logins = RateLimit(15, 60), RateLimit(10, 900)
    busy = set()
    status = {"last_error": None}
    app.state.store = store

    @app.middleware("http")
    async def protect(request, call_next):
        length = request.headers.get("content-length", "0")
        if request.method == "POST" and (not length.isdigit() or int(length) > 65536
                                         or "content-length" not in request.headers):
            return JSONResponse({"detail": "Message too long."}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(("/api", "/admin")):
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    def visitor(request: Request):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[\w-]{43}", token):
            raise HTTPException(401, "Please reload the page.")
        return hashlib.sha256(token.encode()).hexdigest()

    @app.get("/")
    def home(request: Request):
        response = FileResponse(HERE / "static" / "index.html")
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[\w-]{43}", token):
            token = secrets.token_urlsafe(32)
        https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(COOKIE, token, max_age=365 * DAY, httponly=True, samesite="lax", secure=https)
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/conversations")
    def conversations(who: str = Depends(visitor)):
        return store.list_for(who)

    @app.get("/api/conversations/{cid}")
    def conversation(cid: str, who: str = Depends(visitor)):
        if not store.owned(cid, who):
            raise HTTPException(404, "Conversation not found.")
        return [{"role": m["role"], "text": m["text"]} for m in store.messages(cid)]

    @app.delete("/api/conversations/{cid}")
    def remove(cid: str, who: str = Depends(visitor)):
        if not store.hide(cid, who):
            raise HTTPException(404, "Conversation not found.")
        return {"ok": True}

    @app.post("/api/chat")
    async def chat(ask: Ask, request: Request, who: str = Depends(visitor)):
        question = redact(ask.message.strip())
        if not question:
            raise HTTPException(422, "Type a question first.")
        if ask.conversation and not store.owned(ask.conversation, who):
            raise HTTPException(404, "Conversation not found.")
        ip = client_ip(request)
        if per_ip.full(ip):
            raise HTTPException(429, "That's a lot of messages at once. Give it a minute and try again.")
        if store.asked_by(who, time.time() - DAY) >= max_visitor:
            raise HTTPException(429, "You've reached today's message limit. " + facts.contact())
        if who in busy:
            raise HTTPException(409, "Still answering your last question.")
        per_ip.hit(ip)
        try:
            facts.load()
        except (OSError, ValueError) as e:
            status["last_error"] = f"facts.md could not be read, still using the previous version: {e}"
            log.error(status["last_error"])
        return StreamingResponse(answer(who, ask.conversation, question), media_type="application/x-ndjson")

    def event(kind, **data):
        return json.dumps({"type": kind, **data}) + "\n"

    def quick(question):
        found = facts.quick_answer(question)
        return found or "I don't have a quick answer for that one. " + facts.contact()

    async def answer(who, cid, question):
        if who in busy:
            yield event("error", text="Still answering your last question.")
            return
        busy.add(who)
        text, source, saved = "", "quick", False
        try:
            cid = cid or store.create(who, question)
            store.add(cid, "user", question, "visitor")
            yield event("start", conversation=cid)
            use_ai = ai is not None and store.ai_calls(time.time() - DAY) < max_ai
            if use_ai:
                store.count_ai_call()
                source = ai.name
                history = [{"role": m["role"], "content": m["text"]} for m in store.messages(cid)][-80:]
                while history[0]["role"] != "user":
                    history.pop(0)
                try:
                    async for piece in ai.stream(facts.system_prompt(), history):
                        text += piece
                        yield event("text", text=piece)
                    if not text.strip():
                        raise brain.BrainError("The AI sent back an empty answer.")
                    status["last_error"] = None
                except brain.Refused:
                    text = f"{brain.SORRY} {facts.contact()}"
                    yield event("replace", text=text)
                except brain.BrainError as e:
                    status["last_error"] = f"{datetime.now():%b %d %H:%M} {e}"
                    log.error("AI problem: %s", e)
                    text, source = quick(question), "quick"
                    yield event("replace", text=text)
            else:
                text = quick(question)
                yield event("text", text=text)
            store.add(cid, "assistant", text, source)
            saved = True
            yield event("done")
        finally:
            busy.discard(who)
            if text.strip() and not saved:  # visitor pressed Stop or closed the page
                store.add(cid, "assistant", text, source)

    # ---- owner pages ----
    basic = HTTPBasic(realm="Funding chat admin")

    def owner(request: Request, login: HTTPBasicCredentials = Depends(basic)):
        ip = client_ip(request)
        if bad_logins.full(ip):
            raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes.")
        good = hmac.compare_digest(login.password.encode(), admin_password.encode())
        if not (good & hmac.compare_digest(login.username.lower().encode(), b"ruben")):
            bad_logins.hit(ip)
            raise HTTPException(401, "Wrong user name or password.",
                                {"WWW-Authenticate": 'Basic realm="Funding chat admin"'})

    @app.get("/admin", dependencies=[Depends(owner)])
    def admin():
        return FileResponse(HERE / "static" / "admin.html")

    @app.get("/admin/api/status", dependencies=[Depends(owner)])
    def admin_status():
        return {"mode": ai.name if ai else "basic", "ai_today": store.ai_calls(time.time() - DAY),
                "ai_limit": max_ai, "last_error": status["last_error"]}

    @app.get("/admin/api/conversations", dependencies=[Depends(owner)])
    def admin_list(q: str = "", offset: int = 0):
        return store.search(redact(q.strip()), offset=max(offset, 0))

    @app.get("/admin/api/conversations/{cid}", dependencies=[Depends(owner)])
    def admin_read(cid: str):
        return store.messages(cid)

    @app.delete("/admin/api/conversations/{cid}", dependencies=[Depends(owner)])
    def admin_erase(cid: str):
        if not store.erase(cid):
            raise HTTPException(404, "Conversation not found.")
        return {"ok": True}

    @app.get("/admin/export.csv", dependencies=[Depends(owner)])
    def admin_export():
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["conversation", "visitor", "time_utc", "who", "answered_by", "message"])
        for r in store.export():
            when = datetime.fromtimestamp(r["created"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            text = r["text"]
            if text.lstrip()[:1] in ("=", "+", "-", "@"):  # stop Excel running it as a formula
                text = "'" + text
            w.writerow([r["conversation"], r["visitor"], when, r["role"], r["source"], text])
        return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="funding-chats.csv"'})

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    return app


def stop(message):
    print("\n" + message + "\n")
    sys.exit(2)


def main():
    env = HERE / ".env"
    if not env.exists():
        env.write_text(ENV_TEMPLATE.format(password=secrets.token_urlsafe(9)), encoding="utf-8")
        print("Made a settings file: .env")
    load_env(env)
    data = Path(os.environ.get("DATA_DIR", HERE / "data"))
    data.mkdir(parents=True, exist_ok=True)
    facts = Path(os.environ.get("FACTS_FILE", HERE / "facts.md"))
    if not facts.exists():
        stop("facts.md is missing. Copy facts.example.md to facts.md and fill in your business facts.")
    password = os.environ.get("ADMIN_PASSWORD", "")
    if len(password) < 8:
        stop("Set ADMIN_PASSWORD in .env to at least 8 characters.")
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            stop(f"Port {port} is already in use. The chat is probably already running: http://localhost:{port}")
    try:
        ai = pick_brain()
        app = create_app(facts, data / "chats.db", ai, password,
                         int(os.environ.get("MAX_AI_ANSWERS_PER_DAY", "300")),
                         int(os.environ.get("MAX_QUESTIONS_PER_VISITOR", "50")))
    except ValueError as e:
        stop(str(e))
    answers = {"claude": "Claude", "ollama": "Ollama on this computer"}.get(
        ai.name if ai else "", "built-in quick answers only (no AI key yet)")
    print(f"\n  Chat page:   http://localhost:{port}"
          f"\n  Your admin:  http://localhost:{port}/admin   user: ruben   password: see ADMIN_PASSWORD in .env"
          f"\n  Answers by:  {answers}"
          "\n\n  Leave this window open. Closing it turns the chat off.\n")
    if "--open" in sys.argv:
        threading.Timer(2, webbrowser.open, [f"http://localhost:{port}"]).start()
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
