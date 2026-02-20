# tools.py
import json
import os
import re
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from pptx import Presentation

# --- Agent identity (first-time greeting, who you are / what to call the agent) ---

def _agent_state_path() -> Path:
    return Path(__file__).resolve().parent / "agent_state.json"


def get_agent_state() -> str:
    """Returns current agent identity state: user_name and agent_name. If both are empty/null, this is the first run — show the welcome greeting and ask who they are and what to call you. Returns JSON string with user_name and agent_name (or null)."""
    path = _agent_state_path()
    if not path.exists():
        return json.dumps({"user_name": None, "agent_name": None})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return json.dumps({
            "user_name": data.get("user_name"),
            "agent_name": data.get("agent_name"),
        })
    except (json.JSONDecodeError, OSError):
        return json.dumps({"user_name": None, "agent_name": None})


def save_agent_identity(user_name: str, agent_name: str) -> str:
    """Save the user's name and what they want to call the agent. Call this when the user tells you their name and what to call you (e.g. 'I'm Nirav, call you Jarvis'). Persists across sessions."""
    path = _agent_state_path()
    try:
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        data["user_name"] = (user_name or "").strip() or None
        data["agent_name"] = (agent_name or "").strip() or None
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return f"Saved: you're {data['user_name'] or 'unknown'}, and you'll call me {data['agent_name'] or 'the agent'}."
    except OSError as e:
        return f"Could not save: {e}"


# --- Reminders (background timer + desktop notification or print) ---

