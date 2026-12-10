#!/usr/bin/env bash
set -euo pipefail

# Free-tier Ubuntu/Debian VM setup (Oracle Cloud Always Free / GCP e2-micro)
# Installs ffmpeg, Python dependencies, Short repo, and NousResearch/hermes-agent.

sudo apt-get update
sudo apt-get install -y ffmpeg fonts-dejavu-core git python3-venv python3-pip

if [ ! -d "$HOME/Short" ]; then
  git clone https://github.com/Yash-Codez/Short.git "$HOME/Short"
fi

cd "$HOME/Short"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

# Install Hermes Agent
if [ ! -d "$HOME/hermes-agent" ]; then
  git clone https://github.com/NousResearch/hermes-agent.git "$HOME/hermes-agent"
fi
cd "$HOME/hermes-agent"
"$HOME/Short/.venv/bin/pip" install -e .

# Link the YouTube Shorts skill into Hermes skills directory
mkdir -p "$HOME/.hermes/skills"
ln -sfn "$HOME/Short/hermes" "$HOME/.hermes/skills/youtube-shorts-studio"

echo "Setup complete! Copy your .env into $HOME/Short/.env and configure Telegram + Gemini in ~/.hermes/."
