#!/usr/bin/env python3
"""
Lightweight Agent Client - Connects to remote server, sends user requests, displays responses.

Usage:
  python client.py                    # Interactive mode (default server: localhost:8000)
  python client.py "Hello"            # Single message
  python client.py --server http://192.168.1.100:8000  # Custom server
  python client.py --session my_session  # Custom session ID
"""

import argparse
import json
import sys
import uuid

try:
    import requests
except ImportError:
    print("Install requests: pip install requests")
    sys.exit(1)

DEFAULT_SERVER = "http://localhost:8000"
APP_NAME = "my_agent"
DEFAULT_USER_ID = "default_user"
DEFAULT_SESSION_ID = "default_session"


def create_session(server: str, user_id: str, session_id: str) -> bool:
    """Create a new session on the server."""
    url = f"{server}/apps/{APP_NAME}/users/{user_id}/sessions/{session_id}"
    try:
        r = requests.post(url, json={}, timeout=10)
        if r.status_code in (200, 201):
            return True
        if "already exists" in r.text.lower():
            return True
        print(f"Warning: Session create returned {r.status_code}: {r.text[:200]}")
        return False
    except requests.exceptions.RequestException as e:
        print(f"Error connecting to server: {e}")
        return False


def send_message(server: str, user_id: str, session_id: str, message: str) -> str:
    """Send user message to server, return agent response text."""
    url = f"{server}/run"
    payload = {
        "appName": APP_NAME,
        "userId": user_id,
        "sessionId": session_id,
        "newMessage": {
            "role": "user",
            "parts": [{"text": message}],
        },
    }
    try:
        r = requests.post(url, json=payload, timeout=120)
        r.raise_for_status()
        events = r.json()
    except requests.exceptions.RequestException as e:
        return f"Error: Failed to get response from server: {e}"
    except json.JSONDecodeError as e:
        return f"Error: Invalid response from server: {e}"

    # Extract final model text response from events
    texts = []
    for ev in events:
        content = ev.get("content") or {}
        parts = content.get("parts") or []
        for p in parts:
            if "text" in p:
                t = p.get("text", "").strip()
                if t:
                    texts.append(t)
    return "\n".join(texts) if texts else "(No text response)"


def main():
    parser = argparse.ArgumentParser(description="Lightweight Agent Client")
    parser.add_argument("message", nargs="*", help="Message to send (if empty, interactive mode)")
    parser.add_argument("--server", "-s", default=DEFAULT_SERVER, help=f"Server URL (default: {DEFAULT_SERVER})")
    parser.add_argument("--user", "-u", default=DEFAULT_USER_ID, help=f"User ID (default: {DEFAULT_USER_ID})")
    parser.add_argument("--session", default=DEFAULT_SESSION_ID, help="Session ID (default: default_session)")
    parser.add_argument("--new-session", action="store_true", help="Start fresh session")
    args = parser.parse_args()

    server = args.server.rstrip("/")
    user_id = args.user
    session_id = args.session
    if args.new_session:
        session_id = str(uuid.uuid4())[:8]

    # Check server is reachable
    try:
        r = requests.get(f"{server}/list-apps", timeout=5)
        apps = r.json() if r.ok else []
        if APP_NAME not in apps:
            print(f"Warning: App '{APP_NAME}' not in server apps: {apps}")
    except Exception as e:
        print(f"Error: Cannot reach server at {server}")
        print(f"  {e}")
        print("\nMake sure the server is running:")
        print("  cd ~/Documents && adk api_server")
        print("  # Or from agent folder: cd ~/Documents/my_agent && adk api_server")
        sys.exit(1)

    # Create or reuse session
    create_session(server, user_id, session_id)

    # Single message mode
    if args.message:
        msg = " ".join(args.message)
        print(f"[You] {msg}")
        response = send_message(server, user_id, session_id, msg)
        print(f"[Agent] {response}")
        return

    # Interactive mode
    print("=" * 60)
    print("Agent Client - Connected to", server)
    print("App:", APP_NAME, "| Session:", session_id)
    print("Type your message and press Enter. 'quit' or 'exit' to stop.")
    print("=" * 60)
    while True:
        try:
            msg = input("\n[You] ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break
        if not msg:
            continue
        if msg.lower() in ("quit", "exit", "q"):
            print("Bye!")
            break
        response = send_message(server, user_id, session_id, msg)
        print(f"[Agent] {response}")


if __name__ == "__main__":
    main()