def _run_reminder(message: str) -> None:
    """Called when a reminder fires: try desktop notification, else print."""
    try:
        subprocess.run(
            ["notify-send", "Reminder", message],
            timeout=5,
            capture_output=True,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        print(f"\n[Reminder] {message}\n", flush=True)


def _parse_reminder_time(time_str: str):
    """Parse time_str like '4:14', '4:14 PM', '16:14', '10am' into (hour, minute). 12h without AM/PM defaults to PM."""
    time_str = time_str.strip().upper().replace(".", ":")
    # Handle attached am/pm: "10AM" -> "10 AM", "3pm" -> "3 PM"
    time_str = re.sub(r"(\d{1,2})\s*(AM|PM)\b", r"\1 \2", time_str, flags=re.IGNORECASE)
    am_pm = None
    if " AM" in time_str:
        time_str = time_str.replace(" AM", "").strip()
        am_pm = "AM"
    if " PM" in time_str:
        time_str = time_str.replace(" PM", "").strip()
        am_pm = "PM"
    parts = re.split(r"[\s:]+", time_str)
    if len(parts) < 1:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        if am_pm == "PM" and hour != 12:
            hour += 12
        elif am_pm == "AM" and hour == 12:
            hour = 0
        elif am_pm is None and 1 <= hour <= 12:
            hour = hour + 12 if hour != 12 else 12  # default to PM
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return (hour, minute)
    except (ValueError, IndexError):
        pass
    return None


def _normalize_reminder_time(time_str: str):
    """Extract time from 'tomorrow at 10am', 'daily at 10:00 AM', '10am' etc.
    Returns (normalized_time_str, days_offset, schedule_str_for_repeating).
    schedule_str_for_repeating is None for one-off, or 'every day 10am' etc for repeating."""
    s = time_str.strip().lower()
    days_offset = 0
    schedule_str = None

    # "tomorrow at 10am" / "tomorrow 10:00 am"
    m = re.search(r"tomorrow\s+(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)", s, re.IGNORECASE)
    if m:
        days_offset = 1
        return (m.group(1).strip(), days_offset, None)

    # "daily at 10:00 AM" / "every day at 10am" / "daily 10am"
    m = re.search(r"(?:daily|every\s+day)\s+(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)", s, re.IGNORECASE)
    if m:
        t = m.group(1).strip()
        schedule_str = f"every day {t}"  # e.g. "every day 10:00 am"
        return (t, 0, schedule_str)

    # "every monday 9am" etc - pass through to set_repeating_reminder
    if re.match(r"every\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|day)\s+", s):
        return (s, 0, s)

    # Plain time: "10am", "10:00 AM"
    return (s, 0, None)


def set_reminder(message: str, time_str: str, days_offset: int = 0) -> str:
    """Set a reminder for a given time. time_str examples: '4:14', '4:14 PM', '16:14', '10am', 'tomorrow at 10am'.
    days_offset: add N days (e.g. 1 for tomorrow). If 0 and time has passed, uses tomorrow."""
    parsed = _parse_reminder_time(time_str)
    if not parsed:
        return f"Could not parse time '{time_str}'. Use formats like '4:14', '4:14 PM', '16:14', or '10am'."
    hour, minute = parsed
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if days_offset > 0:
        target += timedelta(days=days_offset)
    elif target <= now:
        target += timedelta(days=1)
    delay_seconds = (target - now).total_seconds()
    if delay_seconds <= 0:
        return "That time has already passed today. Say a time later than now (e.g. 4:14 PM)."
    timer = threading.Timer(delay_seconds, _run_reminder, args=[message])
    timer.daemon = True
    timer.start()
    return f"Reminder set for {target.strftime('%I:%M %p')} ({target.strftime('%H:%M')}): \"{message}\"."


# --- Repeating reminders (cron-style) ---

_scheduler_thread = None
_scheduler_jobs = []


def _scheduler_loop() -> None:
    import schedule
    while True:
        schedule.run_pending()
        threading.Event().wait(60)


def set_repeating_reminder(message: str, schedule_str: str) -> str:
    """Set a repeating reminder. schedule_str examples: 'every monday 9am', 'every day 8am', 'every friday 5pm'. Message is the reminder text."""
    try:
        import schedule
    except ImportError:
        return "Repeating reminders require: pip install schedule"
    schedule_str = schedule_str.strip().lower()
    msg = message.strip()
    if not msg:
        return "Provide a reminder message."
    # Parse "every <day> <time>" or "every day <time>"
    m = re.match(r"every\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|day)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", schedule_str)
    if not m:
        return "Use format: 'every monday 9am', 'every day 8am', or 'every friday 5pm'."
    day_name, hour_s, minute_s, am_pm = m.group(1), m.group(2), m.group(3) or "0", (m.group(4) or "am").lower()
    try:
        hour = int(hour_s)
        minute = int(minute_s)
        if am_pm == "pm" and hour != 12:
            hour += 12
        elif am_pm == "am" and hour == 12:
            hour = 0
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            return "Invalid time."
    except ValueError:
        return "Invalid time in schedule."
    global _scheduler_thread, _scheduler_jobs
    job = None
    if day_name == "day":
        job = schedule.every().day.at(f"{hour:02d}:{minute:02d}").do(_run_reminder, msg)
    else:
        job = getattr(schedule.every(), day_name).at(f"{hour:02d}:{minute:02d}").do(_run_reminder, msg)
    _scheduler_jobs.append(job)
    if _scheduler_thread is None or not _scheduler_thread.is_alive():
        _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
        _scheduler_thread.start()
    return f"Repeating reminder set: every {day_name} at {hour_s}:{minute_s} {am_pm} — \"{msg}\". (Runs while this app is open.)"


# --- Email check (IMAP) ---

def check_email(max_emails: int = 10) -> str:
    """Check the inbox and return recent emails (subject, from, date). Set IMAP_HOST (e.g. imap.gmail.com), IMAP_USER, IMAP_PASSWORD in .env. For Gmail use the same App Password as SMTP."""
    host = os.environ.get("IMAP_HOST", "").strip()
    user = os.environ.get("IMAP_USER", os.environ.get("SMTP_USER", "")).strip()
    raw_pass = (os.environ.get("IMAP_PASSWORD", os.environ.get("SMTP_PASSWORD", "")) or "").strip()
    password = raw_pass.strip('"\'').replace(" ", "")
    if not host or not user or not password:
        return "Email check not configured. Set IMAP_HOST (e.g. imap.gmail.com), IMAP_USER, IMAP_PASSWORD in .env."
    try:
        import imaplib
        import email
        from email.header import decode_header
        max_emails = max(1, min(50, int(max_emails)))
        mail = imaplib.IMAP4_SSL(host, timeout=15)
        mail.login(user, password)
        mail.select("INBOX")
        _, data = mail.search(None, "ALL")
        ids = data[0].split()
        ids = ids[-max_emails:] if len(ids) > max_emails else ids
        lines = []
        for eid in reversed(ids):
            _, msg_data = mail.fetch(eid, "(RFC822)")
            for part in msg_data:
                if isinstance(part, tuple):
                    msg = email.message_from_bytes(part[1])
                    subj = msg.get("Subject", "")
                    if subj:
                        decoded = decode_header(subj)[0]
                        subj = decoded[0].decode(decoded[1] or "utf-8", errors="replace") if isinstance(decoded[0], bytes) else decoded[0]
                    from_ = msg.get("From", "")[:60]
                    date_ = msg.get("Date", "")[:30]
                    lines.append(f"From: {from_}\nDate: {date_}\nSubject: {subj}\n")
        mail.logout()
        return "\n".join(lines) if lines else "No recent emails."
    except Exception as e:
        return f"Email check failed: {e}"


# --- Weather ---

def get_weather(location: str) -> str:
    """Get current weather for a location (city name or 'city, country'). Uses a free API; no key required."""
    if not location or not location.strip():
        return "Provide a location (e.g. Mumbai, London)."
    try:
        import requests
        r = requests.get(
            f"https://wttr.in/{requests.utils.quote(location.strip())}?format=%l:+%C+%t+%h+%w",
            timeout=10,
            headers={"User-Agent": "curl/7.64.1"},
        )
        r.raise_for_status()
        return r.text.strip()
    except Exception as e:
        return f"Weather lookup failed: {e}"


# --- Memory: preferences, context, daily log, long-term memory ---

def _prefs_path() -> Path:
    return Path(__file__).resolve().parent / "prefs.json"


def _memory_path() -> Path:
    return Path(__file__).resolve().parent / "memories.json"


def _log_path() -> Path:
    return Path(__file__).resolve().parent / "daily_log.txt"


def get_preference(key: str) -> str:
    """Get a stored preference (e.g. timezone, language). key examples: timezone, language."""
    path = _prefs_path()
    if not path.exists():
        return json.dumps({"value": None})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return json.dumps({"value": data.get(key)})
    except (json.JSONDecodeError, OSError):
        return json.dumps({"value": None})


def set_preference(key: str, value: str) -> str:
    """Store a preference (e.g. timezone=Asia/Kolkata, language=en). Persists across sessions."""
    path = _prefs_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    data[key.strip()] = value.strip() if value else None
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return f"Set {key} = {value}."
    except OSError as e:
        return f"Failed to save: {e}"


def _get_auto_reply_config() -> tuple[bool, str]:
    """Return (enabled, message) for auto-reply. Stored in prefs.json."""
    path = _prefs_path()
    if not path.exists():
        return (False, "Thanks! I'll get back to you soon.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        enabled = bool(data.get("auto_reply_enabled"))
        msg = data.get("auto_reply_message") or "Thanks! I'll get back to you soon."
        return (enabled, msg)
    except (json.JSONDecodeError, OSError):
        return (False, "Thanks! I'll get back to you soon.")


def enable_auto_reply(message: str = "Thanks! I'll get back to you soon.") -> str:
    """Turn on auto-reply for new Slack messages. When a new message is detected (e.g. via heartbeat), the bot will post this message to that channel/DM. message: the reply text (default: Thanks! I'll get back to you soon.)."""
    path = _prefs_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    data["auto_reply_enabled"] = True
    data["auto_reply_message"] = (message or "Thanks! I'll get back to you soon.").strip()
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return f"Auto-reply on. I'll reply to new Slack messages with: \"{data['auto_reply_message']}\""
    except OSError as e:
        return f"Failed to save: {e}"


def disable_auto_reply() -> str:
    """Turn off auto-reply for new Slack messages."""
    path = _prefs_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    data["auto_reply_enabled"] = False
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return "Auto-reply off. I won't reply automatically to new messages."
    except OSError as e:
        return f"Failed to save: {e}"


def get_auto_reply_status() -> str:
    """Return whether auto-reply is on and the current reply message."""
    enabled, msg = _get_auto_reply_config()
    return json.dumps({"enabled": enabled, "message": msg})


# --- Model Switching ---

def list_available_models() -> str:
    """List all available AI models you can switch to. Returns model names and descriptions."""
    models = {
        # Local Ollama models (free, fast)
        "llama4": "Llama 4 67GB (local) - Best overall, good for most tasks",
        "qwen3-vl-2b": "Qwen 3 Vision 2B (local) - Lightweight, vision capable, 4.3GB",
        "qwen3-vl-8b": "Qwen 3 Vision 8B (local) - Better quality, vision capable",
        "llama3.2-3b": "Llama 3.2 3B (local) - Very fast, lightweight, 2GB",
        "gpt-oss-20b": "GPT-OSS 20B (local) - Open source GPT alternative",
        

    }
    return "Available models:\n\n" + "\n".join(f"- {k}: {v}" for k, v in models.items())


def get_current_model() -> str:
    """Get the currently selected model name."""
    path = _prefs_path()
    if not path.exists():
        return json.dumps({"model": "llama4"})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return json.dumps({"model": data.get("model", "llama4")})
    except (json.JSONDecodeError, OSError):
        return json.dumps({"model": "llama4"})


def set_model(model_name: str) -> str:
    """Switch to a different AI model. model_name: llama4, qwen3-vl-2b, qwen3-vl-8b, llama3.2-3b, gpt-oss-20b, gemini, gpt4, or claude. Note: Requires restart to take effect."""
    valid = {"llama4", "qwen3-vl-2b", "qwen3-vl-8b", "llama3.2-3b", "gpt-oss-20b", "gemini", "gpt4", "claude"}
    model_name = model_name.strip().lower()
    if model_name not in valid:
        return f"Invalid model '{model_name}'. Use list_available_models() to see options."
    path = _prefs_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    data["model"] = model_name
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return f"Model set to {model_name}. Restart the agent for this to take effect."
    except OSError as e:
        return f"Failed to save: {e}"


def get_context() -> str:
    """Get current project/session context (project name and notes) if set."""
    path = _prefs_path()
    if not path.exists():
        return json.dumps({"project": None, "notes": None})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return json.dumps({"project": data.get("current_project"), "notes": data.get("context_notes")})
    except (json.JSONDecodeError, OSError):
        return json.dumps({"project": None, "notes": None})


def set_context(project: str, notes: str = "") -> str:
    """Set current project and optional notes for session context."""
    path = _prefs_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    data["current_project"] = project.strip() if project else None
    data["context_notes"] = notes.strip() if notes else None
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return f"Context set: project={project}, notes={notes[:50]}..." if notes and len(notes) > 50 else f"Context set: project={project}, notes={notes}."
    except OSError as e:
        return f"Failed to save: {e}"


def log_daily(entry: str) -> str:
    """Append an entry to the daily log (timestamped). Use for journaling or daily notes."""
    path = _log_path()
    line = f"[{datetime.now().isoformat()}] {entry.strip()}\n"
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
        return "Logged."
    except OSError as e:
        return f"Failed to log: {e}"


def get_daily_log(date_str: str = "") -> str:
    """Get daily log entries. date_str: optional 'YYYY-MM-DD' for a specific day; empty = today."""
    path = _log_path()
    if not path.exists():
        return "No log entries yet."
    target = date_str.strip() if date_str else datetime.now().strftime("%Y-%m-%d")
    try:
        lines = path.read_text(encoding="utf-8").strip().split("\n")
        out = [ln for ln in lines if ln.startswith(f"[{target}") or (not date_str and target in ln)]
        return "\n".join(out) if out else f"No entries for {target}."
    except (OSError, ValueError):
        return "Could not read log."


def add_memory(content: str) -> str:
    """Store a long-term memory (fact or note). Use for things to remember across sessions."""
    path = _memory_path()
    items = []
    if path.exists():
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    items.append({"content": content.strip(), "date": datetime.now().isoformat()})
    if len(items) > 500:
        items = items[-500:]
    try:
        path.write_text(json.dumps(items, indent=2), encoding="utf-8")
        return "Memory saved."
    except OSError as e:
        return f"Failed to save: {e}"


def get_memories(query: str = "") -> str:
    """Search long-term memory by keyword. query: optional keyword; if empty, return recent memories."""
    path = _memory_path()
    if not path.exists():
        return "No memories stored."
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not items:
            return "No memories stored."
        query = query.strip().lower()
        if query:
            matches = [m for m in items if query in m.get("content", "").lower()]
        else:
            matches = items[-20:]
        if not matches:
            return f"No memories matching '{query}'."
        lines = [f"- {m.get('content', '')} ({m.get('date', '')[:10]})" for m in reversed(matches)]
        return "\n".join(lines[:30])
    except (json.JSONDecodeError, OSError):
        return "Could not read memories."


def _slack_client():
    """Returns Slack WebClient if SLACK_BOT_TOKEN is set, else None."""
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        return None
    from slack_sdk import WebClient
    return WebClient(token=token)


def _slack_required() -> str:
    """Message when Slack bot token is not configured."""
    return "Slack not configured. Set SLACK_BOT_TOKEN in .env (Bot token from Slack app OAuth & Permissions)."


# --- Email (SMTP) ---

def _email_configured() -> bool:
    """True if SMTP is configured in environment."""
    return bool(
        os.environ.get("SMTP_HOST")
        and os.environ.get("SMTP_USER")
        and os.environ.get("SMTP_PASSWORD")
    )


def _email_required() -> str:
    return "Email not configured. Set SMTP_HOST, SMTP_USER, SMTP_PASSWORD in .env (and optionally SMTP_PORT=587, EMAIL_FROM)."


def test_email_config() -> str:
    """Test if email (SMTP) is configured correctly by attempting to connect. Returns success or error message."""
    if not _email_configured():
        return _email_required()
    import smtplib
    try:
        host = os.environ.get("SMTP_HOST", "").strip()
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER", "").strip()
        raw_pass = (os.environ.get("SMTP_PASSWORD", "") or "").strip()
        password = raw_pass.strip('"\'').replace(" ", "")
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            smtp.starttls()
            smtp.login(user, password)
        return f"✅ Email configured correctly! SMTP: {host}:{port}, User: {user}"
    except Exception as e:
        err = str(e)
        if "535" in err or "Username and Password not accepted" in err:
            return (
                "❌ Gmail 535: Login rejected. Checklist:\n"
                "1. Use App Password from https://myaccount.google.com/apppasswords\n"
                "2. SMTP_USER must be full email (e.g. you@gmail.com)\n"
                "3. Remove spaces from SMTP_PASSWORD\n"
                "4. Restart agent after editing .env"
            )
        return f"❌ Email test failed: {e}"


def send_email(to_email: str, subject: str, body: str) -> str:
    """Send a plain-text email. to_email: recipient address. subject: subject line. body: email body. Requires SMTP_HOST, SMTP_USER, SMTP_PASSWORD in .env."""
    if not _email_configured():
        return _email_required()
    import smtplib
    from email.mime.text import MIMEText
    from email.utils import formataddr
    to_email = to_email.strip()
    if not to_email or "@" not in to_email:
        return "Invalid recipient: provide a valid email address."
    try:
        host = os.environ.get("SMTP_HOST", "").strip()
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER", "").strip()
        raw_pass = (os.environ.get("SMTP_PASSWORD", "") or "").strip()
        password = raw_pass.strip('"\'').replace(" ", "")
        from_addr = os.environ.get("EMAIL_FROM", user).strip()
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = formataddr(("Agent", from_addr))
        msg["To"] = to_email
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.sendmail(from_addr, [to_email], msg.as_string())
        return f"Email sent to {to_email}."
    except Exception as e:
        err = str(e)
        if "535" in err or "Username and Password not accepted" in err or "BadCredentials" in err:
            return (
                "Gmail 535: Login rejected. Checklist: (1) Use App Password from "
                "https://myaccount.google.com/apppasswords for the SAME account as SMTP_USER. "
                "(2) SMTP_USER must be full email (e.g. you@gmail.com). (3) Restart the agent after editing .env."
            )
        return f"Failed to send email: {e}"


def send_email_with_attachment(to_email: str, subject: str, body: str, file_path: str) -> str:
    """Send an email with a file attachment (e.g. PDF). to_email, subject, body as in send_email. file_path: full path to the file to attach."""
    if not _email_configured():
        return _email_required()
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.base import MIMEBase
    from email import encoders
    from email.utils import formataddr
    to_email = to_email.strip()
    if not to_email or "@" not in to_email:
        return "Invalid recipient: provide a valid email address."
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return f"File not found: {file_path}"
    try:
        host = os.environ.get("SMTP_HOST", "").strip()
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER", "").strip()
        raw_pass = (os.environ.get("SMTP_PASSWORD", "") or "").strip()
        password = raw_pass.strip('"\'').replace(" ", "")
        from_addr = os.environ.get("EMAIL_FROM", user).strip()
        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = formataddr(("Agent", from_addr))
        msg["To"] = to_email
        msg.attach(MIMEText(body, "plain", "utf-8"))
        with open(path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=path.name)
        msg.attach(part)
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.sendmail(from_addr, [to_email], msg.as_string())
        return f"Email with attachment '{path.name}' sent to {to_email}."
    except Exception as e:
        err = str(e)
        if "535" in err or "Username and Password not accepted" in err or "BadCredentials" in err:
            return (
                "Gmail 535: Login rejected. Checklist: (1) Use App Password from "
                "https://myaccount.google.com/apppasswords for the SAME account as SMTP_USER. "
                "(2) SMTP_USER must be full email (e.g. you@gmail.com). (3) Restart the agent after editing .env."
            )
        return f"Failed to send email: {e}"


def fetch_url_content(url: str) -> str:
    """Fetches a URL and returns the main text content (for research/summarizing). Use before generating PDF or PPT from a link."""
    try:
        import requests
        from bs4 import BeautifulSoup
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agent/1.0)"})
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text[:50000] or "No text extracted."
    except Exception as e:
        return f"Failed to fetch URL: {e}"


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web and return titles, snippets, and URLs. Use for research or finding links. max_results: 1-10."""
    try:
        from ddgs import DDGS
        max_results = max(1, min(10, int(max_results)))
        results = DDGS().text(query, max_results=max_results, backend="auto")
        if not results:
            return "No search results found."
        lines = []
        for i, r in enumerate(results, 1):
            title = r.get("title", "")
            body = r.get("body", "")
            href = r.get("href", "")
            lines.append(f"{i}. {title}\n   {body}\n   {href}")
        return "\n\n".join(lines)
    except ImportError:
        return "Web search requires: pip install ddgs"
    except Exception as e:
        return f"Search failed: {e}"


def fetch_multiple_pages(urls: str) -> str:
    """Fetch multiple URLs and return combined text. Pass URLs as a newline-separated or comma-separated string. Returns content from each page with a source label (max ~20k chars per page)."""
    if not urls or not urls.strip():
        return "No URLs provided. Give a comma- or newline-separated list of URLs."
    raw = re.split(r"[\n,]+", urls.strip())
    url_list = [u.strip() for u in raw if u.strip() and u.strip().startswith(("http://", "https://"))]
    if not url_list:
        return "No valid URLs found. Use full URLs starting with http:// or https://."
    url_list = url_list[:10]
    out = []
    for url in url_list:
        try:
            import requests
            from bs4 import BeautifulSoup
            r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agent/1.0)"})
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            text = re.sub(r"\n{3,}", "\n\n", text)
            block = text[:20000] or "No text extracted."
            out.append(f"[Source: {url}]\n{block}")
        except Exception as e:
            out.append(f"[Source: {url}]\nFailed: {e}")
    return "\n\n---\n\n".join(out)


def summarize_url(url: str, max_sentences: int = 10) -> str:
    """Fetch a URL and return a short extractive summary (first max_sentences sentences). Use to quickly summarize an article or doc. max_sentences: 5-30."""
    try:
        import requests
        from bs4 import BeautifulSoup
        max_sentences = max(5, min(30, int(max_sentences)))
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agent/1.0)"})
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = soup.get_text(separator=" ", strip=True)
        text = re.sub(r"\s+", " ", text)
        sentences = re.split(r"(?<=[.!?])\s+", text)
        sentences = [s.strip() for s in sentences if len(s.strip()) > 20]
        summary = " ".join(sentences[:max_sentences])
        return summary.strip() or "Could not extract summary."
    except Exception as e:
        return f"Failed to summarize URL: {e}"


def browser_extract(url: str) -> str:
    """Load a URL in a headless browser (Playwright) and return the visible text. Use for JS-rendered or dynamic pages that fetch_url_content cannot parse. Requires: pip install playwright && playwright install chromium."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(2000)
            text = page.evaluate("() => document.body.innerText")
            browser.close()
        text = re.sub(r"\n{3,}", "\n\n", text)
        return (text or "No text.")[:50000]
    except ImportError:
        return "Browser extract requires: pip install playwright && playwright install chromium"
    except Exception as e:
        return f"Browser extract failed: {e}"


def browser_fill_submit(url: str, form_selector: str, fields: str) -> str:
    """Fill a web form and submit. url: page URL. form_selector: CSS selector for the form (e.g. 'form#login'). fields: JSON object of field names/selectors to values, e.g. '{\"#email\": \"user@example.com\", \"#password\": \"secret\"}'. Returns the page text after submit (or error)."""
    try:
        import json as _json
        from playwright.sync_api import sync_playwright
        field_map = _json.loads(fields) if isinstance(fields, str) else fields
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1000)
            for selector, value in field_map.items():
                try:
                    page.fill(selector.strip(), str(value))
                except Exception:
                    pass
            form = page.query_selector(form_selector.strip())
            if form:
                form.evaluate("f => f.submit()")
                page.wait_for_timeout(3000)
            text = page.evaluate("() => document.body.innerText")
            browser.close()
        return (text or "Done.")[:15000]
    except ImportError:
        return "Form submit requires: pip install playwright && playwright install chromium"
    except Exception as e:
        return f"Form submit failed: {e}"


