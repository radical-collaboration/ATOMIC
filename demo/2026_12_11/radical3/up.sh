#!/bin/bash
# start broker (port 10016) (window b) and ep_cm (window c) in tmux session atomic-t4
cd /home/merzky/atomic-t4
tmux new-session -d -s atomic-t4 -n b "bash -c \"source env.sh; radical-orbit-broker.py --host 0.0.0.0 --port 10016 --plugins task_dispatcher,federation 2>&1 | tee -a logs/broker.log\""
sleep 6
tmux new-window -t atomic-t4 -n c "bash -c \"source env.sh; radical-orbit-endpoint.py --name ep_cm --plugins atomic_campaign 2>&1 | tee -a logs/ep_cm.log\""
