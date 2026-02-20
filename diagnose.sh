#!/bin/bash
# Quick diagnostic script to check agent configuration and status

cd ~/Documents/my_agent

echo "🔍 Agent Diagnostic Report"
echo "================================"
echo ""

# Color codes
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

check_pass() {
    echo -e "${GREEN}✅ $1${NC}"
}

check_fail() {
    echo -e "${RED}❌ $1${NC}"
}

check_warn() {
    echo -e "${YELLOW}⚠️  $1${NC}"
}

echo "=== Configuration Files ==="
if [ -f .env ]; then
    check_pass ".env exists"
else
    check_fail ".env missing - copy from .env.example"
fi

if [ -f prefs.json ]; then
    check_pass "prefs.json exists"
else
    check_warn "prefs.json missing - will be created on first run"
fi

if [ -f agent_state.json ]; then
    check_pass "agent_state.json exists"
else
    check_warn "agent_state.json missing - will be created on first run"
fi

echo ""
echo "=== Slack Configuration ==="
if [ -f .env ]; then
    token_len=$(grep SLACK_BOT_TOKEN .env | cut -d= -f2 | wc -c)
    if [ "$token_len" -gt 50 ]; then
        check_pass "SLACK_BOT_TOKEN configured (${token_len} chars)"
    else
        check_fail "SLACK_BOT_TOKEN missing or invalid"
        echo "   Get token from: https://api.slack.com/apps"
    fi
fi

echo ""
echo "=== Email Configuration ==="
if [ -f .env ]; then
    if grep -q "SMTP_HOST=" .env && grep -q "SMTP_USER=" .env; then
        smtp_host=$(grep SMTP_HOST .env | cut -d= -f2)
        smtp_user=$(grep SMTP_USER .env | cut -d= -f2)
        check_pass "SMTP configured: $smtp_user @ $smtp_host"
        
        # Check password
        pass_len=$(grep SMTP_PASSWORD .env | cut -d= -f2 | wc -c)
        if [ "$pass_len" -gt 10 ]; then
            check_pass "SMTP_PASSWORD configured"
        else
            check_warn "SMTP_PASSWORD might be missing"
        fi
    else
        check_warn "SMTP not configured - email features won't work"
    fi
    
    if grep -q "IMAP_HOST=" .env && grep -q "IMAP_USER=" .env; then
        check_pass "IMAP configured (for checking inbox)"
    else
        check_warn "IMAP not configured - can't check inbox"
    fi
fi

echo ""
echo "=== API Keys (for API models) ==="
if [ -f .env ]; then
    if grep -q "GOOGLE_API_KEY=" .env && [ "$(grep GOOGLE_API_KEY .env | cut -d= -f2 | wc -c)" -gt 10 ]; then
        check_pass "Google Gemini API key configured"
    else
        check_warn "Google Gemini API key missing (gemini model won't work)"
    fi
    
    if grep -q "OPENAI_API_KEY=" .env && [ "$(grep OPENAI_API_KEY .env | cut -d= -f2 | wc -c)" -gt 10 ]; then
        check_pass "OpenAI API key configured"
    else
        check_warn "OpenAI API key missing (gpt4 model won't work)"
    fi
    
    if grep -q "ANTHROPIC_API_KEY=" .env && [ "$(grep ANTHROPIC_API_KEY .env | cut -d= -f2 | wc -c)" -gt 10 ]; then
        check_pass "Anthropic API key configured"
    else
        check_warn "Anthropic API key missing (claude model won't work)"
    fi
fi

echo ""
echo "=== Ollama Models ==="
if command -v ollama &> /dev/null; then
    check_pass "Ollama installed"
    echo ""
    echo "Available models:"
    ollama list | grep -E "llama|qwen|gpt" | while read line; do
        echo "  • $line"
    done
    
    # Check for required models
    if ollama list | grep -q "llama4"; then
        check_pass "llama4 available (default model)"
    else
        check_fail "llama4 missing - run: ollama pull llama4"
    fi
else
    check_fail "Ollama not installed"
    echo "   Install from: https://ollama.ai"
fi