def _pdf_safe_text(s: str) -> str:
    """Replace Unicode that Helvetica can't render and avoid layout errors."""
    if not s:
        return s
    for a, b in (
        ("\u2013", "-"), ("\u2014", "--"), ("\u2018", "'"), ("\u2019", "'"),
        ("\u201c", '"'), ("\u201d", '"'), ("\u2026", "..."), ("\u00a0", " "),
    ):
        s = s.replace(a, b)
    return "".join(c if ord(c) < 128 else "?" for c in s)


def _pdf_wrap(line: str, width: int = 72) -> list[str]:
    """Break line into chunks that fit in PDF width; avoid 'Not enough horizontal space'."""
    out = []
    for part in line.split():
        while len(part) > width:
            out.append(part[:width])
            part = part[width:]
        if part:
            if out and len(out[-1]) + 1 + len(part) <= width:
                out[-1] = out[-1] + " " + part
            else:
                out.append(part)
    return out if out else [""]


def _pdf_write_paragraph(pdf, w: int, text: str, font_size: int = 11, spacing: float = 1.2) -> None:
    """Write a paragraph with word wrap; font_size and line height = font_size * spacing."""
    pdf.set_font("Helvetica", size=font_size)
    line_height = font_size * spacing / 2.0
    for chunk in _pdf_wrap(_pdf_safe_text(text), width=72):
        if chunk:
            pdf.multi_cell(w, line_height, chunk, ln=True)


