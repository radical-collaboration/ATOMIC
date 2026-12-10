# ATOMIC workflow update:

Fri 2026-12-11, 16:00 CET (15:00 UTC)

Fallback if anything breaks: the narrated video
`~/radical/videos/2026-12-atomic-demo/video/atomic-demo-vo.mp4` (3:18).


## Demo scripts

| where      | path                                            | scripts                                         |
|------------|-------------------------------------------------|-------------------------------------------------|
| Perlmutter | `/pscratch/sd/m/merzky/atomic-gb/`              | `demo-up.sh [min]`, `demo-join.sh`,             |
|            |                                                 | `demo-down.sh`, `env.sh`                        |
| radical.3  | `~/atomic-t4/`                                  | `up.sh` (broker + `ep_cm`, tmux `atomic-t4`),   |
|            |                                                 | `broker-restart.sh [kill\|term] [outage_s]`,    |
|            |                                                 | `join-r3.sh`, `env.sh`, `watch.sh`, `sum.py`    |
| laptop     | `~/radical/videos/2026-12-atomic-demo/scripts/` | `take.py`, `take_problem.py` (rehearsal runs)   |

Copies are in this folder: `perlmutter/`, `radical3/`, `laptop/`.


## Before the call (15:40 CET)

1. radical.3: broker, Campaign Manager endpoint, radical.3 as a resource.
   All three normally run already (tmux `atomic-t4`); check, and start only
   what is missing:

   ```sh
   ssh radical.3
   cd ~/atomic-t4
   tmux ls                         # expect: atomic-t4: 2 windows (b: broker, c: ep_cm)
   ss -ltn | grep 10016            # broker listening on port 10016

   # cold start only, if atomic-t4 is not running:
   ./up.sh                         # window b: broker (task_dispatcher, federation)
                                   # window c: endpoint ep_cm (atomic_campaign / AuCaM)

   # join radical.3 itself (8 cores); once -- the membership survives restarts:
   ./join-r3.sh

   tail -n 5 logs/broker.log logs/ep_cm.log
   ```

   `env.sh` sets the environment for all of these (sourced by the scripts):
   `HOME=~/atomic-t4/home` (broker cert and token in `home/.radical/orbit/`),
   `PATH` with `~/atomic-t4/ve/bin`, the broker URL, the state and store
   directories, `ATOMIC_CAMPAIGN_ENDPOINT=ep_cm` and
   `RADICAL_ORBIT_RHAPSODY_BACKEND=concurrent`.

2. Perlmutter: one interactive node, joined as resource `perlmutter`
   (the worker can do this: "run demo-up.sh 30"):

   ```sh
   ssh perlmutter
   cd /pscratch/sd/m/merzky/atomic-gb
   ./demo-up.sh 30                 # 30 min, m5290 interactive; prints the join output
   ```

   What `demo-up.sh` does, step by step (manual equivalent):

   ```sh
   tmux new -s atomic-demo                              # keeps the allocation alive
   salloc -A m5290 -C cpu -q interactive -N 1 -t 30     # wait for "are ready for job"

   # on the compute node (demo-join.sh):
   source /pscratch/sd/m/merzky/atomic-gb/env.sh        # ATOMIC_GB_ROOT, caches, TMPDIR
   export ATOMIC_GB_ROOT                                # tasks inherit it
   export PATH=$ATOMIC_GB_ROOT/t4/ve/bin:$PATH          # ORBIT 4a7acd0 + fix, atomic_wm
   export RADICAL_ORBIT_BROKER_URL=https://95.217.193.116:10016
   export RADICAL_ORBIT_RHAPSODY_BACKEND=concurrent
   unset RADICAL_LOG_LVL RADICAL_ORBIT_LOG_FILE PYTHONPATH
   atomic-join --name perlmutter --mode allocation --site NERSC --kind hpc \
       --declare shared_fs=false --software lammps,pytorch \
       --scratch $PSCRATCH/atomic-t4/scratch --detach
   ```

   Expect `endpoint ep_perlmutter is connected` and
   `joined federation as 'perlmutter'`. The broker cert and token are in
   `~/.radical/orbit/` on Perlmutter (in place since the 11-26 runs).

