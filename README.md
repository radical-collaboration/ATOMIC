# ATOMIC Workflow Manager

`atomic-wm` runs campaigns of atomistic workflows over a federation of
computing resources: workstations, clusters and HPC allocations. It is the
workflow manager of the ATOMIC project (NSF award 2409835).

- [ORBIT](https://github.com/radical-cybertools/radical.orbit) connects the
  resources and runs the tasks. Its broker hosts the resource federation.
- [AuCaM](https://github.com/radical-cybertools/aucam) plans and steers the
  campaigns: what starts, what is cancelled, when the goal is reached.
- `atomic-wm` is the layer on top: the campaign service, the command line
  tools, the Explorer page, and a synthetic workload to try it with.

```
atomic-campaign ──▶ ORBIT broker ◀──▶ atomic-service   (AuCaM)
  (or Explorer)      federation
                         ▲
                         └── atomic-join, on every resource
```

## Install

| on | command | gives |
|---|---|---|
| the service host | `pip install '.[service]'` | everything, with ORBIT and AuCaM (Python >= 3.11) |
| a resource | `./bootstrap.sh <venv> <atomic-join arguments>` | ORBIT, the command line tools and the workload |
| a user's machine | `pip install '.[cli]'` | the command line tools |

The plain `pip install .` has no dependencies and provides the synthetic
workload only. All commands run from a checkout of this repository, and need
Python >= 3.10 unless noted.

## Run

**1. Broker.** It needs a TLS certificate, a key and a token, see the ORBIT
documentation. The variable makes the Explorer show the campaign page of the
service:

```sh
export RADICAL_ORBIT_ENDPOINT_UI_MODULES=atomic_campaign
radical-orbit-broker.py --host 0.0.0.0 --port 8003 \
                        --plugins task_dispatcher,federation
```

**2. Campaign service,** on the same host or next to it:

```sh
atomic-service --broker https://<broker host>:8003
```

It keeps running campaigns through a broker restart. If the service itself
stops, its running campaigns are marked as interrupted and do not resume.

**3. Resources.** On each of them, for example in an interactive allocation:

```sh
atomic-join --broker https://<broker host>:8003 --name my_box \
            --mode allocation --software lammps,pytorch
```

**4. A campaign:**

```sh
export RADICAL_ORBIT_BROKER_URL=https://<broker host>:8003
export ATOMIC_CAMPAIGN_ENDPOINT=ep_cm        # the service's name

atomic-resources
atomic-campaign submit examples/campaign_sweep.json --wait
```

Every tool takes `--broker`, `--cert` and `--token`. Their defaults are
`$RADICAL_ORBIT_BROKER_URL`, `~/.radical/orbit/broker_cert.pem` and
`~/.radical/orbit/broker.token`.

## Documentation

- [Campaigns and the campaign service](docs/campaign.md)
- [Joining and leaving the federation](docs/join.md)
- [The synthetic workload](docs/workload.md)
- [The Explorer page](docs/ui.md)
- [Grain-boundary frames](contrib/gb_frames/README.md), a separate package
  which needs a classifier that is not published

## Develop

```sh
pip install '.[service,test]'
pytest
pytest contrib/gb_frames/tests
flake8 atomic_wm tests contrib
```

License: MIT, see [LICENSE.md](LICENSE.md).