def generate_pdf(title: str, content: str) -> str:
    """Generates a well-formatted PDF: title page, sections (from search results or paragraphs), proper spacing."""
    try:
        from fpdf import FPDF
        title_safe = _pdf_safe_text(title[:200])
        safe_name = re.sub(r"[^a-zA-Z0-9_\s-]", "", title_safe).replace(" ", "_")[:50]
        path = Path(tempfile.gettempdir()) / f"{safe_name}.pdf"
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()
        w = 180

        # --- Title (cover style) ---
        pdf.set_font("Helvetica", "B", size=18)
        pdf.multi_cell(w, 10, title_safe, ln=True, align="C")
        pdf.ln(8)

        # --- Optional: date line ---
        pdf.set_font("Helvetica", size=9)
        pdf.set_text_color(100, 100, 100)
        pdf.cell(0, 5, datetime.now().strftime("Generated on %B %d, %Y"), ln=True, align="C")
        pdf.set_text_color(0, 0, 0)
        pdf.ln(10)

        pdf.set_font("Helvetica", size=11)

        # Detect search-result style: "1. Title\n   body\n   url" blocks
        blocks = [b.strip() for b in content.replace("\r", "").split("\n\n") if b.strip()]
        is_search_format = (
            len(blocks) >= 1
            and re.match(r"^\d+\.\s+.+", blocks[0].split("\n")[0].strip())
        )

        if is_search_format:
            for block in blocks[:50]:
                lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
                if not lines:
                    continue
                first = lines[0]
                m = re.match(r"^\d+\.\s+(.+)", first)
                if m:
                    section_title = _pdf_safe_text(m.group(1).strip())
                    pdf.set_font("Helvetica", "B", size=12)
                    pdf.multi_cell(w, 7, section_title[:120], ln=True)
                    pdf.set_font("Helvetica", size=11)
                    pdf.ln(1)
                    for line in lines[1:]:
                        line = _pdf_safe_text(line)
                        if line.startswith("http"):
                            pdf.set_font("Helvetica", size=9)
                            pdf.set_text_color(0, 0, 128)
                            for chunk in _pdf_wrap(line, width=85):
                                if chunk:
                                    pdf.multi_cell(w, 5, chunk, ln=True)
                            pdf.set_text_color(0, 0, 0)
                            pdf.set_font("Helvetica", size=11)
                        else:
                            _pdf_write_paragraph(pdf, w, line, font_size=11, spacing=1.15)
                    pdf.ln(4)
        else:
            # Plain content: paragraphs with spacing
            for para in blocks[:500]:
                para = _pdf_safe_text(para)
                if not para:
                    continue
                _pdf_write_paragraph(pdf, w, para, font_size=11, spacing=1.2)
                pdf.ln(3)

        pdf.output(str(path))
        return str(path)
    except Exception as e:
        return f"Failed to generate PDF: {e}"


