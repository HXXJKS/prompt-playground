# Prompt Playground

A standalone tool for internal testers to write, preview, and test prompts against LLMs — without touching the xiaozhi-server.

## Features

- **Prompt Editor** — write your base prompt (the `{{base_prompt}}` portion)
- **Template Preview** — see the fully rendered system prompt after Jinja template processing (using a copy of `agent-base-prompt.txt`)
- **Raw vs Rendered Mode** — test your prompt as-is, or wrapped in the full production template
- **Multi-turn Chat** — converse with the LLM to see how your prompt holds up across turns
- **Model Selector** — switch between GPT-4o, GPT-4.1, DeepSeek, etc.
- **Per-session API Key** — use your own key from the browser, or configure a shared key in `.env`
- **Auto-save** — your prompt and settings persist in `localStorage`

## Quick Start

```bash
cd main/prompt-playground

# 1. Create a virtual environment
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure API key
cp .env.example .env
# Edit .env and add your OPENAI_API_KEY

# 4. Run the server
python server.py
```

Open **http://localhost:8899** in your browser.

## Usage

### Raw Mode (default)
Your base prompt is sent directly as the system message. Good for quick iteration on prompt text.

### Rendered Mode
Your base prompt is injected into the full `agent-base-prompt.txt` template — the same Jinja template used in production. Fill in the template variables (user name, city, weather, etc.) to simulate a realistic session.

Click **"Render Preview"** to see the assembled prompt before chatting.

### API Key
You can either:
- Set `OPENAI_API_KEY` in `.env` (shared for all testers)
- Enter your own key in the header bar (per-session, saved in `localStorage`)

### Non-OpenAI Providers
Set `OPENAI_BASE_URL` in `.env` or use the "Base URL" field in the header to point at DeepSeek, Azure, or any OpenAI-compatible endpoint.

## Project Structure

```
prompt-playground/
├── server.py              # FastAPI backend
├── requirements.txt       # Python dependencies
├── .env.example           # API key template
├── templates/
│   └── agent-base-prompt.txt   # Copy of production template (for preview)
├── static/
│   └── index.html         # Frontend UI (single-page app)
└── README.md
```

## Syncing the Template

The `templates/agent-base-prompt.txt` is a **copy** of `xiaozhi-server/agent-base-prompt.txt`. If the production template changes, update the copy:

```bash
cp ../xiaozhi-server/agent-base-prompt.txt templates/agent-base-prompt.txt
```

## Notes

- This project is **fully isolated** from xiaozhi-server — no imports, no shared runtime
- The xiaozhi-server code is not modified in any way
- Port 8899 is used by default (configurable in `.env`)
