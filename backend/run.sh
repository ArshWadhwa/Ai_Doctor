#!/bin/bash

# Navigate to backend directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Detect virtual environment
if [ -d "$SCRIPT_DIR/../.venv" ]; then
    VENV_DIR="$SCRIPT_DIR/../.venv"
elif [ -d "$SCRIPT_DIR/.venv" ]; then
    VENV_DIR="$SCRIPT_DIR/.venv"
else
    VENV_DIR=""
fi

if [ -n "$VENV_DIR" ]; then
    source "$VENV_DIR/bin/activate"
    echo "Using virtual environment at: $VENV_DIR"
fi

# Free port 8000 if previously occupied by a stale process
if lsof -ti :8000 >/dev/null 2>&1; then
    echo "Freeing occupied port 8000..."
    kill -9 $(lsof -ti :8000) 2>/dev/null
    sleep 1
fi

# Run FastAPI server with uvicorn
echo "Starting Medly FastAPI Backend on http://0.0.0.0:8000 ..."
python3 -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload --reload-dir "$SCRIPT_DIR"