def generate_ppt(topic: str, content: str) -> str:
    """Generates a PowerPoint from a topic and content. Returns the full path to the saved .pptx file (use with upload_slack_file_to_user to send on Slack)."""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = topic[:100]
    slide.placeholders[1].text = content[:8000]
    safe = re.sub(r"[^\w\s-]", "", topic)[:50].strip() or "slides"
    filename = Path.cwd() / f"{safe.replace(' ', '_')}.pptx"
    prs.save(str(filename))
    return str(filename.resolve())


def _channel_id(channel: str) -> str:
    """Normalize channel to #name or ID."""
    ch = channel.strip()
    if ch.startswith("#") or ch.startswith("C"):
        return ch
    return f"#{ch.lstrip('#')}"


def _resolve_channel_id(client, channel: str) -> str:
    """Return channel ID (C...) for APIs that require it. If already C..., return as is; else look up by name."""
    ch = _channel_id(channel)
    if ch.startswith("C") and len(ch) >= 9:
        return ch
    try:
        cursor = None
        while True:
            resp = client.conversations_list(
                types="public_channel,private_channel",
                limit=200,
                exclude_archived=True,
                cursor=cursor,
            )
            if not resp.get("ok"):
                return ch
            for c in resp.get("channels") or []:
                if c.get("name") == ch.lstrip("#"):
                    return c.get("id", ch)
            cursor = resp.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break
    except Exception:
        pass
    return ch


def send_slack_message(channel: str, message: str) -> str:
    """Sends a message to a specific Slack channel. Use channel name with # (e.g. #general) or channel ID."""
    client = _slack_client()
    webhook_url = os.environ.get("SLACK_WEBHOOK_URL")

    if client:
        try:
            ch = _channel_id(channel)
            resp = client.chat_postMessage(channel=ch, text=message)
            if not resp.get("ok"):
                return f"Slack error: {resp.get('error', 'unknown')}"
            return f"Sent to Slack {ch}: {message[:80]}{'…' if len(message) > 80 else ''}"
        except Exception as e:
            return f"Slack (Bot) failed: {e}"

    if webhook_url:
        try:
            from slack_sdk.webhook import WebhookClient
            client = WebhookClient(webhook_url)
            resp = client.send(text=message)
            if resp.status_code != 200:
                return f"Slack webhook error: {resp.status_code}"
            return f"Sent to Slack (webhook): {message[:80]}{'…' if len(message) > 80 else ''}"
        except Exception as e:
            return f"Slack (webhook) failed: {e}"

    return (
        "Slack not configured. Set one of: SLACK_BOT_TOKEN (post to any channel) or "
        "SLACK_WEBHOOK_URL (post to webhook’s channel). See README or .env.example."
    )


def list_slack_channels() -> str:
    """Lists Slack channels the bot can see (public and private). Use list_slack_users to see who to invite."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        resp = client.conversations_list(
            types="public_channel,private_channel",
            limit=100,
            exclude_archived=True,
        )
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        channels = resp.get("channels") or []
        if not channels:
            return "No channels found. Invite the bot to channels with /invite @YourBot in Slack."
        return "Slack channels:\n" + "\n".join(f"#{c['name']} (id: {c['id']})" for c in channels)
    except Exception as e:
        return f"Failed to list Slack channels: {e}"


def list_slack_users() -> str:
    """Lists Slack workspace members (id and real_name). Use user id when inviting to channels."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        resp = client.users_list(limit=100)
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        members = [u for u in (resp.get("members") or []) if not u.get("is_bot") and not u.get("deleted")]
        if not members:
            return "No users found."
        lines = [f"{u.get('real_name', u.get('name', '?'))} (id: {u['id']})" for u in members[:50]]
        return "Slack users:\n" + "\n".join(lines) + ("\n..." if len(members) > 50 else "")
    except Exception as e:
        return f"Failed to list Slack users: {e}"


