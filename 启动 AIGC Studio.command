#!/bin/zsh
set -eu
cd -- "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
  echo "需要 Python 3.10 或更高版本。未安装或更改任何软件。"
  exit 1
fi
exec python3 -B app.py serve --open
