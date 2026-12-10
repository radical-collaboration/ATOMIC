#!/bin/bash
# demo-up.sh [minutes] -- on the login node: tmux session atomic-demo,
# salloc one m5290 interactive CPU node, then demo-join.sh inside it.
MIN=${1:-60}
S=atomic-demo
D=/pscratch/sd/m/merzky/atomic-gb
if tmux has-session -t $S 2>/dev/null; then echo "tmux session $S exists; run demo-down.sh first" >&2; exit 1; fi
mkdir -p $PSCRATCH/atomic-t4/scratch
tmux new-session -d -s $S -x 200 -y 50
tmux pipe-pane -t $S -o "cat >> $PSCRATCH/atomic-t4/demo-tmux.log"
tmux send-keys -t $S "salloc -A m5290 -C cpu -q interactive -N 1 -t $MIN" Enter
echo "demo-up: waiting for allocation ($MIN min) ..."
for i in $(seq 1 120); do            # up to 10 min
  sleep 5
  tmux capture-pane -p -t $S | grep -q 'are ready for job' && break
done
if ! tmux capture-pane -p -t $S | grep -q 'are ready for job'; then
  echo "demo-up: allocation not ready after 10 min; see 'tmux attach -t $S'" >&2; exit 1
fi
sleep 5                               # let the compute-node shell start
tmux send-keys -t $S "bash $D/demo-join.sh" Enter
for i in $(seq 1 24); do              # up to 2 min for the join
  sleep 5
  tmux capture-pane -p -t $S | grep -qE 'teardown: atomic-leave|Error|error|not inside' && break
done
tmux capture-pane -p -t $S -S -40 | grep -v '^$' | tail -20