def get_slack_channel_history(channel: str, limit: int = 20) -> str:
    """Returns recent messages in a Slack channel. channel: #name or channel ID. limit: max messages (default 20)."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        ch = _resolve_channel_id(client, channel)
        resp = client.conversations_history(channel=ch, limit=min(limit, 100))
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        messages = resp.get("messages") or []
        if not messages:
            return f"No recent messages in {ch}."
        out = [f"[{m.get('user', m.get('bot_id', '?'))}] {m.get('text', '')[:200]}" for m in messages]
        return "Recent messages:\n" + "\n".join(out)
    except Exception as e:
        return f"Failed to get channel history: {e}"


def get_recent_slack_messages(max_per_channel: int = 10, filter_from_user: Optional[str] = None) -> str:
    """Fetch recent messages from Slack. filter_from_user: if set (e.g. 'Nirav'), only return the DM with that person. Otherwise return all DMs and channels. Use when the user says 'check messages', 'check Slack', or 'list [Name] messages'."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        users_list = _slack_users_by_name(client)
        users_by_id = {u["id"]: u.get("real_name") or u.get("name") or u["id"] for u in users_list}
        resp = client.conversations_list(types="public_channel,private_channel,im", limit=80, exclude_archived=True)
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        convos = resp.get("channels") or []
        limit = max(1, min(20, int(max_per_channel)))
        if filter_from_user and filter_from_user.strip():
            needle = filter_from_user.strip().lower()
            match_uid = None
            for u in users_list:
                rn = (u.get("real_name") or "").lower()
                un = (u.get("name") or "").lower()
                if needle in rn or needle in un or rn == needle or un == needle:
                    match_uid = u.get("id")
                    break
            if not match_uid:
                return f"No Slack user found matching '{filter_from_user}'. Use list_slack_users to see names."
            convos = [c for c in convos if c.get("is_im") and c.get("user") == match_uid]
            if not convos:
                return f"No DM with {filter_from_user} found (or bot has no DM open with them)."
        parts = []
        for ch in convos:
            ch_id = ch.get("id")
            is_im = ch.get("is_im")
            if is_im:
                other_uid = ch.get("user")
                label = f"DM with {users_by_id.get(other_uid, other_uid or ch_id)}"
            else:
                label = "#" + (ch.get("name") or ch_id)
            try:
                hist = client.conversations_history(channel=ch_id, limit=limit)
                if not hist.get("ok"):
                    continue
                messages = hist.get("messages") or []
                if not messages:
                    continue
                lines = [f"  [{users_by_id.get(m.get('user'), m.get('user') or '?')}]: {(m.get('text') or '')[:300]}" for m in messages]
                parts.append(f"--- {label} ---\n" + "\n".join(lines))
            except Exception:
                continue
        if not parts:
            if filter_from_user:
                return f"No recent messages in DM with {filter_from_user}."
            return "No recent Slack messages in any channel or DM."
        title = f"Messages with {filter_from_user}:\n\n" if filter_from_user else "Recent Slack messages:\n\n"
        return title + "\n\n".join(parts)
    except Exception as e:
        return f"Failed to get Slack messages: {e}"


def create_slack_channel(name: str, is_private: bool = False) -> str:
    """Creates a new Slack channel. name: channel name without #. is_private: True for private channel."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        name_clean = name.strip().replace("#", "").lower().replace(" ", "-")[:80]
        resp = client.conversations_create(name=name_clean, is_private=is_private)
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        ch = resp.get("channel", {})
        return f"Created channel #{ch.get('name', name_clean)} (id: {ch.get('id', '')})."
    except Exception as e:
        return f"Failed to create channel: {e}"


def invite_to_slack_channel(channel: str, user_ids: str) -> str:
    """Invites users to a Slack channel. channel: #name or id. user_ids: comma-separated user IDs (e.g. U123,U456)."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        ch = _resolve_channel_id(client, channel)
        ids = [u.strip() for u in user_ids.split(",") if u.strip()]
        if not ids:
            return "Provide at least one user ID (comma-separated). Use list_slack_users to get IDs."
        resp = client.conversations_invite(channel=ch, users=ids)
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        return f"Invited {len(ids)} user(s) to {ch}."
    except Exception as e:
        return f"Failed to invite: {e}"


def set_slack_channel_topic(channel: str, topic: str) -> str:
    """Sets the topic/description of a Slack channel."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        ch = _resolve_channel_id(client, channel)
        resp = client.conversations_setTopic(channel=ch, topic=topic.strip())
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        return f"Topic set for {ch}."
    except Exception as e:
        return f"Failed to set topic: {e}"


def upload_slack_file(channel: str, content: str, filename: str = "file.txt", title: str = "") -> str:
    """Uploads a text file or message to a Slack channel. content: file text; filename: name shown; title: optional title."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        ch = _resolve_channel_id(client, channel)
        resp = client.files_upload_v2(
            channel=ch,
            content=content,
            filename=filename,
            title=title or None,
        )
        if not resp.get("ok"):
            return f"Slack error: {resp.get('error', 'unknown')}"
        return f"Uploaded {filename} to {ch}."
    except Exception as e:
        return f"Failed to upload file: {e}"


def send_slack_message_to_all_users(message: str) -> str:
    """Sends a direct message (DM) to every user in the Slack workspace. Use for announcements like 'Good morning' or 'Hello' to all members."""
    client = _slack_client()
    if not client:
        return _slack_required()
    try:
        # Collect all non-bot, non-deleted users (with pagination)
        user_ids = []
        cursor = None
        while True:
            resp = client.users_list(limit=200, cursor=cursor)
            if not resp.get("ok"):
                return f"Slack error listing users: {resp.get('error', 'unknown')}"
            for u in resp.get("members") or []:
                if u.get("is_bot") or u.get("deleted") or u.get("is_restricted"):
                    continue
                if u.get("id"):
                    user_ids.append(u["id"])
            cursor = resp.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break
        if not user_ids:
            return "No users found to message."
        sent = 0
        failed = []
        for uid in user_ids:
            try:
                open_resp = client.conversations_open(users=[uid])
                if not open_resp.get("ok"):
                    failed.append((uid, open_resp.get("error", "unknown")))
                    continue
                ch_id = open_resp.get("channel", {}).get("id")
                if not ch_id:
                    continue
                post_resp = client.chat_postMessage(channel=ch_id, text=message)
                if post_resp.get("ok"):
                    sent += 1
                else:
                    failed.append((uid, post_resp.get("error", "unknown")))
            except Exception as e:
                failed.append((uid, str(e)))
        out = f"Sent message to {sent} user(s)."
        if failed:
            out += f" Failed for {len(failed)} user(s): " + "; ".join(f[0] for f in failed[:5])
            if len(failed) > 5:
                out += f" and {len(failed) - 5} more."
        return out
    except Exception as e:
        return f"Failed to send to all users: {e}"


