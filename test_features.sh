#!/bin/bash
# Comprehensive Feature Test Script
# Tests all agent features with natural language variations

echo "🧪 Agent Feature Test Suite"
echo "================================"
echo ""
echo "This script will guide you through testing all features."
echo "You'll need to run the agent and type the test commands."
echo ""
echo "Prerequisites:"
echo "  1. Server running: ./start_server.sh"
echo "  2. Client ready: python client.py --new-session"
echo ""

# Color codes
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

test_num=1

print_test() {
    echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${GREEN}Test $test_num: $1${NC}"
    echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    ((test_num++))
}

print_command() {
    echo -e "${YELLOW}[You]${NC} $1"
}

print_expected() {
    echo -e "Expected: $1"
}

echo ""
echo "Press Enter to start..."
read

# Test 1: Identity
print_test "Identity & Greeting"
echo "First, delete agent_state.json to test first-time greeting:"
echo "  rm ~/Documents/my_agent/agent_state.json"
echo ""
print_command "Hello"
print_expected "Should ask for your name and what to call the agent"
echo ""
print_command "I'm Nirav, call you Jarvis"
print_expected "Should save identity and greet you"
echo ""
echo "Press Enter to continue..."
read

# Test 2: Reminders
print_test "One-time Reminders (Natural Variations)"
echo ""
print_command "Remind me at 2:30 PM for meeting"
print_expected "Reminder set for 14:30..."
echo ""
print_command "remind at 12:08 pm for lunch"
print_expected "Reminder set for 12:08..."
echo ""
print_command "reminder 10am tea time"
print_expected "Reminder set for 10:00..."
echo ""
print_command "set reminder 3:15 for call John"
print_expected "Reminder set for 15:15..."
echo ""
echo "Press Enter to continue..."
read

# Test 3: Repeating Reminders
print_test "Repeating Reminders"
echo ""
print_command "Remind me every Monday at 9am for standup"
print_expected "Repeating reminder set: every monday at 09:00 AM..."
echo ""
print_command "remind me every day at 8am for exercise"
print_expected "Repeating reminder set: every day at 08:00 AM..."
echo ""
echo "Press Enter to continue..."
read

# Test 4: Slack DM
print_test "Send Slack DM (Natural Variations)"
echo ""
print_command "Send Hello to Nirav"
print_expected "Sent to Nirav: Hello"
echo ""
print_command "send good morning to Tahiti on slack"
print_expected "Sent to Tahiti: good morning"
echo ""
print_command "dm Shivani with meeting at 3pm"
print_expected "Sent to Shivani: meeting at 3pm"
echo ""
echo "Press Enter to continue..."
read

# Test 5: Check Messages
print_test "Check Messages"
echo ""
print_command "Check messages"
print_expected "Shows recent Slack DMs and channels + email"
echo ""
print_command "check my messages"
print_expected "Same as above"
echo ""
print_command "what messages do I have"
print_expected "Same as above"
echo ""
echo "Press Enter to continue..."
read

# Test 6: List Specific User Messages
print_test "List Specific Person's Messages"
echo ""
print_command "List Nirav messages"
print_expected "Shows only DM with Nirav"
echo ""
print_command "list John's messages"
print_expected "Shows only DM with John"
echo ""
print_command "show messages from Tahiti"
print_expected "Shows only DM with Tahiti"
echo ""
echo "Press Enter to continue..."
read

# Test 7: Email
print_test "Email Operations"
echo ""
print_command "Check my email"
print_expected "Shows recent emails (From, Subject, Date)"
echo ""
print_command "check inbox"
print_expected "Same as above"
echo ""
print_command "Test email config"
print_expected "✅ Email configured correctly! or error with fix steps"
echo ""
echo "Press Enter to continue..."
read

# Test 8: Web Search
print_test "Web Search & Research"
echo ""
print_command "Search latest AI news"
print_expected "Shows search results with links"
echo ""
print_command "search for quantum computing"
print_expected "Shows search results"
echo ""
print_command "find information about robotics"
print_expected "Shows search results"
echo ""
echo "Press Enter to continue..."
read

# Test 9: Weather
print_test "Weather (Natural Variations)"
echo ""
print_command "What's the weather in Mumbai?"
print_expected "Mumbai: Partly cloudy, 28°C..."
echo ""
print_command "weather in London"
print_expected "London: ...°C ..."
echo ""
print_command "how's the weather in New York"
print_expected "New York: ...°C ..."
echo ""
echo "Press Enter to continue..."
read

# Test 10: Model Queries
print_test "Model Information"
echo ""
print_command "What model are you using?"
print_expected "I'm currently using llama4 (or current model)"
echo ""
print_command "which model"
print_expected "Same as above"
echo ""
print_command "what model you using"
print_expected "Same as above"
echo ""
print_command "List available models"
print_expected "Shows all 8 models with descriptions"
echo ""
echo "Press Enter to continue..."
read

