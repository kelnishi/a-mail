#!/usr/bin/env bash
# uninstall.sh — Removes what install.sh set up: the LaunchAgent, skill links, hooks, MCP entries and
# the Codex block. Keeps the a-mail home's mail and config unless --purge is passed.
#
# The work is `amail uninstall` (bin/amail). This script finds Python 3.9 or newer and runs it from
# the checkout, passing every option through.

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

IS_WINDOWS=0
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) IS_WINDOWS=1 ;;
esac

resolve_python_bin() {
  local candidate
  for candidate in \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/Current/bin/python3 \
    /Applications/Xcode.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/Current/bin/python3
  do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      python3 -c 'import sys; print(sys.executable)' | tr -d '\r'
    else
      command -v python3
    fi
    return 0
  fi
  # Windows (Git Bash): the py launcher, then python, as install.sh finds them.
  local launcher
  for launcher in "py -3" "python"; do
    # shellcheck disable=SC2086
    if command -v ${launcher%% *} >/dev/null 2>&1 && $launcher -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      # shellcheck disable=SC2086
      $launcher -c 'import sys; print(sys.executable)' | tr -d '\r'
      return 0
    fi
  done
  return 1
}

native_path() {
  if [[ "$IS_WINDOWS" -ne 1 ]]; then
    printf '%s\n' "$1"
    return 0
  fi
  local dir
  if dir="$(cd "$(dirname "$1")" 2>/dev/null && pwd -W 2>/dev/null)"; then
    printf '%s/%s\n' "${dir%/}" "$(basename "$1")"
  else
    cygpath -m "$1"
  fi
}

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      echo "Usage: ./uninstall.sh [--purge] [--home <dir>]"
      echo "  --purge        Also delete the a-mail home, including archived mail"
      echo "  --home <dir>   The a-mail home (default: \$AMAIL_HOME or ~/.a-mail)"
      exit 0
      ;;
  esac
done

if ! PYTHON_BIN="$(resolve_python_bin)" || [[ -z "$PYTHON_BIN" ]]; then
  echo "uninstall.sh: Python 3.9 or newer was not found (tried python3, py -3 and python)." >&2
  exit 1
fi

if [[ "$IS_WINDOWS" -eq 1 ]]; then
  HOME="$(native_path "$HOME")"
  export HOME
  if [[ -n "${AMAIL_HOME:-}" ]]; then
    AMAIL_HOME="$(native_path "$AMAIL_HOME")"
    export AMAIL_HOME
  fi
fi

exec "$PYTHON_BIN" "$(native_path "$REPO_DIR/bin/amail")" uninstall "$@"