def schedule_message_to_all_users(message: str, time_str: str, days_offset: int = 0, daily: bool = False) -> str:
    """Schedule sending a message to all Slack users. time_str examples: '5:05 PM', '10am', '9:30 AM'.
    If daily=True, sends every day at that time (like a repeating reminder). Otherwise one-time at that time."""
    parsed = _parse_reminder_time(time_str)
    if not parsed:
        return f"Could not parse time '{time_str}'. Use formats like '5:05 PM', '10am', or '9:30 AM'."
    hour, minute = parsed

    if daily:
        try:
            import schedule
        except ImportError:
            return "Repeating schedule requires: pip install schedule"
        def _run_daily():
            send_slack_message_to_all_users(message)
        job = schedule.every().day.at(f"{hour:02d}:{minute:02d}").do(_run_daily)
        global _scheduler_thread, _scheduler_jobs
        _scheduler_jobs.append(job)
        if _scheduler_thread is None or not _scheduler_thread.is_alive():
            _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
            _scheduler_thread.start()
        return f"Daily message scheduled: will send to all users every day at {hour % 12 or 12}:{minute:02d} {'PM' if hour >= 12 else 'AM'}. (Runs while this app is open.)"

    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if days_offset > 0:
        target += timedelta(days=days_offset)
    elif target <= now:
        target += timedelta(days=1)
    delay_seconds = (target - now).total_seconds()
    if delay_seconds <= 0:
        return "That time has already passed. Say a time later than now."
    def _run_at_time():
        send_slack_message_to_all_users(message)
    timer = threading.Timer(delay_seconds, _run_at_time)
    timer.daemon = True
    timer.start()
    return f"Scheduled: will send message to all users at {target.strftime('%I:%M %p')} ({target.strftime('%H:%M')})."


def _slack_users_by_name(client) -> list[dict]:
    """Return list of {id, real_name, name} for all non-bot, non-deleted users."""
    users = []
    cursor = None
    while True:
        resp = client.users_list(limit=200, cursor=cursor)
        if not resp.get("ok"):
            return []
        for u in resp.get("members") or []:
            if u.get("is_bot") or u.get("deleted") or u.get("is_restricted"):
                continue
            uid = u.get("id")
            if not uid:
                continue
            users.append({
                "id": uid,
                "real_name": (u.get("profile") or {}).get("real_name") or u.get("name") or "?",
                "name": u.get("name") or "?",
            })
        cursor = resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break
    return users


def send_slack_dm_to_user(user_name: str, message: str) -> str:
    """Sends a direct message to a Slack user by name. If one person matches the name, the message is sent. If multiple match, returns the list so you can specify. user_name: display name or part of it (e.g. 'Dishant' or 'John Smith')."""
    client = _slack_client()
    if not client:
        return _slack_required()
    if not (user_name or "").strip():
        return "Provide a user name (e.g. Dishant or John)."
    try:
        users = _slack_users_by_name(client)
        if not users:
            return "No users found in workspace."
        needle = user_name.strip().lower()
        matches = []
        for u in users:
            rn = (u.get("real_name") or "").lower()
            un = (u.get("name") or "").lower()
            if needle in rn or needle in un or rn == needle or un == needle:
                matches.append(u)
        if not matches:
            return f"No user found matching '{user_name}'. Use list_slack_users to see everyone."
        if len(matches) == 1:
            uid = matches[0]["id"]
            real = matches[0]["real_name"]
            open_resp = client.conversations_open(users=[uid])
            if not open_resp.get("ok"):
                return f"Slack error opening DM: {open_resp.get('error', 'unknown')}"
            ch_id = open_resp.get("channel", {}).get("id")
            if not ch_id:
                return "Could not open DM."
            post_resp = client.chat_postMessage(channel=ch_id, text=message)
            if not post_resp.get("ok"):
                return f"Slack error sending: {post_resp.get('error', 'unknown')}"
            return f"Sent to {real}: {message[:60]}{'…' if len(message) > 60 else ''}"
        # Multiple matches
        lines = [f"- {u['real_name']} (id: {u['id']})" for u in matches[:10]]
        return f"Multiple users match '{user_name}':\n" + "\n".join(lines) + "\nPlease specify full name or user ID and try again."
    except Exception as e:
        return f"Failed to send DM: {e}"


def upload_slack_file_to_user(user_name: str, file_path: str, filename: str = "", initial_comment: str = "") -> str:
    """Uploads a file (PDF, PPT, etc.) to a Slack user's DM by their name. file_path: full path to the file. filename: optional name shown in Slack (defaults to file basename). initial_comment: optional message with the file."""
    client = _slack_client()
    if not client:
        return _slack_required()
    path = Path(file_path)
    if not path.exists():
        return f"File not found: {file_path}"
    if not (user_name or "").strip():
        return "Provide a user name (e.g. Tahiti or John)."
    try:
        users = _slack_users_by_name(client)
        if not users:
            return "No users found in workspace."
        needle = user_name.strip().lower()
        matches = [u for u in users if needle in (u.get("real_name") or "").lower() or needle in (u.get("name") or "").lower()
            or (u.get("real_name") or "").lower() == needle or (u.get("name") or "").lower() == needle]
        if not matches:
            return f"No user found matching '{user_name}'. Use list_slack_users to see everyone."
        if len(matches) > 1:
            lines = [f"- {u['real_name']} (id: {u['id']})" for u in matches[:10]]
            return f"Multiple users match '{user_name}':\n" + "\n".join(lines) + "\nPlease specify full name."
        uid = matches[0]["id"]
        real = matches[0]["real_name"]
        open_resp = client.conversations_open(users=[uid])
        if not open_resp.get("ok"):
            return f"Slack error opening DM: {open_resp.get('error', 'unknown')}"
        ch_id = open_resp.get("channel", {}).get("id")
        if not ch_id:
            return "Could not open DM."
        name = filename.strip() or path.name
        resp = client.files_upload_v2(channel=ch_id, file=str(path.resolve()), filename=name, initial_comment=initial_comment or None)
        if not resp.get("ok"):
            return f"Slack error uploading: {resp.get('error', 'unknown')}"
        return f"Uploaded {name} to {real}."
    except Exception as e:
        return f"Failed to upload file to user: {e}"


# --- Heartbeat: periodic email + Slack check, notify when new messages ---


def _heartbeat_state_path() -> Path:
    return Path(__file__).resolve().parent / "heartbeat_state.json"


def _heartbeat_pending_path() -> Path:
    return Path(__file__).resolve().parent / "heartbeat_pending.json"


_heartbeat_enabled = False
_heartbeat_thread: Optional[threading.Thread] = None
_heartbeat_interval_minutes = 5


def _load_heartbeat_state() -> dict:
    path = _heartbeat_state_path()
    if not path.exists():
        return {"email_last_uid": None, "slack_last_ts": {}, "primed": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "email_last_uid": data.get("email_last_uid"),
            "slack_last_ts": data.get("slack_last_ts") or {},
            "primed": data.get("primed", False),
        }
    except (json.JSONDecodeError, OSError):
        return {"email_last_uid": None, "slack_last_ts": {}, "primed": False}


def _save_heartbeat_state(state: dict) -> None:
    try:
        _heartbeat_state_path().write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass


def _append_pending(lines: list) -> None:
    path = _heartbeat_pending_path()
    existing = []
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            existing = data.get("messages") or []
        except (json.JSONDecodeError, OSError):
            pass
    existing.extend(lines)
    try:
        path.write_text(json.dumps({"messages": existing}, indent=2), encoding="utf-8")
    except OSError:
        pass


