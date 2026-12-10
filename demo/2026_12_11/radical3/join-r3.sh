#!/bin/bash
# join-r3.sh -- join radical.3 itself to the T4 federation (8 cores: E5 runs here)
source /home/merzky/atomic-t4/env.sh
export ATOMIC_GB_ROOT=/home/merzky/atomic-gb RADICAL_ORBIT_BROKER_TOKEN=$(cat $HOME/.radical/orbit/broker.token)
unset PYTHONPATH
atomic-join --broker https://127.0.0.1:10016 --name r3 --mode allocation --site Rutgers --kind workstation \
    --declare cores=8,shared_fs=true --software lammps,pytorch --scratch $HOME/scratch/r3 --detach "$@"
