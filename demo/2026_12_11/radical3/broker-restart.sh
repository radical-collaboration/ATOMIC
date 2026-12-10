#!/bin/bash
# broker-restart.sh [kill|term] [outage_s] -- stop the T4 broker (window b of
# tmux session atomic-t4) and start it again on the same port and state
cd /home/merzky/atomic-t4
mode=${1:-kill}; outage=${2:-20}
pid=$(pgrep -f "radical-orbit-broker.py --host 0.0.0.0 --port 10016" | head -1)
[ -n "$pid" ] || { echo "no broker running"; exit 1; }
echo "$(date -u +%T) $mode broker $pid"
[ "$mode" = term ] && kill -TERM $pid || kill -9 $pid
for i in $(seq 1 30); do kill -0 $pid 2>/dev/null || break; sleep 0.5; done
echo "$(date -u +%T) broker gone, outage ${outage}s"; sleep $outage
tmux kill-window -t atomic-t4:b 2>/dev/null
tmux new-window -t atomic-t4 -n b "bash -c \"source env.sh; radical-orbit-broker.py --host 0.0.0.0 --port 10016 --plugins task_dispatcher,federation 2>&1 | tee -a logs/broker.log\""
for i in $(seq 1 40); do curl -sk -m 3 -o /dev/null https://127.0.0.1:10016/endpoints && break; sleep 0.5; done
echo "$(date -u +%T) broker back"
