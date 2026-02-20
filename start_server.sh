#!/bin/bash
# Start the Agent API Server (Client-Server architecture)
# Run from parent of my_agent so ADK finds the agent

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT_DIR="$(dirname "$SCRIPT_DIR")"

echo "Starting Agent API Server..."
echo "Working directory: $PARENT_DIR"
echo "Server will run at: http://localhost:8000"
echo "API docs: http://localhost:8000/docs"
echo ""
echo "To connect from client:"
echo "  cd $SCRIPT_DIR && python client.py"
echo ""

cd "$PARENT_DIR"
exec adk api_server
