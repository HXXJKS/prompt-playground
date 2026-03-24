"""
Prompt Playground — lightweight FastAPI backend.

Endpoints:
  GET  /                  → serves the frontend UI
  POST /api/render        → renders the Jinja template with supplied variables
  POST /api/chat          → streams an LLM response (OpenAI-compatible)
  GET  /api/models        → lists available models from the configured provider
  POST /api/session/new   → create a new server-side session
  GET  /api/session/:id   → get session info (history, age, TTL)
  DELETE /api/session/:id → delete a session
"""

import os
import json
import uuid
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Template
from openai import OpenAI

load_dotenv()

app = FastAPI(title="Prompt Playground")

TEMPLATE_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_HOURS", "6")) * 3600


# ── Server-side session store ───────────────────────────────────────────────

class Session:
    __slots__ = ("id", "messages", "system_prompt", "model", "created_at", "last_active")

    def __init__(self, session_id: str, system_prompt: str = "", model: str = "gpt-4o"):
        self.id = session_id
        self.messages: List[dict] = []
        self.system_prompt = system_prompt
        self.model = model
        self.created_at = time.time()
        self.last_active = time.time()

    def touch(self):
        self.last_active = time.time()

    def is_expired(self) -> bool:
        return (time.time() - self.last_active) > SESSION_TTL_SECONDS

    def to_dict(self) -> dict:
        age_s = time.time() - self.created_at
        ttl_remaining = max(0, SESSION_TTL_SECONDS - (time.time() - self.last_active))
        return {
            "session_id": self.id,
            "message_count": len(self.messages),
            "system_prompt_length": len(self.system_prompt),
            "model": self.model,
            "created_at": datetime.fromtimestamp(self.created_at).isoformat(),
            "age_minutes": round(age_s / 60, 1),
            "ttl_remaining_minutes": round(ttl_remaining / 60, 1),
        }


_sessions: Dict[str, Session] = {}
_sessions_lock = threading.Lock()


def _get_session(session_id: str) -> Optional[Session]:
    with _sessions_lock:
        s = _sessions.get(session_id)
        if s and s.is_expired():
            del _sessions[session_id]
            return None
        return s


def _create_session(system_prompt: str = "", model: str = "gpt-4o") -> Session:
    sid = uuid.uuid4().hex[:12]
    s = Session(sid, system_prompt=system_prompt, model=model)
    with _sessions_lock:
        _sessions[sid] = s
    return s


def _cleanup_expired():
    with _sessions_lock:
        expired = [k for k, v in _sessions.items() if v.is_expired()]
        for k in expired:
            del _sessions[k]

CANONICAL_EMOTION_MAP = {
    "smirk": ["😏", "🤨", "😐", "😑", "😶", "😬", "😒", "🙄", "🤔"],
    "heart": ["🥰", "😍", "😘", "🤗", "😚", "😙", "❤️"],
    "blush": ["😳", "😊"],
    "sad": ["🙁", "☹️", "😕", "😟", "😨", "😦", "😞", "😧", "🤕", "😮‍💨", "❤️‍🩹"],
    "laugh": ["😄", "😁", "😆", "🤣", "😂", "😋", "😛"],
    "sleep": ["😴", "😪", "🥱"],
    "starry": ["🤩", "🤠", "🥳", "🤯", "😮", "😯", "😲", "❤️‍🔥"],
    "cry": ["😭", "😥", "😢", "😫", "😩", "😖", "😣", "💔"],
    "angry": ["😡", "😤", "😠", "🤬", "😒"],
}


def _emoji_list_string() -> str:
    seen: set = set()
    ordered: list = []
    for emojis in CANONICAL_EMOTION_MAP.values():
        for e in emojis:
            if e not in seen:
                ordered.append(e)
                seen.add(e)
    return " ".join(ordered)


DEFAULT_EMOJI_LIST = _emoji_list_string()


def _load_template() -> str:
    path = TEMPLATE_DIR / "agent-base-prompt.txt"
    return path.read_text(encoding="utf-8")


def _get_openai_client(api_key: Optional[str] = None, base_url: Optional[str] = None) -> OpenAI:
    return OpenAI(
        api_key=api_key or os.getenv("OPENAI_API_KEY", ""),
        base_url=base_url or os.getenv("OPENAI_BASE_URL") or None,
    )


# ── Routes ──────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def serve_ui():
    index = STATIC_DIR / "index.html"
    return HTMLResponse(index.read_text(encoding="utf-8"))


