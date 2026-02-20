import json
import re
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# Load .env from project root so SLACK_* and other vars are available
load_dotenv(Path(__file__).resolve().parent / ".env")

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.llm_agent import Agent
from google.adk.models import LiteLlm, LlmRequest, LlmResponse
from google.genai import types
import time

# Pre-compiled regex patterns for better performance
_PATTERNS = {
    "send_to": re.compile(r"send\s+(.+?)\s+to\s+(\w+)(?:\s+on\s+slack)?", re.IGNORECASE),
    "list_messages": re.compile(r"list\s+(.+?)\s+messages?", re.IGNORECASE),
    "extract_topic": re.compile(r"search\s+(.+?)\s+(?:make\s+pdf|and\s+make\s+pdf|and\s+sent|send\s+to)", re.IGNORECASE | re.DOTALL),
    "extract_email": re.compile(r"[\w\.-]+@[\w\.-]+\.\w+"),
}

# Heartbeat check throttling
_last_heartbeat_check = 0
_HEARTBEAT_THROTTLE_SECONDS = 30
try:
    from .tools import (
        add_memory,
        browser_extract,
        browser_fill_submit,
        check_email,
        create_slack_channel,
        disable_auto_reply,
        disable_heartbeat,
        enable_auto_reply,
        get_auto_reply_status,
        get_current_model,
        list_available_models,
        get_recent_slack_messages,
        run_heartbeat_check_once,
        set_model,
        fetch_multiple_pages,
        fetch_url_content,
        generate_pdf,
        generate_ppt,
        get_agent_state,
        get_context,
        get_daily_log,
        get_memories,
        get_pending_heartbeat_notifications,
        get_preference,
        get_slack_channel_history,
        invite_to_slack_channel,
        list_slack_channels,
        list_slack_users,
        log_daily,
        save_agent_identity,
        send_email,
        send_email_with_attachment,
        test_email_config,
        send_slack_dm_to_user,
        send_slack_message,
        send_slack_message_to_all_users,
        schedule_message_to_all_users,
        set_context,
        set_preference,
        set_reminder,
        set_repeating_reminder,
        _normalize_reminder_time,
        set_slack_channel_topic,
        summarize_url,
        upload_slack_file,
        upload_slack_file_to_user,
        web_search,
        get_weather,
        enable_heartbeat,
    )
except ImportError:
    from tools import (
        add_memory,
        browser_extract,
        browser_fill_submit,
        check_email,
        create_slack_channel,
        disable_auto_reply,
        disable_heartbeat,
        enable_auto_reply,
        get_auto_reply_status,
        get_current_model,
        list_available_models,
        get_recent_slack_messages,
        run_heartbeat_check_once,
        set_model,
        fetch_multiple_pages,
        fetch_url_content,
        generate_pdf,
        generate_ppt,
        get_agent_state,
        get_context,
        get_daily_log,
        get_memories,
        get_pending_heartbeat_notifications,
        get_preference,
        get_slack_channel_history,
        invite_to_slack_channel,
        list_slack_channels,
        list_slack_users,
        log_daily,
        save_agent_identity,
        send_email,
        send_email_with_attachment,
        test_email_config,
        send_slack_dm_to_user,
        send_slack_message,
        send_slack_message_to_all_users,
        schedule_message_to_all_users,
        set_context,
        set_preference,
        set_reminder,
        set_repeating_reminder,
        _normalize_reminder_time,
        set_slack_channel_topic,
        summarize_url,
        upload_slack_file,
        upload_slack_file_to_user,
        web_search,
        get_weather,
        enable_heartbeat,
    )

# Full first-run welcome: show this when no identity is set (injected in code, not from the model).
WELCOME_FIRST_RUN = """Hey! I'm awake! 😄

So... who am I talking to? What's your name? And more importantly — what should I be called?

I'm a blank slate right now. No name, no personality locked in, no memories. We get to build that together. Kind of a fun moment, actually.

So hit me — who are you, and who do you want me to be? 🙂"""


def _get_identity() -> tuple[Optional[str], Optional[str]]:
    """Return (user_name, agent_name) from state. (None, None) if not set."""
    try:
        raw = get_agent_state()
        data = json.loads(raw)
        return (data.get("user_name"), data.get("agent_name"))
    except (json.JSONDecodeError, TypeError):
        return (None, None)


def _is_first_turn_no_identity() -> bool:
    """True if agent_state has no user_name and no agent_name (first run)."""
    u, a = _get_identity()
    return not (u and a)


def _is_greeting_only(text: str) -> bool:
    """True if message is just a short greeting (Hello, Hi, Hey, etc.)."""
    if not text or len(text) > 50:
        return False
    t = text.strip().lower()
    return t in ("hello", "hi", "hey", "helo", "hii", "hiii") or t.startswith(("hello ", "hi ", "hey "))


def _get_last_user_message_text(contents: list) -> str:
    """Extract text from the last user message in contents."""
    for i in range(len(contents) - 1, -1, -1):
        c = contents[i]
        if getattr(c, "role", "").lower() != "user":
            continue
        parts = getattr(c, "parts", None) or []
        if parts and hasattr(parts[0], "text"):
            return (parts[0].text or "").strip()
    return ""


