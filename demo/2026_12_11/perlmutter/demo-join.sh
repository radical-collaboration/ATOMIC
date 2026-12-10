#!/bin/bash
# demo-join.sh -- run INSIDE an allocation (compute node shell).
# Joins Perlmutter to the ATOMIC federation exactly as in T4c (2026-11-26).
set -e
source /pscratch/sd/m/merzky/atomic-gb/env.sh   # ATOMIC_GB_ROOT, caches; unsets PYTHONPATH
export ATOMIC_GB_ROOT                           # tasks inherit the endpoint's env
export PATH=$ATOMIC_GB_ROOT/t4/ve/bin:$PATH
export RADICAL_ORBIT_BROKER_URL=https://95.217.193.116:10016
export RADICAL_ORBIT_RHAPSODY_BACKEND=concurrent
unset RADICAL_LOG_LVL RADICAL_ORBIT_LOG_FILE PYTHONPATH
if [ -z "$SLURM_JOB_ID" ]; then echo "demo-join: not inside an allocation" >&2; exit 1; fi
echo "demo-join: job $SLURM_JOB_ID on $(hostname)"
atomic-join --name perlmutter --mode allocation --site NERSC --kind hpc \
    --declare shared_fs=false --software lammps,pytorch \
    --scratch $PSCRATCH/atomic-t4/scratch --detach