3. Open a terminal on the laptop and set the environment:

   ```sh
   export RADICAL_ORBIT_BROKER_URL=https://95.217.193.116:10016
   export ATOMIC_CAMPAIGN_ENDPOINT=ep_cm
   export PATH=~/radical/videos/2026-12-atomic-demo/deps/ve/bin:$PATH
   cd ~/projects/atomic/demo/2026_12_11
   ```

4. Check that both resources are joined:

   ```sh
   atomic-resources
   ```
   Expect `r3` and `perlmutter`, both `ok`.

5. Open the Explorer in the browser:
   `https://95.217.193.116:10016/#plugin/ep_cm/atomic_campaign`
   (log in with the broker token).

6. Optional second terminal for the broker log on radical.3:

   ```sh
   ssh radical.3 "tail -n 0 -F atomic-t4/logs/broker.log \
       | grep --line-buffered -E 'joined|re-read|Uvicorn running|register.*accepted'"
   ```

Share the terminal and the browser side by side.


## Step 1: The Federation (1 min)

```sh
atomic-resources
```

  - Two resources form one pool: radical.3 at Rutgers (8 cores) and a
    Perlmutter node at NERSC (256 cores).
  - Each joined with one command, `atomic-join`, run on the resource. The
    endpoint dials out to the broker: no inbound ports at the site.
  - Perlmutter is an allocation: the endpoint runs inside the batch job
    and leaves when the job ends.
  - The RUN column for r3 shows a stale count; ignore it.


## Step 2: Grain Boundaries: Campaign with a Goal (2 min)

```sh
cat gb-problem.json
atomic-campaign solve gb-problem.json
```

Switch to the Explorer; the campaign `gb-frames` appears.

  - The client submits a science problem: three MD frames of a Sigma11
    grain boundary (steps 63000, 96000, 108000); the goal is one frame in
    transition.
  - The AuCaM server turns the problem into a campaign: one workflow per
    frame, two stages each: denoise, then classify (ACE descriptors,
    structure labels, Yating's trained model).
  - The score is the fraction of phase B; a frame is in transition between
    0.15 and 0.85.
  - The broker places each stage on whichever resource is free; the
    Explorer shows where each stage ran.

    Expected result, after about 50 s:
    
    | frame |   step | score | verdict                          |
    |-------|--------|-------|----------------------------------|
    | 0     |  63000 | 0.005 |                           scored |
    | 1     |  96000 | 0.656 |      in transition: goal reached |
    | 2     | 108000 |       | cancelled before it used compute |

  - The scores match the reference run on both machines.


## Step 3: Steering: poor frames are cancelled (1 min to start)

```sh
cat synthetic-problem.json
atomic-campaign solve synthetic-problem.json
```

  - Eight synthetic frames, each: simulation, training, expensive analysis.
  - When a frame's training score comes in poor (below 0.8), the Campaign
    Manager cancels its analysis; the compute goes to better frames.
  - The stages spread over radical.3 and Perlmutter.


## Step 4: broker restart, during step 3 (2 min)

  About 30 s after the synthetic campaign starts, while analyses run:
  
  ```sh
  ssh radical.3 atomic-t4/broker-restart.sh kill 15
  ```
  
  It prints `kill broker <pid>`, `broker gone, outage 15s`, `broker back`.
  
  - The broker is killed with `kill -9` in the middle of the campaign.
  - The tasks on radical.3 and Perlmutter keep running on their own; the
    Campaign Manager waits the outage out. The Explorer stops updating.
  - The broker comes back; the endpoints reconnect and each pilot re-reads
    the tasks it was running (broker log: `re-read 2 RUNNING task(s)`).
  - Nothing runs twice; the campaign continues where it was.

  Expected result, after about 100 s in total:
  
  - 2 good frames (1 and 4), 2 poor frames cancelled (6 and 7), every frame
    ran, stages on both machines.


## After the demo

  - Ask the worker to run `demo-down.sh` (leaves the federation, ends the
    allocation) and report node-hours.

