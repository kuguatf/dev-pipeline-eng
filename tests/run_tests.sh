#!/usr/bin/env bash
# 跑全部自测（不依赖 pytest）
set -u
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
FAIL=0
for t in tests/test_smoke.py tests/test_validators.py; do
  echo "=== $t ==="
  "$PY" "$t" || FAIL=1
done
[ "$FAIL" -eq 0 ] && echo "全部通过" || echo "有失败"
exit $FAIL