def _do_heartbeat_check() -> None:
    """Check email and Slack for new messages; append to pending notifications and update state."""
    state = _load_heartbeat_state()
    pending = []

    # --- Email (IMAP) ---
    host = os.environ.get("IMAP_HOST", "").strip()
    user = os.environ.get("IMAP_USER", os.environ.get("SMTP_USER", "")).strip()
    raw_pass = (os.environ.get("IMAP_PASSWORD", os.environ.get("SMTP_PASSWORD", "")) or "").strip()
    password = raw_pass.strip('"\'').replace(" ", "")
    if host and user and password:
        try:
            import imaplib
            import email as email_module
            from email.header import decode_header
            mail = imaplib.IMAP4_SSL(host, timeout=15)
            mail.login(user, password)
            mail.select("INBOX")
            _, data = mail.search(None, "ALL")
            raw_ids = data[0].split() if data and data[0] else []
            ids = []
            for x in raw_ids:
                try:
                    ids.append(int(x.decode("ascii") if isinstance(x, bytes) else x))
                except (ValueError, AttributeError):
                    pass
            mail.logout()
            if ids:
                max_uid = max(ids)
                last_uid = state.get("email_last_uid")
                if last_uid is not None and last_uid < max_uid:
                    mail = imaplib.IMAP4_SSL(host, timeout=15)
                    mail.login(user, password)
                    mail.select("INBOX")
                    for eid in ids:
                        if int(eid) <= last_uid:
                            continue
                        try:
                            _, msg_data = mail.fetch(str(eid), "(RFC822)")
                            for part in msg_data:
                                if isinstance(part, tuple):
                                    msg = email_module.message_from_bytes(part[1])
                                    subj = msg.get("Subject", "")
                                    if subj:
                                        dec = decode_header(subj)[0]
                                        subj = dec[0].decode(dec[1] or "utf-8", errors="replace") if isinstance(dec[0], bytes) else dec[0]
                                    from_ = (msg.get("From") or "")[:60]
                                    pending.append(f"Email: From {from_}, Subject: {subj}")
                        except Exception:
                            pass
                    mail.logout()
                state["email_last_uid"] = max_uid
            elif ids:
                state["email_last_uid"] = max(ids)
            state["primed"] = True
        except Exception:
            pass

    # --- Slack ---
    client = _slack_client()
    channels_with_new: set[str] = set()
    if client:
        try:
            resp = client.conversations_list(types="public_channel,private_channel,im", limit=100, exclude_archived=True)
            if not resp.get("ok"):
                raise ValueError(resp.get("error", "unknown"))
            convos = resp.get("channels") or []
            slack_ts = state.get("slack_last_ts") or {}
            for ch in convos:
                ch_id = ch.get("id")
                ch_name = ch.get("name") or ch_id
                is_im = ch.get("is_im")
                if is_im:
                    ch_name = "DM"
                else:
                    ch_name = "#" + ch_name
                last_ts = slack_ts.get(ch_id)
                try:
                    kwargs = {"channel": ch_id, "limit": 20}
                    if last_ts:
                        kwargs["oldest"] = str(float(last_ts) + 0.000001)
                    hist = client.conversations_history(**kwargs)
                    if not hist.get("ok"):
                        continue
                    messages = hist.get("messages") or []
                    # Slack returns newest first; store the NEWEST ts so next run only fetches newer messages
                    # Only report to user when we had last_ts (i.e. only NEW messages since last check), never the first batch
                    report_new_only = state.get("primed") and last_ts is not None
                    for m in messages:
                        if m.get("subtype") == "bot_message" and m.get("bot_id"):
                            continue
                        text = (m.get("text") or "")[:150]
                        user_id = m.get("user") or m.get("bot_id") or "?"
                        if report_new_only:
                            pending.append(f"Slack {ch_name}: {user_id}: {text}")
                            channels_with_new.add(ch_id)
                    if messages:
                        slack_ts[ch_id] = messages[0]["ts"]  # newest in response (Slack order is newest first)
                    elif last_ts:
                        slack_ts[ch_id] = last_ts
                except Exception:
                    continue
            state["slack_last_ts"] = slack_ts
            state["primed"] = True
            # Auto-reply: post configured message to each channel that had new messages (once per channel)
            auto_reply_enabled, auto_reply_message = _get_auto_reply_config()
            if auto_reply_enabled and auto_reply_message and channels_with_new:
                for cid in channels_with_new:
                    try:
                        client.chat_postMessage(channel=cid, text=auto_reply_message)
                    except Exception:
                        pass
        except Exception:
            pass

    _save_heartbeat_state(state)
    if pending:
        _append_pending(pending)


def _heartbeat_loop() -> None:
    global _heartbeat_enabled
    import time
    while _heartbeat_enabled:
        _do_heartbeat_check()
        for _ in range(max(1, _heartbeat_interval_minutes) * 60):
            if not _heartbeat_enabled:
                break
            time.sleep(1)


def enable_heartbeat(interval_minutes: int = 5) -> str:
    """Start periodic checks of email and Slack. When there are new messages, you will be notified on your next message. Say 'notify me when I get new email or Slack' to enable. interval_minutes: how often to check (default 5)."""
    global _heartbeat_enabled, _heartbeat_thread, _heartbeat_interval_minutes
    interval_minutes = max(1, min(60, int(interval_minutes)))
    _heartbeat_interval_minutes = interval_minutes
    if _heartbeat_enabled:
        return f"Heartbeat already on (every {interval_minutes} min). Use disable_heartbeat() to stop."
    _heartbeat_enabled = True
    # Prime state now so the first background run only reports truly new messages
    _do_heartbeat_check()
    _heartbeat_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    _heartbeat_thread.start()
    return f"Heartbeat on: checking email and Slack every {interval_minutes} minute(s). When you have new messages, I'll show them when you send your next message here."


def disable_heartbeat() -> str:
    """Stop the periodic email/Slack check. Say 'stop notifying me' or 'disable heartbeat' to stop."""
    global _heartbeat_enabled
    _heartbeat_enabled = False
    return "Heartbeat off. I won't check email or Slack in the background anymore."


def run_heartbeat_check_once() -> None:
    """Run one email/Slack check now (if heartbeat is enabled). Call this when the user sends a message so they see the latest activity."""
    if _heartbeat_enabled:
        _do_heartbeat_check()


def get_pending_heartbeat_notifications() -> str:
    """Returns any pending new-message notifications from the heartbeat (email + Slack). Call this at the start of a turn to show the user; notifications are cleared after returning."""
    path = _heartbeat_pending_path()
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        messages = data.get("messages") or []
        path.write_text(json.dumps({"messages": []}), encoding="utf-8")
        if not messages:
            return ""
        return "New activity:\n" + "\n".join(f"- {m}" for m in messages[:30])
    except (json.JSONDecodeError, OSError):
        return ""