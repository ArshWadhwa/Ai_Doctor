#!/bin/bash

# ==============================================================================
# Medly / AI Health Companion - Combined Server Runner
# Runs both FastAPI Backend (port 8000) and React Frontend (port 3000) simultaneously.
# Handles graceful shutdown of both servers on Ctrl+C (SIGINT/SIGTERM).
# ==============================================================================

# Text formatting
BOLD="\033[1m"
GREEN="\033[32m"
BLUE="\033[34m"
YELLOW="\033[33m"
RED="\033[31m"
RESET="\033[0m"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"

echo -e "${BOLD}${BLUE}====================================================${RESET}"
echo -e "${BOLD}${BLUE}   Starting AI Health Companion (Full-Stack Dev)    ${RESET}"
echo -e "${BOLD}${BLUE}====================================================${RESET}"

# 1. Virtual Environment Detection
if [ -d "$ROOT_DIR/.venv" ]; then
    VENV_PATH="$ROOT_DIR/.venv"
elif [ -d "$BACKEND_DIR/.venv" ]; then
    VENV_PATH="$BACKEND_DIR/.venv"
else
    VENV_PATH=""
fi

if [ -n "$VENV_PATH" ]; then
    echo -e "${GREEN}✓ Activating Python virtual environment: ${VENV_PATH}${RESET}"
    source "$VENV_PATH/bin/activate"
else
    echo -e "${YELLOW}⚠ No virtual environment detected. Using system python3.${RESET}"
fi

# 2. Check Node dependencies
if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
    echo -e "${YELLOW}⚠ frontend/node_modules not found. Installing npm dependencies...${RESET}"
    (cd "$FRONTEND_DIR" && npm install)
fi

# 3. Clean exit handler for Ctrl+C
cleanup() {
    echo ""
    echo -e "${YELLOW}Shutting down servers...${RESET}"
    if [ -n "$BACKEND_PID" ]; then
        kill "$BACKEND_PID" 2>/dev/null
    fi
    if [ -n "$FRONTEND_PID" ]; then
        kill "$FRONTEND_PID" 2>/dev/null
    fi
    # Also terminate any child jobs on ports 8000 and 3000
    pkill -P $$ 2>/dev/null
    echo -e "${GREEN}All servers stopped cleanly. Goodbye!${RESET}"
    exit 0
}

trap cleanup SIGINT SIGTERM

# 4. Start Backend Server
# Free port 8000 if previously occupied by a stale process
if lsof -ti :8000 >/dev/null 2>&1; then
    echo -e "${YELLOW}Freeing occupied port 8000...${RESET}"
    kill -9 $(lsof -ti :8000) 2>/dev/null
    sleep 1
fi

echo -e "${GREEN}🚀 Starting FastAPI Backend on http://127.0.0.1:8000 ...${RESET}"
cd "$BACKEND_DIR"
python3 -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload --reload-dir "$BACKEND_DIR" &
BACKEND_PID=$!

# Brief pause to allow backend port binding
sleep 1.5

# 5. Start Frontend Server
if lsof -ti :3000 >/dev/null 2>&1; then
    echo -e "${GREEN}✓ React Frontend is already running on http://localhost:3000${RESET}"
    FRONTEND_PID=""
else
    echo -e "${GREEN}🚀 Starting React Frontend on http://localhost:3000 ...${RESET}"
    cd "$FRONTEND_DIR"
    npm start &
    FRONTEND_PID=$!
fi

echo -e "\n${BOLD}${GREEN}✔ Both servers are running!${RESET}"
echo -e "   • Backend API:  ${BLUE}http://127.0.0.1:8000${RESET} (Docs: ${BLUE}http://127.0.0.1:8000/docs${RESET})"
echo -e "   • Frontend Web: ${BLUE}http://localhost:3000${RESET}"
echo -e "${YELLOW}Press [Ctrl + C] anytime to stop both servers.${RESET}\n"

# Keep script running and wait for background jobs
wait