echo ""
echo "=== Current Model ==="
if [ -f prefs.json ]; then
    current_model=$(cat prefs.json | grep -o '"model"[[:space:]]*:[[:space:]]*"[^"]*"' | cut -d'"' -f4)
    if [ -n "$current_model" ]; then
        echo "Current model: $current_model"
        
        # Check if it's available
        if [[ "$current_model" == "llama4" ]] || [[ "$current_model" == "llama3.2-3b" ]] || [[ "$current_model" == "qwen3-vl-2b" ]] || [[ "$current_model" == "qwen3-vl-8b" ]] || [[ "$current_model" == "gpt-oss-20b" ]]; then
            if ollama list | grep -q "${current_model%%-*}"; then
                check_pass "Model available in Ollama"
            else
                check_fail "Model not found in Ollama - run: ollama pull $current_model"
            fi
        elif [[ "$current_model" == "gemini" ]] || [[ "$current_model" == "gpt4" ]] || [[ "$current_model" == "claude" ]]; then
            check_warn "API model - requires API key in .env"
        fi
    else
        check_warn "No model preference set - will use llama4 default"
    fi
else
    check_warn "prefs.json missing - will use llama4 default"
fi

echo ""
echo "=== Python Environment ==="
python_version=$(python --version 2>&1)
echo "Python: $python_version"

if python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"; then
    check_pass "Python version OK (3.10+)"
else
    check_fail "Python version too old (need 3.10+)"
fi

echo ""
echo "=== Dependencies ==="
deps=("slack-sdk" "schedule" "fpdf2" "duckduckgo-search" "google-adk")
for dep in "${deps[@]}"; do
    if pip show "$dep" &> /dev/null; then
        version=$(pip show "$dep" | grep Version | cut -d: -f2 | xargs)
        check_pass "$dep ($version)"
    else
        check_fail "$dep not installed"
    fi
done

echo ""
echo "=== Server Status ==="
if ps aux | grep -q "[a]dk api_server"; then
    check_pass "Server is running"
    pid=$(ps aux | grep "[a]dk api_server" | awk '{print $2}')
    echo "   PID: $pid"
else
    check_warn "Server not running - start with: ./start_server.sh"
fi

echo ""
echo "=== State Files ==="
for file in heartbeat_state.json heartbeat_pending.json agent_state.json; do
    if [ -f "$file" ]; then
        size=$(stat -f%z "$file" 2>/dev/null || stat -c%s "$file" 2>/dev/null)
        echo "  • $file ($size bytes)"
    fi
done

echo ""
echo "=== Recent Logs ==="
if [ -f daily_log.txt ]; then
    echo "Last 3 log entries:"
    tail -3 daily_log.txt | sed 's/^/  /'
else
    check_warn "No daily log yet"
fi

echo ""
echo "================================"
echo "🎯 Diagnostic Summary"
echo "================================"
echo ""

# Count issues
issues=0

if [ ! -f .env ]; then
    ((issues++))
fi

if [ -f .env ]; then
    token_len=$(grep SLACK_BOT_TOKEN .env | cut -d= -f2 | wc -c)
    if [ "$token_len" -lt 50 ]; then
        ((issues++))
    fi
fi

if ! command -v ollama &> /dev/null; then
    ((issues++))
fi

if ! ollama list | grep -q "llama4"; then
    ((issues++))
fi

if [ "$issues" -eq 0 ]; then
    echo -e "${GREEN}✅ All checks passed! Agent should work correctly.${NC}"
    echo ""
    echo "To test:"
    echo "  1. Start server: ./start_server.sh"
    echo "  2. Start client: python client.py --new-session"
    echo "  3. Run tests: ./test_features.sh"
else
    echo -e "${RED}⚠️  Found $issues issue(s). Fix them and run this again.${NC}"
    echo ""
    echo "Common fixes:"
    echo "  • Missing .env → cp .env.example .env (then fill in values)"
    echo "  • Missing Slack token → Get from https://api.slack.com/apps"
    echo "  • Missing Ollama → Install from https://ollama.ai"
    echo "  • Missing model → ollama pull llama4"
fi

echo ""
echo "For detailed troubleshooting, see:"
echo "  • SETUP.md"
echo "  • FEATURES.md"
echo ""
