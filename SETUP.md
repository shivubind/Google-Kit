# Setup — Client & Server

## Overview

**Server** runs the full agent (AI model, tools, Slack, email).  
**Client** sends requests and displays responses. No heavy deps.

```
┌─────────────┐     HTTP POST      ┌─────────────────────────┐
│   Client    │ ──────────────────▶│   Server                │
│  (light)    │  "Check messages"  │   Agent + tools + Slack │
│             │ ◀──────────────────│   Port 8000             │
└─────────────┘  "Here are your…"  └─────────────────────────┘
```

---

## Prerequisites

- Python 3.10+
- Ollama (for local models): https://ollama.ai
- `.env` with `SLACK_BOT_TOKEN` (and optional SMTP/IMAP for email)

---

## Server Setup

### 1. Install dependencies

```bash
cd ~/Documents/my_agent
pip install -r requirements.txt
ollama pull llama4
```

### 2. Configure

```bash
cp .env.example .env
# Edit .env: add SLACK_BOT_TOKEN, optional SMTP/IMAP
```

### 3. Start server

From parent of `my_agent`:

```bash
cd ~/Documents
adk api_server
```

Or use the helper script:

```bash
cd ~/Documents/my_agent
./start_server.sh
```

Expected: `Uvicorn running on http://localhost:8000`

---

## Client Setup

### 1. Client dependencies (light)

```bash
pip install requests
```

### 2. Run client

**Interactive chat:**
```bash
cd ~/Documents/my_agent
python client.py
```

**Single message:**
```bash
python client.py "What's the weather in London?"
```

**Fresh session:**
```bash
python client.py --new-session
```

**Remote server:**
```bash
python client.py --server http://192.168.1.100:8000 "Hello"
```

---

## Client Options

```bash
python client.py [message] [options]

  --server, -s URL    Server URL (default: http://localhost:8000)
  --user, -u ID      User ID (default: default_user)
  --session ID       Session ID (default: default_session)
  --new-session      Start fresh conversation
```

---

## Run Locally

**Terminal 1 – Server:**
```bash
cd ~/Documents
adk api_server
```

**Terminal 2 – Client:**
```bash
cd ~/Documents/my_agent
python client.py
```

---

## Run Remotely

**On server machine:**
```bash
adk api_server --host 0.0.0.0 --port 8000
```

**On client machine:**
```bash
python client.py --server http://SERVER_IP:8000 "Check messages"
```

---

## Troubleshooting

| Issue | Fix |
|-------|-----|
| Cannot reach server | Start server: `adk api_server` |
| App my_agent not found | Run from parent: `cd ~/Documents && adk api_server` |
| ModuleNotFoundError | Install deps: `pip install -r requirements.txt` |
| Slack/email errors | Check `.env` (SLACK_BOT_TOKEN, SMTP_*, IMAP_*) |
