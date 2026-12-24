#!/usr/bin/env sh
# 明日方舟终末地环带斗牌辅助工具 · Linux / macOS 启动入口
# 用法：sh start.sh            （交互菜单，与 Windows 的 start.bat 等价）
#       sh start.sh check      （环境自检）
#       sh start.sh assistant  （启动牌局助手）
#
# 启动顺序：
#   1) runtime/bin/python3   便携运行时（由 start.sh 自动下载的 Linux / macOS 版）
#   2) 系统 python3 / python
#   3) 都没有时，自动下载 python-build-standalone 便携 Python 到 runtime/（约 25~32 MB，需联网）
cd "$(dirname "$0")" || exit 1

RUNTIME_PY="runtime/bin/python3"
PBS_RELEASE="20261215"
PBS_VERSION="3.13.18"

if [ -x "$RUNTIME_PY" ] && "$RUNTIME_PY" -c "import sys" >/dev/null 2>&1; then
  exec "$RUNTIME_PY" -X utf8 bootstrap_env.py "$@"
fi

if command -v python3 >/dev/null 2>&1 && python3 -c "import sys" >/dev/null 2>&1; then
  exec python3 -X utf8 bootstrap_env.py "$@"
fi

if command -v python >/dev/null 2>&1 && python -c "import sys" >/dev/null 2>&1; then
  exec python -X utf8 bootstrap_env.py "$@"
fi

# ---------- 无系统 Python：自动下载便携 Python ----------
echo "[环境] 未检测到可用的 Python 3，正在准备便携运行时（首次约 25~32 MB，需联网）…"

case "$(uname -s 2>/dev/null)" in
  Linux)
    case "$(uname -m 2>/dev/null)" in
      x86_64|amd64) RUNTIME_ASSET="x86_64-unknown-linux-gnu" ;;
      aarch64|arm64) RUNTIME_ASSET="aarch64-unknown-linux-gnu" ;;
      *) RUNTIME_ASSET="" ;;
    esac
    ;;
  Darwin)
    case "$(uname -m 2>/dev/null)" in
      x86_64|amd64) RUNTIME_ASSET="x86_64-apple-darwin" ;;
      arm64|aarch64) RUNTIME_ASSET="aarch64-apple-darwin" ;;
      *) RUNTIME_ASSET="" ;;
    esac
    ;;
  MINGW*|MSYS*|CYGWIN*)
    echo "[失败] 当前是 Windows 的 Git Bash 环境，请直接双击 start.bat（便携包已内置 Windows 运行时）。"
    exit 1
    ;;
  *)
    RUNTIME_ASSET=""
    ;;
esac

if [ -z "$RUNTIME_ASSET" ]; then
  echo "[失败] 当前系统/架构（$(uname -s 2>/dev/null) $(uname -m 2>/dev/null)）没有预置的自动下载包。"
  echo "       请安装 Python 3.9+（https://www.python.org/downloads/）后重试，或改用 Windows 便携包。"
  exit 1
fi

if [ -n "${DOUDIZHU_RUNTIME_URL:-}" ]; then
  RUNTIME_URL="$DOUDIZHU_RUNTIME_URL"
else
  RUNTIME_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/cpython-${PBS_VERSION}%2B${PBS_RELEASE}-${RUNTIME_ASSET}-install_only_stripped.tar.gz"
fi

ARCHIVE=".runtime-download-$$.tar.gz"
EXTRACT_DIR=".runtime-extract-$$"
BACKUP_DIR=".runtime-old-$$"

cleanup() {
  rm -rf "$ARCHIVE" "$EXTRACT_DIR"
}
trap cleanup 0 1 2 15

fail_download() {
  cleanup
  echo "[失败] 自动下载便携 Python 失败：$1"
  echo "       请检查网络/代理后重试 sh start.sh；或手动安装 Python 3.9+（https://www.python.org/downloads/）。"
  exit 1
}

if command -v curl >/dev/null 2>&1; then
  curl -fL --retry 2 --connect-timeout 20 -o "$ARCHIVE" "$RUNTIME_URL" || fail_download "curl 下载中断"
elif command -v wget >/dev/null 2>&1; then
  wget -O "$ARCHIVE" "$RUNTIME_URL" || fail_download "wget 下载中断"
else
  fail_download "系统缺少 curl 或 wget"
fi

command -v tar >/dev/null 2>&1 || fail_download "系统缺少 tar"
mkdir -p "$EXTRACT_DIR" || fail_download "无法创建临时目录"
tar -xzf "$ARCHIVE" -C "$EXTRACT_DIR" || fail_download "解压失败（压缩包可能损坏）"
[ -x "$EXTRACT_DIR/python/bin/python3" ] || fail_download "压缩包内未找到 python/bin/python3"

# 用新运行时替换旧的 runtime/；旧目录先备份，失败时恢复
if [ -e runtime ]; then
  rm -rf "$BACKUP_DIR"
  mv runtime "$BACKUP_DIR" || fail_download "无法替换旧的 runtime 目录"
fi
if ! mv "$EXTRACT_DIR/python" runtime; then
  if [ -d "$BACKUP_DIR" ]; then mv "$BACKUP_DIR" runtime; fi
  fail_download "无法写入 runtime 目录"
fi
rm -rf "$BACKUP_DIR" "$EXTRACT_DIR" "$ARCHIVE"

if ! "$RUNTIME_PY" -c "import sys" >/dev/null 2>&1; then
  echo "[失败] 便携 Python 下载后无法运行（runtime/bin/python3）。请删除 runtime 目录后重试，或安装系统 Python 3.9+。"
  exit 1
fi

echo "[环境] 便携 Python ${PBS_VERSION} 已就绪：runtime/（首次启动还会在 .venv 安装 numpy / opencv / Pillow，需联网）"
trap - 0 1 2 15
exec "$RUNTIME_PY" -X utf8 bootstrap_env.py "$@"
