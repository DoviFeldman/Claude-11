#!/usr/bin/env bash
# One-time setup: creates the Python environment and the .env file.
set -e
cd "$(dirname "$0")"

python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt

if [ ! -f .env ]; then
    cp .env.example .env
fi

echo "Setup complete."
echo "Next: open .env and paste in your OpenAI API key, then run:  ./test_run.sh"
