#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 EC2 (t3.large/xlarge, 30GB disk).
# Security group: open 22 (your IP), 8080 (API), 3000 (Grafana).
set -euo pipefail
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git python3-pip python3-venv
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
echo "Docker installed. Log out/in (or run 'newgrp docker'), then:"
echo "  cd claimwise && cp .env.example .env && nano .env   # set LLM_API_KEY"
echo "  docker compose up --build -d"
echo "  python3 -m venv .venv && . .venv/bin/activate && pip install -r eval/requirements.txt"
