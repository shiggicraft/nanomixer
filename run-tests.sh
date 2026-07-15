#!/usr/bin/env bash
# Runs the hardware-free tests (config, ipc, runtime logic).
# The UI smoke test needs PyQt6 and only runs with QT_QPA_PLATFORM set.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")"
PY="${PYTHON:-python3}"
rc=0
for t in tests/test_config.py tests/test_ipc.py tests/test_runtime.py; do
  echo "### $t"
  "$PY" "$t" || rc=1
  echo
done
if "$PY" -c "import PyQt6.QtCore" 2>/dev/null; then
  echo "### tests/test_ui_smoke.py"
  QT_QPA_PLATFORM=offscreen "$PY" tests/test_ui_smoke.py || rc=1
else
  echo "### tests/test_ui_smoke.py — skipped (PyQt6 not in $PY)"
fi
exit $rc
