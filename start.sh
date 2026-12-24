#!/usr/bin/env sh
# 斗地主辅助工具 · Linux / macOS 启动入口
# 用法：sh start.sh            （交互菜单，与 Windows 的 start.bat 等价）
#       sh start.sh check      （环境自检）
#       sh start.sh assistant  （启动牌局助手）
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  exec python3 -X utf8 bootstrap_env.py "$@"
elif command -v python >/dev/null 2>&1; then
  exec python -X utf8 bootstrap_env.py "$@"
else
  echo "未找到 Python 3，请先安装 Python 3.9 或更高版本（https://www.python.org/downloads/）。"
  exit 1
fi
