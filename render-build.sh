#!/usr/bin/env bash
set -euo pipefail

# 1. Install Python dependencies (Render auto-provisions uv when uv.lock exists)
uv sync --no-dev

# 2. Ensure Node >= 20 is available for Vite 8 frontend build (user-space fallback)
need_node=1
if command -v node >/dev/null 2>&1; then
  node_major="$(node -v | sed -E 's/^v([0-9]+).*/\1/')"
  if [ "${node_major:-0}" -ge 20 ] 2>/dev/null; then
    need_node=0
  fi
fi

if [ "$need_node" -eq 1 ]; then
  NODE_VER="v22.14.0"
  curl -fsSL "https://nodejs.org/dist/${NODE_VER}/node-${NODE_VER}-linux-x64.tar.gz" -o /tmp/node.tar.gz
  mkdir -p /tmp/node-dist
  tar -xzf /tmp/node.tar.gz -C /tmp/node-dist --strip-components=1
  export PATH="/tmp/node-dist/bin:$PATH"
  rm -f /tmp/node.tar.gz
fi

# 3. Build React + Vite assets into client/dist (include devDependencies even if NODE_ENV=production)
(cd client && npm ci --include=dev && npm run build)

rm -rf /tmp/node-dist
