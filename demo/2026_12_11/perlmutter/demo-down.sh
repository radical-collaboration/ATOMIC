#!/bin/bash
# demo-down.sh -- atomic-leave perlmutter inside the atomic-demo allocation,
# then exit the salloc and close the tmux session.
S=atomic-demo
D=/pscratch/sd/m/merzky/atomic-gb
if ! tmux has-session -t $S 2>/dev/null; then echo "no tmux session $S" >&2; exit 1; fi
tmux send-keys -t $S "source $D/env.sh; export PATH=\$ATOMIC_GB_ROOT/t4/ve/bin:\$PATH RADICAL_ORBIT_BROKER_URL=https://95.217.193.116:10016; atomic-leave perlmutter" Enter
for i in $(seq 1 12); do
  sleep 5
  tmux capture-pane -p -t $S | grep -qE 'stopped endpoint|left the federation|rror' && break
done
sleep 2
tmux capture-pane -p -t $S -S -20 | grep -v '^$' | tail -6
tmux send-keys -t $S 'exit' Enter
sleep 8
tmux capture-pane -p -t $S | grep -v '^$' | tail -3
tmux kill-session -t $S 2>/dev/null
squeue -u $USER
