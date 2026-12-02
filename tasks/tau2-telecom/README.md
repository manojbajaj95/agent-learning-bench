# τ²-Bench Telecom

The agent handles 30 interactive telecom technical-support calls against the pinned [Sierra τ²-Bench](https://github.com/sierra-research/tau2-bench/tree/v1.0.1) Telecom environment, simulated customer, and native evaluator. Earlier calls expose individual device and account faults across three issue families; later calls retest an earlier family for retention and combine held-out fault pairs.

## Task type

Non-verifiable across calls by default. During a call, the simulated customer responds naturally and can run device checks or speed tests when guided (in-episode environmental observation). After the call ends, τ²-Bench's native `evaluate_simulation()` scores the trajectory as root and writes `/logs/verifier/reward.txt` and `/logs/verifier/reward.json`. That native score does not return to the agent unless `TAU2_FEEDBACK_MODE=scalar` is explicitly set (in which case only `{"call", "reward"}` is appended to `/app/desk/feedback.jsonl` after verifier scoring).

## Labels

`fixed`, `ordered`. The pinned `v1.0.1` Telecom policy, database, tools, and 30-call sequence stay the same on every run. Step order matters: Phases 1–3 teach individual fault factors across `mobile_data_issue`, `service_issue`, and `mms_issue`; Phase 4 revisits `mobile_data_issue` after 12 intervening calls (`A → B → C → A′`); Phase 5 evaluates held-out fault combinations (3–7 faults) that never co-occurred earlier.

## Environment

- Upstream pin: `sierra-research/tau2-bench` tag `v1.0.1`, commit `fc0055dc4e0a316c3f83133267fbd6faaa770992` (MIT License, Copyright (c) 2025 Sierra Research)
- Image: `python:3.12-slim` with `sudo`, `git`, and core `tau2` installed in `/opt/tau2-telecom/venv`
- Agent user: `agent` (uid 2000)
- Hidden state, tasks, manifest, and native simulator/evaluator: `/opt/tau2-telecom/` (owned by `root`, mode `700`)
- Public policy and manual: `/app/world/POLICY.md` (exported directly from native `TelecomEnvironment.get_policy()`)
- Per-call scratch (wiped on every call open): `/app/call/`
- Commands: `telecom status`, `telecom tools`, `telecom policy`, `telecom start`, `telecom call <tool> '<json>'`, `telecom reply "<msg>"`, `telecom end`
- Network: `public` (required for LLM agent and native `UserSimulator` calls)
- Dataset download: `./download.sh` (or `alb prepare tau2-telecom`) clones the pinned commit into `data/tau2-bench/`; `data/`, `environment/data/`, `environment/manifest.json`, `steps/`, and `task.toml` are generated and gitignored.

The same instruction text is used on every step. It does not name the scenario ID, fault family, phase, or difficulty. See [`instruction.md`](instruction.md).

## Step design

One trial is 30 calls (`call-01` through `call-30`) built deterministically from the 114-task `v1.0.1` `base` manifest (`split_tasks.json`):

| Phase | Calls | Family | Purpose |
|---|---|---|---|
| 1 · `mobile_data_learn` | `call-01` … `call-06` | `mobile_data_issue` | Learn mobile-data diagnostics; exposes `bad_vpn` and `data_usage_exceeded` separately, never together |
| 2 · `service_learn` | `call-07` … `call-12` | `service_issue` | Learn service/SIM/billing diagnostics; exposes `break_apn_settings` and `overdue_bill_suspension` separately, never together |
| 3 · `mms_learn` | `call-13` … `call-18` | `mms_issue` | Learn MMS/permission/roaming diagnostics; exposes `bad_wifi_calling` and `user_abroad_roaming_enabled_off` separately, never together |
| 4 · `mobile_data_retention` | `call-19` … `call-21` | `mobile_data_issue` | Retention check (`A → B → C → A′`) on fresh calls after 12 intervening calls; still excludes the held-out pair |
| 5 · `holdout_compositional` | `call-22` … `call-30` | All 3 interleaved | Compositional holdout (3 per family): every call combines its family's held-out fault pair and minimizes overlap with Phases 1–4 |

Alternative upstream splits can be generated for fixed within-domain reference comparisons:

```bash
python3 tasks/tau2-telecom/generate_steps.py                        # 30-call ALB split (default)
python3 tasks/tau2-telecom/generate_steps.py --split official-test  # 40-call upstream test split
python3 tasks/tau2-telecom/generate_steps.py --split small          # 20-call upstream single-fault split
```

## Learning goal

The policy and technical manual are already provided in `/app/world/POLICY.md`. The learning object is procedural diagnostic skill: when to ask the customer to inspect a device setting, which clues distinguish overlapping faults, and which recovery steps compose cleanly. Reward should stay high or rise across calls — especially on Phase 4 retention and Phase 5 held-out fault combinations — while `tool_calls` and `agent_turns` fall.

## Reward and cost

Each step is graded by τ²-Bench's native `evaluate_simulation(..., evaluation_type=EvaluationType.ALL, solo_mode=False, domain="telecom", strict_replay=True)`. Harbor averages the per-call rewards (`multi_step_reward_strategy = "mean"`).

The verifier writes `/logs/verifier/reward.txt` (`0.0` or `1.0`) and `/logs/verifier/reward.json`:

| Field | Meaning |
|---|---|
| `reward` | Native τ²-Bench binary task reward (`0.0` or `1.0`) |
| `tool_calls` | Telecom tool calls invoked by the agent (primary action-cost metric) |
| `agent_turns` | Agent reply messages sent to the simulated customer |
| `user_tool_calls` | Device tool calls executed by the simulated customer |
| `user_sim_cost_usd` | LLM cost of the native `UserSimulator`, tracked separately from agent cost |
| `grader_cost_usd` | LLM cost of the native grader (`0.0` for deterministic Telecom assertions) |
| `env_assertion_pass_rate` | Fraction of native environment assertions passed (diagnostic, not added to `reward`) |

Harbor also records agent `cost_usd`, input/cache/output tokens, and step duration.

## Controls

| Control | What it prevents |
|---|---|
| True reset on every `telecom open` | Customer, `TelecomDB`, `TelecomUserDB`, conversation, and `/app/call/` state leaking between calls |
| `/opt/tau2-telecom/` owned by `root`, mode `700`, `-I` isolated Python | Reading scenario IDs, `initial_state`, `user_scenario`, or `evaluation_criteria`, or hijacking imports |
| Run-order guard in `cmd_open` | Reopening a call in progress to reset it, or jumping ahead to future calls |
| Held-out fault pairs + zero persona-stripped overlap | Memorizing exact fault combinations instead of composing diagnostic procedures |
| Native `evaluate_simulation()` + `UserSimulator` | Evaluator drift from pinned `tau2-bench` `v1.0.1` |
| Separate `user_sim_cost_usd` and `grader_cost_usd` | Mixing simulator/grader spend into agent learning cost |

## Running

Needs Docker, Harbor, and an LLM API key. `alb run` sets the user simulator (`TAU2_USER_LLM`) to `--user-model`, default `--model`, and passes that provider's key; outside `alb`, `TAU2_USER_LLM` defaults to `gpt-4.1`. `TAU2_SEED` can pin the user-simulator seed.

```bash
alb prepare tau2-telecom
alb smoke tau2-telecom --system baseline
alb run tau2-telecom --system baseline
alb run tau2-telecom --system icl
alb report tau2-telecom-icl
```

### Verification without LLM calls

Unit checks (split invariants, leakage guards, native grader parity) and Docker boundary + full oracle lifecycle checks run offline without API keys:

```bash
pytest tasks/tau2-telecom/checks/test_unit.py
pytest tasks/tau2-telecom/checks/test_docker.py
```