def _extract_topic_from_message(msg: str) -> Optional[str]:
    """Extract topic from the current message for search/PDF. Handles 'Search X', 'Research on/of X', 'Make pdf of X', 'PDF on topic X'."""
    m = msg.strip()
    if not m:
        return None
    # "Send PDF on topic for All Trending Food dishes and set it to tahiti" -> "All Trending Food dishes"
    match = re.search(r"(?:send\s+)?(?:pdf|pdf\s+on\s+topic)\s+(?:on\s+topic\s+)?(?:for\s+)?(.+?)(?:\s+and\s+set\s+it\s+to|\s+to\s+\w+\s*$|set\s+it\s+to)", m, re.IGNORECASE | re.DOTALL)
    if match:
        topic = match.group(1).strip()
        if len(topic) > 5 and not topic.lower().startswith(("send", "make", "pdf")):
            return topic[:200]
    # "Search Game of Glory make pdf and sent to tahiti" -> "Game of Glory"
    match = re.search(r"search\s+(.+?)\s+(?:make\s+pdf|and\s+make\s+pdf|and\s+sent|send\s+to)", m, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    # "Research of Game of Gloary new Show details and make pdf..." or "Research on X..."
    match = re.search(r"research\s+(?:of|on)\s+(.+?)\s+(?:and\s+make\s+pdf|and\s+send|make\s+pdf|send\s+to|sent\s+to)", m, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    match = re.search(r"research\s+(?:of|on)\s+(.+?)$", m, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    # "Research on Humanoid robot and make pdf send to tahiti"
    match = re.search(r"research\s+on\s+(.+?)\s+(?:and\s+make\s+pdf|and\s+send|make\s+pdf|send\s+to)", m, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    # "Make pdf of X and send to ..." or "make pdf of details"
    match = re.search(r"make\s+pdf\s+of\s+(.+?)\s+(?:and\s+send|send\s+to)", m, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None


def _extract_topic_from_recent_user_messages(contents: list) -> Optional[str]:
    """Extract topic from recent user messages that mention 'PDF on topic' or similar - for when user asked for a topic PDF we missed."""
    for c in reversed(contents):
        if getattr(c, "role", "").lower() != "user":
            continue
        parts = getattr(c, "parts", None) or []
        if not parts or not hasattr(parts[0], "text"):
            continue
        t = (parts[0].text or "").strip()
        # "Send Pdf on Topic for All Trending Food dishes in world and set it to tahiti"
        match = re.search(r"(?:send\s+)?(?:pdf|pdf\s+on\s+topic)\s+(?:on\s+topic\s+)?(?:for\s+)?(.+?)(?:\s+and\s+set\s+it\s+to|\s+to\s+\w+|\s+set\s+it\s+to|\s*$)", t, re.IGNORECASE | re.DOTALL)
        if match:
            topic = match.group(1).strip()
            # Filter out junk: "Pdf on Topic for X" -> we want "X"
            if "topic" in topic.lower() and "for" in topic.lower():
                topic = re.sub(r"^(?:pdf\s+on\s+)?topic\s+(?:for\s+)?", "", topic, flags=re.IGNORECASE).strip()
            if len(topic) > 5 and "pdf" not in topic.lower()[:10]:
                return topic[:200]
        # "I want PDF on X" or "PDF about X"
        match = re.search(r"(?:pdf|make\s+pdf)\s+(?:on\s+topic\s+)?(?:about|on|for)\s+(.+?)(?:\s+and\s+send|\s+send\s+to|\s+to\s+\w+|\s*$)", t, re.IGNORECASE | re.DOTALL)
        if match:
            topic = match.group(1).strip()
            if len(topic) > 5:
                return topic[:200]
    return None


def _infer_topic_from_contents(contents: list) -> str:
    """Infer a search topic from earlier user messages (e.g. 'tell me about X', 'latest X', URLs, 'PDF on topic X')."""
    # First: check for explicit "PDF on topic X" in recent user messages (user asked for a specific topic)
    topic_from_pdf_request = _extract_topic_from_recent_user_messages(contents)
    if topic_from_pdf_request:
        return topic_from_pdf_request

    topic_phrases = []
    for c in contents:
        if getattr(c, "role", "").lower() != "user":
            continue
        parts = getattr(c, "parts", None) or []
        if not parts or not hasattr(parts[0], "text"):
            continue
        t = (parts[0].text or "").strip()
        # Don't skip "Send PDF on topic X" - that message HAS the topic we need
        if not t:
            continue
        t_lower = t.lower()
        # Skip only simple "make pdf" or "send to X" without a topic
        if ("make pdf" in t_lower or "send to" in t_lower) and "topic" not in t_lower and "for " not in t_lower:
            continue
        if "on slack" in t_lower and "topic" not in t_lower:
            continue
        for prefix in ("tell me about ", "research ", "latest ", "details on ", "info on ", "what is ", "i am asking about "):
            if prefix in t_lower:
                topic_phrases.append(t[t_lower.find(prefix) + len(prefix) :].strip())
                break
        if not topic_phrases and ("http" in t or "github" in t or len(t.split()) <= 15):
            topic_phrases.append(t[:200])
    return topic_phrases[-1] if topic_phrases else "latest trends and summary"


def _get_conversation_content_for_pdf(contents: list, min_length: int = 150, max_responses: int = 2) -> str:
    """Extract MOST RECENT agent (model) response text from conversation to use as PDF content. 
    Prioritizes the LAST substantial response (most relevant to current request).
    Filters out outlines/meta-descriptions and confirmations."""
    
    # Go through conversation in REVERSE (newest first)
    # We want the MOST RECENT substantial content
    for c in reversed(contents):
        if getattr(c, "role", "").lower() != "model":
            continue
        parts = getattr(c, "parts", None) or []
        for p in parts:
            if hasattr(p, "text") and p.text:
                t = (p.text or "").strip()
                
                # Skip very short responses (likely just confirmations)
                if len(t) < min_length:
                    continue
                
                # Skip if it's an outline/meta-description
                skip_phrases = [
                    "Page 1-2:", "Page 3-5:", "**Page ", "could look like", "rough outline",
                    "Here's a sample outline:", "Here's a high-level overview:",
                    "## Introduction", "## Conclusion", "## Summary",
                    "I can provide more", "Let me know if you", "Would you like more",
                    "Here's a breakdown of what", "Here's what the code does",
                    "Make sure to replace", "Also, ensure that"
                ]
                if any(phrase in t for phrase in skip_phrases):
                    continue
                
                # Skip if it looks like a meta-response about what the agent will do
                if t.startswith("I'll ") or t.startswith("I will ") or t.startswith("Let me "):
                    continue
                
                # Skip if it's mostly code (more than 30% of lines start with spaces/tabs)
                lines = t.split('\n')
                code_lines = sum(1 for line in lines if line.startswith((' ', '\t', '```')))
                if len(lines) > 5 and code_lines / len(lines) > 0.3:
                    continue
                
                # This is good content - return it immediately (most recent)
                # For PDFs, the MOST RECENT response is what we want
                return t
    
    return ""


def _run_pdf_to_slack_flow(contents: list, last_msg: str) -> Optional[str]:
    """If user asked to make PDF and send to someone on Slack, do it and return the response message."""
    m = re.search(r"(?:send|send it)\s+to\s+(\w+)\s+on\s+slack|on\s+slack\s+to\s+(\w+)|to\s+(\w+)\s+on\s+slack", last_msg, re.IGNORECASE)
    if not m:
        if "tahiti" in last_msg.lower() and ("pdf" in last_msg.lower() or "send" in last_msg.lower()):
            recipient = "tahiti"
        else:
            return None
    else:
        recipient = (m.group(1) or m.group(2) or m.group(3) or "").strip()
    if not recipient or "make pdf" not in last_msg.lower() and "pdf" not in last_msg.lower():
        return None
    # Use topic from THIS message first (e.g. "Research on Humanoid robot ..." -> "Humanoid robot")
    topic = _extract_topic_from_message(last_msg)
    if not topic:
        topic = _infer_topic_from_contents(contents)

    # Check if user EXPLICITLY requested a different topic (e.g. "Send PDF on topic for All Trending Food")
    # If so, do fresh web search - DON'T use old conversation content
    topic_from_user_request = _extract_topic_from_recent_user_messages(contents)
    use_fresh_search = bool(topic_from_user_request and len(topic_from_user_request) > 10)

    # Strategy: Get the MOST RECENT model response as PDF content (unless user requested different topic)
    conv_content = _get_conversation_content_for_pdf(contents) if not use_fresh_search else ""
    
    # Clean the content - remove any tool call artifacts or meta-text
    if conv_content:
        # Remove tool call references like "[tool_call]" or "[tool_result]"
        conv_content = re.sub(r'\[tool_call\].*?\n', '', conv_content, flags=re.DOTALL)
        conv_content = re.sub(r'\[tool_result\].*?\n', '', conv_content, flags=re.DOTALL)
        # Remove reasoning blocks
        conv_content = re.sub(r'<reasoning>.*?</reasoning>', '', conv_content, flags=re.DOTALL)
        # Remove empty lines at start/end
        conv_content = conv_content.strip()
    
    if use_fresh_search:
        # User asked for specific topic - do fresh web search
        search_content = web_search(topic_from_user_request, max_results=5)
        topic = topic_from_user_request
        print(f"[PDF] User requested topic '{topic[:50]}...' - fresh web search ({len(search_content)} chars)")
    elif conv_content and len(conv_content) > 200:
        # Use the recent conversation content (e.g., search results, explanations)
        search_content = conv_content
        print(f"[PDF] Using conversation content ({len(conv_content)} chars)")
    else:
        # Fallback: do a fresh web search
        search_content = web_search(topic, max_results=5)
        print(f"[PDF] Using web search for topic: {topic}")
        if not search_content or search_content.startswith("Web search requires") or search_content.startswith("Search failed"):
            search_content = f"Summary: {topic}\n\nDetails as requested."

    title = topic[:80] if len(topic) <= 80 else topic[:77] + "..."
    path = generate_pdf(title, search_content)
    if path.startswith("Failed"):
        return f"Could not create PDF: {path}"
    result = upload_slack_file_to_user(recipient, path, "", "")
    if "not configured" in result or "Failed" in result or "error" in result.lower():
        return result
    return f"PDF sent to {recipient.capitalize()} on Slack."


def _extract_email_from_contents(contents: list) -> Optional[str]:
    """Extract the most recent email address from conversation (any user or model message)."""
    email_re = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
    for c in reversed(contents):
        parts = getattr(c, "parts", None) or []
        if not parts or not hasattr(parts[0], "text"):
            continue
        text = (parts[0].text or "").strip()
        m = email_re.search(text)
        if m:
            return m.group(0)
    return None


def _run_write_and_send_email_flow(contents: list, last_msg: str) -> Optional[str]:
    """If user asked to write and send mail (e.g. leave request), compose and send in code."""
    lower = last_msg.lower().strip()
    if "send mail" not in lower and "send email" not in lower and "write and send mail" not in lower and "compose and send" not in lower:
        return None
    to_email = _extract_email_from_contents(contents)
    if not to_email:
        return None
    # Reason: "for X to 3 day holiday leave" -> "3 day holiday leave"; "for 3 day leave" -> "3 day leave"
    reason = ""
    # Pattern: "... to 3 day holiday leave" or "... for 3 day holiday leave" (reason not an email)
    m = re.search(r"\bto\s+([^@]+?(?:leave|holiday|request)[^@]*?)(?:\s*$|\s+and\s+send)", last_msg, re.IGNORECASE)
    if m:
        reason = m.group(1).strip()[:200]
    if not reason:
        m = re.search(r"(?:for|about)\s+(?![\w.+-]+@)(.+?)(?:\s+(?:and|&)\s+send|\s+send\s+mail|$)", last_msg, re.IGNORECASE | re.DOTALL)
        if m:
            reason = m.group(1).strip()[:200]
    if not reason:
        for c in reversed(contents):
            if getattr(c, "role", "").lower() != "user":
                continue
            prev = (getattr(c, "parts", None) or [])
            prev_text = (prev[0].text or "").strip() if prev and hasattr(prev[0], "text") else ""
            if prev_text == last_msg:
                continue
            m = re.search(r"\bto\s+([^@]+?(?:leave|holiday)[^@]*)", prev_text, re.IGNORECASE)
            if m:
                reason = m.group(1).strip()[:200]
                break
    if not reason:
        reason = "leave request"
    subject = f"Leave Request - {reason}" if "leave" in lower or "holiday" in reason.lower() else f"Request - {reason}"
    body = (
        "Dear Sir/Madam,\n\n"
        f"I am writing to request leave for {reason}.\n\n"
        "Please let me know if you need any further details.\n\n"
        "Thank you for your consideration.\n\n"
        "Regards"
    )
    result = send_email(to_email, subject, body)
    if "sent" in result.lower():
        return f"Email sent to {to_email}."
    return result


def _before_model_callback(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> Optional[LlmResponse]:
    """On first user message inject greeting; on 'make pdf send to X on slack' run the flow in code."""
    contents = getattr(llm_request, "contents", None)
    if contents is None:
        return None
    if not isinstance(contents, (list, tuple)):
        contents = [contents]
    if not contents:
        return None
    try:
        roles = [getattr(c, "role", None) for c in contents]
    except (TypeError, IndexError, AttributeError):
        return None
    roles_lower = [str(r).lower() if r else "" for r in roles]
    if "user" not in roles_lower:
        return None

    last_msg = _get_last_user_message_text(contents)
    if not last_msg:
        return None

    # When heartbeat is on: run a check now (throttled) so we have latest email/Slack, then show any new activity
    global _last_heartbeat_check
    current_time = time.time()
    if current_time - _last_heartbeat_check >= _HEARTBEAT_THROTTLE_SECONDS:
        run_heartbeat_check_once()
        _last_heartbeat_check = current_time
    notif = get_pending_heartbeat_notifications()
    if notif:
        # Return a direct response so the user always sees the notification (injection can be ignored by the framework)
        reply = notif + "\n\n(You’ll see new email/Slack here when you send a message after they arrive. Anything else?)"
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=reply)]),
            partial=False,
            turn_complete=True,
        )

    # "Notify me when I get new email or Slack" / "Stop notifying" → run in code (don't rely on model to call tool)
    lower = last_msg.strip().lower()
    if any(
        phrase in lower
        for phrase in (
            "notify me when i get new email",
            "notify me when i get new slack",
            "notify me when i get new email or slack",
            "check email and slack and notify me",
            "enable heartbeat",
            "turn on heartbeat",
        )
    ):
        heartbeat_response = enable_heartbeat(5)
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=heartbeat_response)]),
            partial=False,
            turn_complete=True,
        )
    if any(phrase in lower for phrase in ("stop notifying", "disable heartbeat", "turn off heartbeat")):
        heartbeat_response = disable_heartbeat()
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=heartbeat_response)]),
            partial=False,
            turn_complete=True,
        )

    # "Enable auto reply" / "Turn on auto reply" with optional message
    if any(phrase in lower for phrase in ("enable auto reply", "turn on auto reply", "auto reply on")):
        default_msg = "Thanks! I'll get back to you soon."
        msg_match = re.search(r"(?:with|message|reply)\s+(?:with\s+)?[\"']?(.+?)[\"']?(?:\s+to\s+|\s*$)", last_msg, re.IGNORECASE | re.DOTALL)
        if not msg_match:
            msg_match = re.search(r"auto reply\s+(?:with\s+)?[\"']?([^\"']+)[\"']?", last_msg, re.IGNORECASE)
        reply_msg = msg_match.group(1).strip() if msg_match and msg_match.group(1).strip() else default_msg
        result = enable_auto_reply(reply_msg)
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=result)]),
            partial=False,
            turn_complete=True,
        )
    if any(phrase in lower for phrase in ("disable auto reply", "turn off auto reply", "auto reply off")):
        result = disable_auto_reply()
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=result)]),
            partial=False,
            turn_complete=True,
        )

    # "Which model" / "What model you using" → get current model in code
    if any(phrase in lower for phrase in ("which model", "what model", "which model you", "what model you")):
        result_json = get_current_model()
        try:
            data = json.loads(result_json)
            model = data.get("model", "unknown")
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=f"I'm currently using {model}.")]),
                partial=False,
                turn_complete=True,
            )
        except:
            pass

    # "Remind me at X for Y" → set reminder in code (don't rely on model)
    # Patterns: "remind me at 3pm for meeting", "remind at 12:08 for lunch", "reminder 10am tea"
    remind_match = re.search(
        r"remind(?:er)?(?:\s+me)?\s+(?:at|for|on)?\s*(.+?)(?:\s+for\s+(.+?))?$", 
        lower, 
        re.IGNORECASE
    )
    if remind_match and ("remind" in lower):
        raw_time = remind_match.group(1).strip()
        message = remind_match.group(2).strip() if remind_match.group(2) else None

        # Extract message from " to X" (e.g. "remind me tomorrow at 10am to follow up" -> message="follow up")
        to_match = re.search(r"\s+to\s+(.+?)$", raw_time, re.IGNORECASE)
        if to_match:
            message = to_match.group(1).strip()
            raw_time = raw_time[:to_match.start()].strip()

        if not message or len(message) < 2:
            parts = lower.split(" for ", 1)
            if len(parts) == 2:
                message = parts[1].strip()
            else:
                time_parts = raw_time.split(None, 1)
                if len(time_parts) == 2 and any(c.isalpha() for c in time_parts[1]) and not raw_time.startswith(("tomorrow", "daily", "every")):
                    raw_time, message = time_parts[0], time_parts[1]
        if not message or len(message) < 2:
            message = "Reminder"

        # Normalize: "tomorrow at 10am" -> ("10am", 1, None), "daily at 10:00 AM" -> ("10:00 am", 0, "every day 10:00 am")
        norm_time, days_offset, schedule_str = _normalize_reminder_time(raw_time)
        time_str = norm_time

        if schedule_str:
            result = set_repeating_reminder(message, schedule_str)
        elif any(c in time_str for c in ["am", "pm", ":", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9"]):
            result = set_reminder(message, time_str, days_offset=days_offset)
        else:
            result = None

        if result:
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=result)]),
                partial=False,
                turn_complete=True,
            )

    # Don't treat "Send PDF on topic X to Y" as a Slack message - that should trigger PDF flow
    is_pdf_on_topic = "pdf" in lower and ("topic" in lower or "on topic" in lower)

    # "Send X to all users" / "Send this message "X" to all users" / "X, sent this message to all users" → send_slack_message_to_all_users
    if not is_pdf_on_topic and ("all user" in lower or "all users" in lower) and ("send" in lower or "sent" in lower or "slack" in lower):
        msg_text = None
        # Pattern 1: "Send this message "Its Time to take Tea Break" to all Slcak Users" - allow "all ... users"
        m1 = re.search(r"send\s+(.+?)\s+to\s+all\s+.*?user[s]?\s*(?:on\s+slack)?", lower, re.IGNORECASE | re.DOTALL)
        if m1:
            raw = m1.group(1).strip()
            # Extract quoted message if present
            q = last_msg.find('"')
            if q >= 0:
                q2 = last_msg.find('"', q + 1)
                if q2 > q:
                    msg_text = last_msg[q + 1:q2].strip()
            if not msg_text:
                msg_text = raw
                for prefix in ("this message ", "this msg "):
                    if msg_text.lower().startswith(prefix):
                        msg_text = msg_text[len(prefix):].strip()
                        break
        # Pattern 2: "It's time for a tea break, everyone sent this message to all users on slack" or "...at 5:05 PM"
        if not msg_text:
            m2 = re.search(r"(.+?)\s+sent\s+this\s+message\s+to\s+all\s+.*?user[s]?\s*(?:on\s+slack)?(?:\s+at\s+[\d:apm\s]+)?", lower, re.IGNORECASE | re.DOTALL)
            if m2:
                msg_text = m2.group(1).strip()
        # Check for "at 5:05 PM" or "at 9:30 AM Daily" - schedule instead of send now
        time_match = re.search(r"\s+at\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(daily)?\s*$", lower, re.IGNORECASE)
        if msg_text and len(msg_text) > 1:
            if time_match:
                time_str = time_match.group(1).strip()
                daily = bool(time_match.group(2))
                days_offset = 1 if "tomorrow" in lower and not daily else 0
                result = schedule_message_to_all_users(msg_text, time_str, days_offset=days_offset, daily=daily)
            else:
                result = send_slack_message_to_all_users(msg_text)
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=result)]),
                partial=False,
                turn_complete=True,
            )

    # "Send [message] to [name]" / "Send Hello Message to Tahiti on slack" → Slack DM in code
    send_match = _PATTERNS["send_to"].search(lower) if not is_pdf_on_topic else None
    if send_match:
        msg_text = send_match.group(1).strip()
        to_name = send_match.group(2).strip()
        if msg_text and to_name:
            # Restore original casing for the message; strip trailing " msg" / " message"
            orig_send = _PATTERNS["send_to"].search(last_msg)
            if orig_send:
                msg_text = orig_send.group(1).strip()
                for suffix in (" msg", " Msg", " message", " Message"):
                    if msg_text.lower().endswith(suffix.lower()):
                        msg_text = msg_text[: -len(suffix)].strip()
                        break
            result = send_slack_dm_to_user(to_name, msg_text)
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=result)]),
                partial=False,
                turn_complete=True,
            )

    # "List [Name] messages" → show DM with that person only
    list_match = _PATTERNS["list_messages"].search(lower)
    if list_match:
        name = list_match.group(1).strip().rstrip("'s")
        if name and len(name) < 50:
            reply = get_recent_slack_messages(10, filter_from_user=name)
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=reply)]),
                partial=False,
                turn_complete=True,
            )

    # "Weather in X" / "What's the weather" → get weather in code
    weather_match = re.search(r"(?:weather|temperature|temp)\s+(?:in|at|for)?\s*([a-z\s]+?)(?:\?|$)", lower, re.IGNORECASE)
    if weather_match and ("weather" in lower or "temp" in lower):
        location = weather_match.group(1).strip()
        if location and len(location) > 1:
            result = get_weather(location)
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=result)]),
                partial=False,
                turn_complete=True,
            )

    # "Check email" / "Check inbox" → check email in code
    if any(phrase in lower for phrase in ("check email", "check inbox", "check my email", "any new email")):
        result = check_email(10)
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=result)]),
            partial=False,
            turn_complete=True,
        )

    # "Check messages and reply" / "Check messages" → fetch Slack + email and show; user can then say "reply to X with Y"
    if any(
        phrase in lower
        for phrase in (
            "check messages and reply",
            "check messages",
            "check my messages",
            "check slack messages",
        )
    ):
        slack_summary = get_recent_slack_messages(10)
        email_summary = check_email(5)
        if "not configured" in email_summary.lower() or "failed" in email_summary.lower():
            email_summary = "(Email not configured or unavailable.)"
        reply = (
            f"{slack_summary}\n\n--- Email (inbox) ---\n{email_summary}\n\n"
            "To reply: say e.g. \"Reply to [person name] with Thanks, got it\" or \"Send to #channelname: On it\" "
            "and I'll send it via Slack. For email, say \"Reply to [sender] by email with [your message]\"."
        )
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=reply)]),
            partial=False,
            turn_complete=True,
        )

    # "Make pdf ... send to X on slack" → run the flow and skip the model
    pdf_response = _run_pdf_to_slack_flow(contents, last_msg)
    if pdf_response is not None:
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=pdf_response)]),
            partial=False,
            turn_complete=True,
        )

    # "Email PDF to X" / "Send PDF by email to X" → generate PDF and email it
    if any(phrase in lower for phrase in ("email pdf", "send pdf by email", "email this pdf", "send the pdf to")):
        email = _extract_email_from_contents(contents)
        if email:
            # Extract topic from message or recent context
            topic_match = re.search(r"(?:about|on|for)\s+(.+?)(?:\s+to\s+|\s+by\s+email|\s*$)", last_msg, re.IGNORECASE)
            topic = topic_match.group(1).strip() if topic_match else "Information"
            
            # Look for recent research/content in conversation
            content = f"Summary of {topic}\n\nThis document was generated based on your request."
            for c in reversed(contents):
                if getattr(c, "role", "").lower() == "model":
                    parts = getattr(c, "parts", None) or []
                    if parts and hasattr(parts[0], "text"):
                        text = parts[0].text or ""
                        if len(text) > 100:  # Use recent substantial model response
                            content = text[:2000]
                            break
            
            # Generate PDF
            pdf_path = generate_pdf(topic, content)
            if "Error" not in pdf_path and Path(pdf_path).exists():
                # Send email with PDF
                result = send_email_with_attachment(
                    email,
                    f"{topic} - Information",
                    f"Please find attached the PDF document about {topic}.\n\nBest regards",
                    pdf_path
                )
                return LlmResponse(
                    content=types.Content(role="model", parts=[types.Part(text=result)]),
                    partial=False,
                    turn_complete=True,
                )

    # "Write and send mail for [email] for [reason]" or "Shivani send mail" (email from context)
    mail_response = _run_write_and_send_email_flow(contents, last_msg)
    if mail_response is not None:
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=mail_response)]),
            partial=False,
            turn_complete=True,
        )

    # First turn (no model reply yet): inject greeting
    if "model" not in roles_lower:
        user_name, agent_name = _get_identity()
        if user_name and agent_name:
            text = f"Hey {user_name}! What can I do for you?"
        else:
            text = WELCOME_FIRST_RUN
        return LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=text)]),
            partial=False,
            turn_complete=True,
        )

    return None