# Test 11: Model Switching
print_test "Model Switching"
echo ""
print_command "Switch to llama3.2-3b"
print_expected "Model set to llama3.2-3b. Restart the agent..."
echo ""
echo "Now restart server and client, then:"
print_command "What model are you using?"
print_expected "I'm currently using llama3.2-3b"
echo ""
echo "Press Enter to continue..."
read

# Test 12: Memory & Preferences
print_test "Memory & Preferences"
echo ""
print_command "Remember my timezone is America/New_York"
print_expected "Set timezone = America/New_York"
echo ""
print_command "What's my timezone?"
print_expected "America/New_York"
echo ""
print_command "Remember that we prefer Python 3.11"
print_expected "Memory saved..."
echo ""
print_command "What do we remember about Python?"
print_expected "Shows the memory about Python 3.11"
echo ""
echo "Press Enter to continue..."
read

# Test 13: Daily Log
print_test "Daily Log"
echo ""
print_command "Log: Completed project milestone"
print_expected "Logged entry for [date]"
echo ""
print_command "journal: had a great meeting today"
print_expected "Logged entry for [date]"
echo ""
print_command "What did I log today?"
print_expected "Shows today's log entries"
echo ""
echo "Press Enter to continue..."
read

# Test 14: PDF Generation
print_test "PDF Generation from Conversation"
echo ""
echo "First, have a conversation:"
print_command "Tell me about quantum computing"
print_expected "Agent explains quantum computing"
echo ""
echo "Then:"
print_command "Make PDF and send to Tahiti on Slack"
print_expected "PDF sent to Tahiti on Slack. (PDF should have quantum computing content, not outline)"
echo ""
echo "Press Enter to continue..."
read

# Test 15: Research + PDF
print_test "Research + PDF"
echo ""
print_command "Research humanoid robots and make PDF send to Tahiti"
print_expected "Searches web, creates PDF with actual content, sends to Tahiti"
echo ""
echo "Press Enter to continue..."
read

# Test 16: Heartbeat
print_test "Heartbeat Notifications"
echo ""
print_command "Notify me when I get new email or Slack"
print_expected "Heartbeat on: checking email and Slack every 5 minute(s)..."
echo ""
echo "Wait a few minutes, send yourself a Slack message, then:"
print_command "Hello"
print_expected "Should show new message notification"
echo ""
print_command "Stop notifying me"
print_expected "Heartbeat off..."
echo ""
echo "Press Enter to continue..."
read

# Test 17: Auto-reply
print_test "Auto-reply"
echo ""
print_command "Enable auto reply"
print_expected "Auto-reply on. I'll reply to new Slack messages with: ..."
echo ""
echo "Send yourself a Slack message and verify auto-reply is sent."
echo ""
print_command "Disable auto reply"
print_expected "Auto-reply off..."
echo ""
echo "Press Enter to continue..."
read

# Test 18: Conversational (No Tools)
print_test "Natural Conversation (Should NOT call tools)"
echo ""
print_command "Hello"
print_expected "Hey Nirav! What can I do for you? (NO code examples)"
echo ""
print_command "Who are you?"
print_expected "Brief intro about being AI assistant (NO code examples)"
echo ""
print_command "How are you?"
print_expected "Natural response (NO code examples)"
echo ""
echo "Press Enter to continue..."
read

# Test 19: Full Workflow
print_test "Complete Workflow Test"
echo ""
echo "Run this sequence to test everything together:"
echo ""
print_command "Search latest robotics news"
print_expected "Shows search results"
echo ""
print_command "Make PDF of this and send to Tahiti on Slack"
print_expected "PDF sent to Tahiti (with actual search results)"
echo ""
print_command "Also email it to user@example.com"
print_expected "Email sent with PDF attachment"
echo ""
print_command "Remind me tomorrow at 10am to follow up"
print_expected "Reminder set..."
echo ""
print_command "Log: Sent robotics research to team"
print_expected "Logged entry..."
echo ""
echo "Press Enter to finish..."
read

echo ""
echo "================================"
echo "✅ Test Suite Complete!"
echo "================================"
echo ""
echo "Review Results:"
echo "  - Did reminders actually set?"
echo "  - Did Slack messages actually send?"
echo "  - Did PDFs contain real content (not outlines)?"
echo "  - Did model queries show actual model name?"
echo "  - Did 'Hello' get a simple greeting (no code)?"
echo ""
echo "If any failed, check:"
echo "  1. Server terminal for errors"
echo "  2. .env configuration (Slack token, email, API keys)"
echo "  3. FEATURES.md for example commands"
echo ""
