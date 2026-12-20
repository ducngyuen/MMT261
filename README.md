# EdgeBackfill Lab

Reproducible simulation of backlog transfer from edge servers to a capacity-limited central receiver.

The lab compares five send policies after a connection outage. Data generated while an edge is disconnected becomes backlog. After reconnect, that edge has one transmitter and two logical queues: new data and backlog. A central FIFO processor drains arrivals at a finite byte rate. The same seeded workload is replayed for every policy.

## Architecture

```text
WorkloadGenerator  ->  EdgeServer x N  ->  CentralReceiver
                         |                    |
                         policy (P1-P5)       QuotaController (P3, P4 only)
                         two queues           FIFO ingress + processor
```

- `src/models.py` holds packets, scenario config, and validation.
- `src/workload.py` builds a NumPy trace from a seed. Policies do not resample it.
- `src/edge_server.py` generates packets, applies the outage schedule, and runs the single transmitter.
- `src/policies.py` chooses `new`, `backlog`, or `wait`.
- `src/central_receiver.py` is the shared `simpy.Store` and processor.
- `src/metrics.py` and `src/invariants.py` read results after the run.
- `main.py` runs one experiment. `experiments/batch_runner.py` runs the matrix.
- `dashboard/app.py` calls the same engine. The core does not import Streamlit.

Time is in seconds, sizes in bytes, and rates in bytes per second. Packets are not fragmented or preempted. The central buffer is unbounded. A transmission that has already started is allowed to finish after disconnect; a new one is not started while the edge is inside an outage window.

## Setup

From this directory, on Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If activation is blocked:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
```

`run_simulator.py` can create `.venv`, install `requirements.txt`, and open the dashboard.

## Smoke test

```powershell
pytest -q
python main.py --scenario smoke --policy burst --seed 42
```

Expected text includes `Simulation completed`, the policy, scenario, seed, and packet counts. CSV files are written to `outputs/last_run/`. Use `--lang vi` for Vietnamese CLI output.

## Run one policy

Policies: `burst` (P1), `fixed-rate` (P2), `proportional` (P3), `equal` (P4), `fresh` (P5).

```powershell
python main.py --scenario S1 --policy burst --seed 1001
python main.py --scenario S1 --policy fixed-rate --seed 1001
python main.py --scenario S1 --policy proportional --seed 1001
python main.py --scenario S1 --policy equal --seed 1001
python main.py --scenario S1 --policy fresh --seed 1001
```

`S2` through `S5` are selected the same way. Scenario parameters live in `config/default.yaml` and `config/scenarios.yaml`. The YAML key for the short check is `smoke`.

## Run the 500 experiments

```powershell
python -m experiments.batch_runner --scenarios all --policies all --seeds 1001:1020 --workers 4
```

That is 5 scenarios x 5 policies x 20 seeds. `--no-raw` skips per-run CSV files when only the aggregate metrics are needed. `--no-plots` skips figure generation. A smaller check:

```powershell
python -m experiments.batch_runner --scenarios S1 --policies burst,fresh --seeds 1001:1002 --output outputs/sample
```

## Output layout

```text
outputs/
├── raw/<experiment_id>/
│   ├── events.csv
│   ├── packet_metrics.csv
│   ├── central_snapshots.csv
│   ├── edge_snapshots.csv
│   ├── quota_history.csv
│   ├── run_metrics.csv
│   └── edge_metrics.csv
├── metrics/
│   ├── run_metrics.csv
│   ├── edge_metrics.csv
│   ├── final_results.csv
│   └── failures.csv
└── figures/
```

Experiment ids look like `S1_P1_SEED1001`. `final_results.csv` reports mean, median, sample standard deviation, and a 95% Student-t confidence interval for each numeric metric. Runs that fail an invariant are marked `valid=false` and are left out of that summary.

## Metrics

| Metric | Definition |
|---|---|
| Edge wait | Transmission start minus creation time |
| Central queue wait | Processing start minus receive time |
| End-to-end latency | Processing finish minus creation time. Incomplete packets are omitted |
| Edge backlog clearance | Finish time of the last backlog packet minus the reconnect of the outage that created that packet. Requires every backlog packet to be processed |
| Global backlog clearance | Last backlog finish across edges minus the earliest reconnect among edges that had backlog |
| Max central queue | Largest waiting-byte peak observed at receive events. The packet being processed is not part of the queue. Snapshot samples are stored separately as `max_central_queue_bytes` |
| Completion spread | Max minus min edge clearance among edges that fully cleared backlog |

Byte conservation, checked in tests:

```text
generated = sent + queued_at_edge + in_flight_at_edge
received = processed + central_waiting + central_currently_processing
```

`is_backlog` is taken from the outage schedule at creation time, not from how long the packet waited.

## Assumptions and limitations

- No real network, TCP, packet loss, retransmission, database, or authentication.
- Bundled scenarios use one outage window per edge, except S5, which has two waves.
- P3 and P4 replace the backlog grant each quota period. Unused grant does not accumulate. A backlog packet larger than the current grant is skipped, and new data may be sent instead.
- If CONNECT or DISCONNECT happens inside a quota period, P3 and P4 re-split the unused remainder of that period. A change that lands on the period boundary waits for the next full allocation.
- P2 paces backlog from the start of one backlog transmission to the next by `size / fixed_rate`. New data may use the link during the leftover cooldown.
- The central backlog budget is `max(0, target_queue - waiting_bytes) + processing_rate * period * fraction`, and it is 0 at or above the high queue threshold. Each edge is then capped by its backlog and by `link_rate` times the remaining cycle time.
- `main.py` does not need Streamlit. The full `pytest` suite imports the dashboard helpers and needs the packages in `requirements.txt`.

## Dashboard

```powershell
streamlit run dashboard/app.py
```

## Documentation

See `docs/` for the model, policy rules, experiment design, metric definitions, architecture, UI notes, and the experiment report.