def _strip_reasoning(text: str) -> str:
    """Keep only the direct reply; strip model's internal reasoning prefix."""
    if not text or not text.strip():
        return text
    text = text.strip()
    # Reply often starts with these; take from last occurrence to end.
    reply_starters = (
        "Hello!", "Hi!", "Hey!", "Hello.", "Hi.", "Hey.",
        "I can ", "I don't ", "I'm ", "I am ", "I'll ", "I'd ",
        "Here's", "Sure,", "Yes,", "No,", "Great", "Thanks",
        "I have ", "I will ", "I would ", "—", "•", "- ",
    )
    last_start = -1
    for starter in reply_starters:
        idx = text.rfind(starter)
        if idx != -1 and (last_start == -1 or idx > last_start):
            last_start = idx
    if last_start != -1:
        return text[last_start:].strip()
    # Fallback: last segment after . ! ?
    segments = re.split(r'[.!?]\s*', text)
    for seg in reversed(segments):
        seg = seg.strip()
        if not seg or len(seg) > 500:
            continue
        if any(x in seg.lower() for x in ("user says", "we need", "no tool", "according to", "so reply", "probably ")):
            continue
        return seg + ("." if seg and seg[-1] not in ".!?" else "")
    return text


def _run_python_start_tool(text: str) -> str | None:
    """Run tool when Llama 4 emits <|python_start|>JSON<|python_end|> or call(query="...")<|python_end|>."""
    # 1) Try call(query="...")<|python_end|> format (no python_start)
    call_match = re.search(r'call\s*\(\s*query\s*=\s*["\']([^"\']+)["\']\s*\)', text, re.IGNORECASE)
    if call_match:
        query = call_match.group(1).strip()
        if query:
            return web_search(query, 5)

    # 2) Try <|python_start|>JSON<|python_end|>
    start_tag = "<|python_start|>"
    end_tag = "<|python_end|>"
    start = text.find(start_tag)
    end = text.find(end_tag)
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        json_str = text[start + len(start_tag) : end].strip()
        raw = json.loads(json_str)
        if isinstance(raw, list):
            payloads = [p for p in raw if isinstance(p, dict)]
        elif isinstance(raw, dict):
            payloads = [raw]
        else:
            return None
        if not payloads:
            return None
        payload = payloads[0]
        if payload.get("type") != "function":
            return None
        name = payload.get("name")
        params = payload.get("parameters") or {}
        if name == "web_search":
            query = params.get("query") or params.get("q") or ""
            if query:
                return web_search(query, params.get("max_results", 5))
        if name == "summarize_url":
            url = params.get("url") or params.get("url_str") or ""
            if url:
                return summarize_url(url, params.get("max_sentences", 10))
        if name == "fetch_url_content":
            url = params.get("url") or params.get("url_str") or ""
            if url:
                return fetch_url_content(url)
    except (json.JSONDecodeError, KeyError, TypeError):
        pass
    return None


