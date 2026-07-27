#!/bin/zsh

set -e

APP_DIR="${0:A:h}"
cd "$APP_DIR"

if ! command -v node >/dev/null 2>&1; then
  for node_candidate in "$HOME"/.local/node-*/bin/node; do
    if [[ -x "$node_candidate" ]]; then
      export PATH="${node_candidate:h}:$PATH"
      break
    fi
  done
fi

if ! command -v node >/dev/null 2>&1; then
  osascript -e 'display dialog "未找到 Node.js，请用 Codex 打开本工具进行修复。" buttons {"好"} default button 1'
  exit 1
fi

if [[ ! -d node_modules ]]; then
  npm install
fi

if curl -fsS --max-time 1 "http://127.0.0.1:8768/api/health" >/dev/null 2>&1 && \
  curl -fsS --max-time 1 "http://localhost:3000" | grep -q "AI 废文件清理助手"; then
  open "http://localhost:3000"
  exit 0
fi

API_PID=""
if ! curl -fsS --max-time 1 "http://127.0.0.1:8768/api/health" >/dev/null 2>&1; then
  python3 "$APP_DIR/local_api.py" &
  API_PID=$!
fi

cleanup() {
  if [[ -n "$API_PID" ]]; then
    kill "$API_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

(sleep 3; open "http://localhost:3000") &
npm run dev
