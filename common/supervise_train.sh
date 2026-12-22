#!/bin/bash
# 通用 bot: restart menpai/wudang/train_wudang.py if it exits with an error
# (not on lock conflict=3 or clean finish).
# Logs go to train.out in the repository root (or in OPENXKX_DIR if set).
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${OPENXKX_DIR:-$REPO_ROOT}"
export OPENXKX_DIR="$DATA_DIR"
cd "$REPO_ROOT" || exit 1
while true; do
  python3 -m menpai.wudang.train_wudang all 100 60 80 >> "$DATA_DIR/train.out" 2>&1
  rc=$?
  echo "[$(date +%H:%M:%S)] supervisor: trainer exited rc=$rc" >> "$DATA_DIR/train.out"
  if [ $rc -eq 3 ] || [ $rc -eq 0 ]; then exit $rc; fi
  sleep 20
done