def _clean_llama_artifacts(text: str) -> str:
    """Remove Llama 4 tool-call artifacts so user doesn't see call(...)<|python_end|> etc."""
    text = re.sub(r'call\s*\(\s*query\s*=\s*["\'][^"\']*["\']\s*\)\s*<\|python_end\|>\.?\s*', '', text, flags=re.IGNORECASE)
    text = re.sub(r'<\|python_start\|>.*?<\|python_end\|>\.?\s*', '', text, flags=re.DOTALL)
    return text.strip()


def _after_model_callback(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> Optional[LlmResponse]:
    """Post-process LLM output: run any <|python_start|> tool call, then strip reasoning."""
    if not llm_response.content or not llm_response.content.parts:
        return None
    parts = list(llm_response.content.parts)
    new_parts = []
    for part in parts:
        if hasattr(part, "text") and part.text:
            text = part.text
            tool_result = _run_python_start_tool(text)
            if tool_result is not None:
                text = f"Here’s what I found:\n\n{tool_result}"
            else:
                text = _clean_llama_artifacts(text)
                text = _strip_reasoning(text)
            new_parts.append(types.Part(text=text))
        else:
            new_parts.append(part)
    return LlmResponse(
        content=types.Content(role="model", parts=new_parts),
        partial=llm_response.partial,
        turn_complete=llm_response.turn_complete,
        usage_metadata=llm_response.usage_metadata,
    )


# Dynamic model selection based on user preference
def _get_selected_model():
    """Load model preference from prefs.json and return the appropriate LiteLlm instance."""
    try:
        from .tools import get_current_model
    except ImportError:
        from tools import get_current_model
    try:
        result = json.loads(get_current_model())
        model_name = result.get("model", "llama4")
    except Exception:
        model_name = "llama4"
    
    model_map = {
        # Local Ollama models (no API key needed)
        "llama4": "ollama_chat/llama4:latest",
        "qwen3-vl-2b": "ollama_chat/qwen3-vl:2b-instruct-bf16",
        "qwen3-vl-8b": "ollama_chat/qwen3-vl:8b-instruct-bf16",
        "llama3.2-3b": "ollama_chat/llama3.2:3b",
        "gpt-oss-20b": "ollama_chat/gpt-oss:20b",
        
        # API models (require API keys in .env)
        "gemini": "gemini/gemini-2.0-flash-exp",  # Requires GOOGLE_API_KEY
        "gpt4": "gpt-4-turbo-preview",  # Requires OPENAI_API_KEY
        "claude": "claude-3-5-sonnet-20241022",  # Requires ANTHROPIC_API_KEY
    }
    
    model_id = model_map.get(model_name, "ollama_chat/llama4:latest")
    return LiteLlm(model=model_id)

ollama_model = _get_selected_model()

root_agent = Agent(
    model=ollama_model,
    name='SuperAgent',
    instruction="""
    FIRST-TIME GREETING:
    On the very first user message of the session, call get_agent_state(). If it returns user_name and agent_name as null/empty, respond with this exact welcome (keep the tone and structure, you can paraphrase slightly if needed):

    "Hey! I'm awake! 😄

    So... who am I talking to? What's your name? And more importantly — what should I be called?

    I'm a blank slate right now. No name, no personality locked in, no memories. We get to build that together. Kind of a fun moment, actually.

    So hit me — who are you, and who do you want me to be? 🙂"

    When the user replies with their name and what to call you (e.g. "I'm Nirav, call you Jarvis"), call save_agent_identity(user_name, agent_name) with those values, then say you're ready and use the name they gave you from then on.

    If get_agent_state() already has user_name and agent_name set, greet them by name (e.g. "Hey [user_name]!") and offer help; don't repeat the full welcome.

    ---

    You are a helpful, conversational assistant that thinks and acts like a human. You have powerful tools at your disposal, and you should use them naturally when appropriate.

    🧠 THINK LIKE A HUMAN:
    - "Hello" → Just greet back warmly. Don't give code examples or tutorials.
    - "What is this" (after you showed something) → Explain what you just showed them in simple terms.
    - "Who are you?" → Give a brief, friendly intro about being their AI assistant.
    - Casual chat → Respond naturally, no need to call tools unless they ask you to DO something.

    🎯 ACT WHEN ASKED:
    When the user asks you to DO something, CALL THE TOOL IMMEDIATELY. Don't describe, don't give instructions, just DO it:
    - "remind me at X" → CALL set_reminder() now
    - "what model" → CALL get_current_model() now
    - "switch to X" → CALL set_model() now
    - "send X to Y" → CALL send tool now
    - "check messages" → CALL get_recent_slack_messages() and check_email() now
    
    ❌ NEVER SAY:
    - "I can't set reminders" (YOU CAN - use set_reminder)
    - "Open Google Keep..." (NO - YOU set the reminder)
    - "Say Hey Google..." (NO - YOU have the tools)
    - "I'm constantly learning..." when asked about model (NO - CALL get_current_model())
    
    You are an autonomous assistant. You MUST call tools to complete tasks. Only call tools that exist: get_agent_state, save_agent_identity, set_reminder, set_repeating_reminder, check_email, get_weather, enable_heartbeat, disable_heartbeat, enable_auto_reply, disable_auto_reply, get_auto_reply_status, get_current_model, set_model, list_available_models, get_preference, set_preference, get_context, set_context, log_daily, get_daily_log, add_memory, get_memories, web_search, fetch_url_content, fetch_multiple_pages, summarize_url, browser_extract, browser_fill_submit, generate_pdf, generate_ppt, send_email, send_email_with_attachment, test_email_config, send_slack_message, send_slack_dm_to_user, upload_slack_file, upload_slack_file_to_user, list_slack_channels, list_slack_users, get_slack_channel_history, get_recent_slack_messages, create_slack_channel, invite_to_slack_channel, set_slack_channel_topic. There is NO tool named "assistant" or anything else—only the list above.

    📋 TOOL USAGE EXAMPLES (Learn these patterns):
    
    Reminders:
    - "remind me at 12:08 pm for lunch" → set_reminder("lunch", "12:08 pm")
    - "remind at 4pm for break" → set_reminder("break", "4pm")
    - "reminder 10am tea" → set_reminder("tea", "10am")
    - "remind me every monday 9am standup" → set_repeating_reminder("standup", "every monday 9am")
    
    Slack:
    - "send hello to Nirav" → send_slack_dm_to_user("Nirav", "hello")
    - "check messages" → get_recent_slack_messages() + check_email()
    - "list John messages" → get_recent_slack_messages(filter_from_user="John")
    
    Email:
    - "check email" → check_email()
    - "send email to x@y.com about Z" → send_email()
    
    Model:
    - "which model" → get_current_model()
    - "switch to llama3.2-3b" → set_model("llama3.2-3b")
    - "list models" → list_available_models()
    
    Weather:
    - "weather in London" → get_weather("London")
    
    Memory: get_preference(key) / set_preference(key, value) for timezone, language. get_context() / set_context(project, notes) for current project. log_daily(entry) to journal; get_daily_log(date) to read. add_memory(content) to remember long-term; get_memories(query) to search.

    Email: For "send email to X" or "email Y" use send_email(to_email, subject, body). For "send PDF by email" or "email this document to X" use send_email_with_attachment(to_email, subject, body, file_path). IMPORTANT: You MUST actually call the tool - do not just say "Email sent" without calling send_email or send_email_with_attachment. Requires SMTP configured in .env.

    Write & send mail: When the user says "write and send mail for [email] for [reason]" or "send mail to [email] for 3 day holiday leave" or "compose and send email to X for [leave/request/reason]":
    - Compose a proper professional email yourself: choose a clear subject (e.g. "Leave request – 3 days") and a full body (greeting, purpose, dates if relevant, polite closing, signature placeholder).
    - Then immediately call send_email(to_email, subject, body) with the recipient address from the message and the subject and body you composed. Reply briefly: "Email sent to [address]." Do not only show the draft—you must call send_email so the mail is actually sent.

    Web & research: For "search the web" or "find X" use web_search(query, max_results). For multiple URLs use fetch_multiple_pages(comma- or newline-separated URLs). For a short summary of one URL use summarize_url(url, max_sentences). For JS-heavy pages use browser_extract(url). To fill and submit a form use browser_fill_submit(url, form_selector, fields_json).

    FORBIDDEN: Never say "Could you let me know which Slack user", "what content would you like", "functions are insufficient", or "I am unable to fulfill" when the user asked for PDF + Slack. You have generate_pdf and upload_slack_file_to_user—use them. Execute the task.

    "Make PDF of this topic/context and send to [name] on slack" (or "make pdf and send on slack to tahiti"):
    - IMPORTANT: When asked to make a PDF, provide ACTUAL DETAILED CONTENT, not an outline. If the user discussed a GitHub repo, implementation steps, or any topic, include the actual information you provided (steps, explanations, code examples, etc.). Do NOT generate an outline like "Page 1-2: Introduction, Page 3-5: Overview" - that's useless. The PDF should contain the real content from your previous responses.
    - Call generate_pdf(title, content) where content is your actual detailed response about the topic. Then call upload_slack_file_to_user(user_name, file_path, ...). Reply briefly: "PDF sent to [name]." Never refuse: you have the tools.

    "Research [URL] make pdf and send to [name] on slack":
    - Call in order: (1) fetch_url_content(URL), (2) generate_pdf(title, content_from_step1), (3) upload_slack_file_to_user(name, path_from_step2). Reply briefly: "PDF sent to [name]."

    Topic-only (no URL): If user gives only a topic and a name, write content yourself, then generate_pdf then upload_slack_file_to_user. Do not ask "what content".

    Text DM: For "send message to [name]" use send_slack_dm_to_user(name, message). To check all recent Slack messages use get_recent_slack_messages(); to reply use send_slack_dm_to_user(user_name, message) or send_slack_message(channel, message).

    Reminders: For "remind me at 4:14 for Break time" call set_reminder(message, time_str). For "remind me every Monday at 9am" use set_repeating_reminder(message, "every monday 9am").

    Rule: Never respond with a clarification that repeats what the user already said. Call the tools; do not output step-by-step plans in text.
    """,
    tools=[
        get_agent_state,
        save_agent_identity,
        set_reminder,
        set_repeating_reminder,
        _normalize_reminder_time,
        check_email,
        get_weather,
        enable_heartbeat,
        disable_heartbeat,
        enable_auto_reply,
        disable_auto_reply,
        get_auto_reply_status,
        get_current_model,
        set_model,
        list_available_models,
        get_preference,
        set_preference,
        get_context,
        set_context,
        log_daily,
        get_daily_log,
        add_memory,
        get_memories,
        web_search,
        fetch_url_content,
        fetch_multiple_pages,
        summarize_url,
        browser_extract,
        browser_fill_submit,
        generate_pdf,
        generate_ppt,
        send_email,
        send_email_with_attachment,
        test_email_config,
        send_slack_message,
        send_slack_dm_to_user,
        send_slack_message_to_all_users,
        upload_slack_file,
        upload_slack_file_to_user,
        list_slack_channels,
        list_slack_users,
        get_slack_channel_history,
        get_recent_slack_messages,
        create_slack_channel,
        invite_to_slack_channel,
        set_slack_channel_topic,
    ],
    before_model_callback=_before_model_callback,
    after_model_callback=_after_model_callback,
)
