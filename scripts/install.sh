#!/usr/bin/env bash
set -euo pipefail

upsert_env() {
  local key="$1"
  local value="$2"
  local file=".env"
  local escaped="${value//\"/\\\"}"
  if grep -q "^${key}=" "$file" 2>/dev/null; then
    sed -i.bak "s|^${key}=.*|${key}=\"${escaped}\"|" "$file" && rm -f "${file}.bak"
  else
    printf '%s="%s"\n' "$key" "$escaped" >> "$file"
  fi
}

echo "=== Kimiko Installer ==="

if [[ ! -f ".env" ]]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

if grep -q "replace-with-a-long-random-value" .env; then
  secret="$(openssl rand -hex 24 2>/dev/null || head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  upsert_env "KIMIKO_API_SECRET_KEY" "$secret"
  upsert_env "KIMIKO_API_KEY" "$secret"
  echo "Generated KIMIKO_API_SECRET_KEY and KIMIKO_API_KEY in .env"
fi

echo ""
echo "Select your default AI provider:"
echo "  1) Ollama (local, default)"
echo "  2) OpenRouter"
echo "  3) NVIDIA NIM"
echo "  4) OpenCode"
echo "  5) OpenAI"
echo "  6) Anthropic Claude"
echo "  7) Google Gemini"
echo "  8) Groq"
echo "  9) DeepSeek"
echo " 10) Together AI"
echo " 11) Mistral AI"
read -rp "Enter number [1]: " choice
choice="${choice:-1}"

var_name=""
case "$choice" in
  2)  var_name="OPENROUTER_API_KEY" ;;
  3)  var_name="NVIDIA_API_KEY" ;;
  4)  var_name="OPENCODE_API_KEY" ;;
  5)  var_name="OPENAI_API_KEY" ;;
  6)  var_name="ANTHROPIC_API_KEY" ;;
  7)  var_name="GEMINI_API_KEY" ;;
  8)  var_name="GROQ_API_KEY" ;;
  9)  var_name="DEEPSEEK_API_KEY" ;;
  10) var_name="TOGETHER_API_KEY" ;;
  11) var_name="MISTRAL_API_KEY" ;;
esac

if [[ -n "$var_name" ]]; then
  read -rsp "Enter $var_name: " api_key
  echo ""
  if [[ -n "$api_key" ]]; then
    upsert_env "$var_name" "$api_key"
    echo "Saved $var_name to .env"
  fi
fi

echo ""
read -rp "Start Kimiko with Docker Compose (with web UI)? [y/N]: " launch
if [[ "$launch" =~ ^[Yy]$ ]]; then
  docker compose --profile web up -d --build
  echo "Kimiko API: http://localhost:8000 | Web UI: http://localhost:3000/providers"
else
  echo "Setup complete. Local run: 'cd backend && uvicorn kimiko.main:app --reload' and 'cd frontend && npm run dev'."
fi
