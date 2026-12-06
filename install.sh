#!/usr/bin/env bash
# install.sh — Sets a-mail up from this checkout: the development install.
#
# The work is `amail setup` (bin/amail), which a package install runs too. This script finds
# Python 3.9 or newer and runs it from the checkout, passing every option through.

set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Windows under Git Bash (or MSYS2/Cygwin): native programs, and the paths they read, need Windows paths.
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
  # Any python3 on PATH, if it is 3.9 or newer.
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    if [[ "$IS_WINDOWS" -eq 1 ]]; then
      python3 -c 'import sys; print(sys.executable)' | tr -d '\r'
    else
      command -v python3
    fi
    return 0
  fi
  # Windows (Git Bash) has no python3: the py launcher, then python, each resolved to the interpreter itself.
  # (A fresh Windows has a python3 that only opens the Store; the version check above passes over it.)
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

# A path as a native program reads it: C:/Users/... on Windows, unchanged elsewhere. Git Bash's own `pwd -W`
# first: a cygpath that comes earlier on PATH (Anaconda ships one) can map /tmp and /usr somewhere else.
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

case "${1:-}" in
  -h|--help)
    echo "Usage: ./install.sh [options]"
    echo ""
    echo "Sets a-mail up from this checkout by running 'amail setup'. The options are setup's:"
    echo ""
    ;;
esac

if ! PYTHON_BIN="$(resolve_python_bin)" || [[ -z "$PYTHON_BIN" ]]; then
  echo "install.sh: Python 3.9 or newer was not found (tried python3, py -3 and python)." >&2
  exit 1
fi

if [[ "$IS_WINDOWS" -eq 1 ]]; then
  # Python reads HOME and AMAIL_HOME as given, so it gets their Windows form.
  HOME="$(native_path "$HOME")"
  export HOME
  if [[ -n "${AMAIL_HOME:-}" ]]; then
    AMAIL_HOME="$(native_path "$AMAIL_HOME")"
    export AMAIL_HOME
  fi
fi

exec "$PYTHON_BIN" "$(native_path "$REPO_DIR/bin/amail")" setup "$@"
