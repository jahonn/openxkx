#!/bin/bash
# Restart train_wudang.py if it exits with an error (not on lock conflict=3 or clean finish).
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"
while true; do
  python3 train_wudang.py all 100 60 80 >> train.out 2>&1
  rc=$?
  echo "[$(date +%H:%M:%S)] supervisor: trainer exited rc=$rc" >> train.out
  if [ $rc -eq 3 ] || [ $rc -eq 0 ]; then exit $rc; fi
  sleep 20
done
