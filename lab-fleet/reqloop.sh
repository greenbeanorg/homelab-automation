#!/bin/bash
# Send requests to lb1 until Ctrl-C, then print totals.
# shellcheck disable=SC2034  # start is used in the trap
ok=0; fail=0; start=$(date +%s)
trap 'end=$(date +%s); echo; echo "total=$((ok+fail)) ok=$ok failed=$fail seconds=$((end-start))"; exit' INT TERM
while true; do
  if curl -s -o /dev/null -f --max-time 2 http://lb1/; then
    ok=$((ok+1))
  else
    fail=$((fail+1)); echo "$(date +%T) FAIL"
  fi
  sleep 0.1
done
