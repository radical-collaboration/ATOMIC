#!/bin/bash
# watch.sh CID -- print campaign state changes until it ends
T=$(cat /home/merzky/atomic-t4/home/.radical/orbit/broker.token); last=
while true; do
  line=$(curl -sk -m 10 -H "Authorization: Bearer $T" https://127.0.0.1:10016/ep_cm/atomic_campaign/campaign/default/$1 | python3 -c "
import json,sys,collections
try: d=json.load(sys.stdin)
except Exception as e: print(\"ERR\",e); sys.exit()
c=collections.Counter(s[\"state\"] for w in d.get(\"workflows\",[]) for s in w[\"stages\"])
print(d.get(\"state\"),d.get(\"reason\") or \"\",dict(c))")
  [ "$line" != "$last" ] && echo "$(date -u +%T) $line" && last=$line
  case "$line" in DONE*|FAILED*|CANCELED*|INTERRUPTED*) break;; esac
  sleep 5
done
