#!/bin/zsh
set -eu
cd -- "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077
for py in "$PWD/.venv-sync/bin/python3" python3 "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"; do
  if "$py" -B -c 'import sys; from cryptography.fernet import Fernet; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
    exec "$py" -B sync.py menu
  fi
done
echo '未找到加密依赖。请按本目录的《加密换机.md》安装到独立环境。工作台仍可单独使用。'
exit 1