@app.post("/api/render")
async def render_template(request: Request):
    """Render the agent-base-prompt.txt Jinja template with the given variables."""
    body = await request.json()

    base_prompt = body.get("base_prompt", "")
    user = body.get("user", "user")
    device_id = body.get("device_id", "playground-device")
    local_address = body.get("local_address", "")
    weather_info = body.get("weather_info", "")
    emoji_list = body.get("emojiList", DEFAULT_EMOJI_LIST)

    now = datetime.now()
    current_time = body.get("current_time", now.strftime("%I:%M %p").lstrip("0"))
    today_date = body.get("today_date", now.strftime("%B %d, %Y"))
    today_weekday = body.get("today_weekday", now.strftime("%A"))

    raw_template = _load_template()
    template = Template(raw_template)
    rendered = template.render(
        base_prompt=base_prompt,
        user=user,
        device_id=device_id,
        current_time=current_time,
        today_date=today_date,
        today_weekday=today_weekday,
        local_address=local_address,
        weather_info=weather_info,
        emojiList=emoji_list,
    )
    return JSONResponse({"rendered_prompt": rendered})


@app.post("/api/chat")
async def chat(request: Request):
    """Stream an LLM chat completion with optional server-side session persistence.

    If `session_id` is provided, the server stores messages and reuses them
    across requests (survives browser refresh within the TTL window).
    If omitted, behaves statelessly using the `messages` array from the body.
    """
    body = await request.json()

    system_prompt = body.get("system_prompt", "")
    user_messages: List[dict] = body.get("messages", [])
    model = body.get("model", "gpt-4o")
    temperature = body.get("temperature", 0.7)
    api_key = body.get("api_key")
    base_url = body.get("base_url")
    session_id = body.get("session_id")

    session: Optional[Session] = None
    if session_id:
        session = _get_session(session_id)

    if session:
        session.touch()
        if system_prompt:
            session.system_prompt = system_prompt
        if model:
            session.model = model
        # Append the latest user message (last item from the client array)
        if user_messages:
            latest = user_messages[-1]
            if latest not in session.messages:
                session.messages.append(latest)

        full_messages = []
        if session.system_prompt:
            full_messages.append({"role": "system", "content": session.system_prompt})
        full_messages.extend(session.messages)
    else:
        full_messages = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(user_messages)

    client = _get_openai_client(api_key=api_key, base_url=base_url)

    collected_response = []

    def generate():
        try:
            stream = client.chat.completions.create(
                model=model,
                messages=full_messages,
                temperature=temperature,
                stream=True,
            )
            for chunk in stream:
                delta = chunk.choices[0].delta if chunk.choices else None
                if delta and delta.content:
                    collected_response.append(delta.content)
                    yield f"data: {json.dumps({'content': delta.content})}\n\n"

            # Persist assistant reply to session
            if session and collected_response:
                full_text = "".join(collected_response)
                session.messages.append({"role": "assistant", "content": full_text})
                session.touch()

            yield "data: [DONE]\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


# ── Session management endpoints ────────────────────────────────────────────

@app.post("/api/session/new")
async def new_session(request: Request):
    """Create a new server-side session. Returns session_id and TTL info."""
    _cleanup_expired()
    body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    system_prompt = body.get("system_prompt", "")
    model = body.get("model", "gpt-4o")
    session = _create_session(system_prompt=system_prompt, model=model)
    return JSONResponse({
        **session.to_dict(),
        "ttl_hours": SESSION_TTL_SECONDS / 3600,
    })


@app.get("/api/session/{session_id}")
async def get_session(session_id: str):
    """Get session info and message history."""
    session = _get_session(session_id)
    if not session:
        return JSONResponse({"error": "Session not found or expired"}, status_code=404)
    return JSONResponse({
        **session.to_dict(),
        "messages": session.messages,
        "system_prompt": session.system_prompt,
    })


@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str):
    """Delete a session (start over)."""
    with _sessions_lock:
        removed = _sessions.pop(session_id, None)
    return JSONResponse({"deleted": removed is not None})


@app.get("/api/models")
async def list_models(api_key: Optional[str] = None, base_url: Optional[str] = None):
    """Return models from the configured provider (best-effort)."""
    well_known = [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4.1",
        "gpt-4.1-mini",
        "gpt-4.1-nano",
        "o4-mini",
        "deepseek-chat",
        "deepseek-reasoner",
    ]
    try:
        client = _get_openai_client(api_key=api_key, base_url=base_url)
        fetched = client.models.list()
        ids = sorted({m.id for m in fetched.data})
        return JSONResponse({"models": ids})
    except Exception:
        return JSONResponse({"models": well_known})


# ── Static files (CSS/JS) ──────────────────────────────────────────────────
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8899"))
    uvicorn.run("server:app", host=host, port=port, reload=True)
