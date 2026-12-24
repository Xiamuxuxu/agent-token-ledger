#!/usr/bin/env bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
cd "$(dirname "$0")"

echo "正在打开 AI 算力账本（后台常驻，关掉终端窗口也不影响）..."
if ! python3 tracker.py open; then
  echo ""
  echo "启动失败，请把上面的报错截图发给我。"
  read -r -p "按回车键退出..."
fi
