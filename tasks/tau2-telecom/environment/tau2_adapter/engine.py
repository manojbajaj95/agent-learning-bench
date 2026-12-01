"""Thin Harbor adapter over Sierra tau2-bench Telecom v1.0.1.

Preserves tau2's native TelecomEnvironment, UserSimulator, and
evaluate_simulation() grader while enforcing:
  - true reset of customer, device/telecom DB, conversation, and per-call
    scratch between calls (preserving only declared learner state),
  - strict isolation of scenario IDs, initial state, user goals, and verifier
    assertions from the agent,
  - separate accounting of agent tool/turn counts, user-simulator LLM cost,
    and grader cost.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

OPT_DIR = Path(os.environ.get("TAU2_OPT_DIR", "/opt/tau2-telecom"))
DATA_DIR = Path(os.environ.get("TAU2_DATA_DIR", str(OPT_DIR / "data")))
MANIFEST_PATH = OPT_DIR / "manifest.json"
STATE_DIR = OPT_DIR / "state"
TRIAL_STATE_PATH = STATE_DIR / "trial_state.json"
CALL_STATE_PATH = STATE_DIR / "current_call.json"
PRIVATE_LEDGER_PATH = STATE_DIR / "ledger.jsonl"

APP_DIR = Path(os.environ.get("TAU2_APP_DIR", "/app"))
CALL_SCRATCH_DIR = APP_DIR / "call"
DESK_DIR = APP_DIR / "desk"
FEEDBACK_PATH = DESK_DIR / "feedback.jsonl"
VERIFIER_DIR = Path(os.environ.get("TAU2_VERIFIER_DIR", "/logs/verifier"))

DEFAULT_USER_LLM = "gpt-4.1"
DEFAULT_MAX_STEPS = 100
DEFAULT_MAX_ERRORS = 10
MAX_USER_TOOL_LOOPS = 12


def _ensure_tau2_env() -> None:
    os.environ.setdefault("TAU2_DATA_DIR", str(DATA_DIR))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _import_tau2() -> dict[str, Any]:
    _ensure_tau2_env()
    from tau2.data_model.message import (
        AssistantMessage,
        Message,
        MultiToolMessage,
        ToolCall,
        ToolMessage,
        UserMessage,
    )
    from tau2.data_model.simulation import SimulationRun, TerminationReason
    from tau2.data_model.tasks import Task
    from tau2.domains.telecom.environment import get_environment
    from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
    from tau2.orchestrator.orchestrator import DEFAULT_FIRST_AGENT_MESSAGE
    from tau2.user.user_simulator import UserSimulator, UserState

    return {
        "AssistantMessage": AssistantMessage,
        "Message": Message,
        "MultiToolMessage": MultiToolMessage,
        "ToolCall": ToolCall,
        "ToolMessage": ToolMessage,
        "UserMessage": UserMessage,
        "SimulationRun": SimulationRun,
        "TerminationReason": TerminationReason,
        "Task": Task,
        "get_environment": get_environment,
        "EvaluationType": EvaluationType,
        "evaluate_simulation": evaluate_simulation,
        "DEFAULT_FIRST_AGENT_MESSAGE": DEFAULT_FIRST_AGENT_MESSAGE,
        "UserSimulator": UserSimulator,
        "UserState": UserState,
    }


def _dump_messages(messages: list[Any]) -> list[dict[str, Any]]:
    return [m.model_dump(mode="json") for m in messages]


def _load_messages(raw: list[dict[str, Any]], t2: dict[str, Any]) -> list[Any]:
    adapter = TypeAdapter(list[t2["Message"]])
    return adapter.validate_python(raw)


def load_manifest() -> dict[str, Any]:
    if not MANIFEST_PATH.is_file():
        raise RuntimeError(f"Missing manifest at {MANIFEST_PATH}")
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def get_step_spec(step_index: int) -> dict[str, Any]:
    manifest = load_manifest()
    for step in manifest["steps"]:
        if int(step["step_index"]) == int(step_index):
            return step
    raise ValueError(f"Unknown step_index: {step_index}")


def load_task_by_id(task_id: str, t2: dict[str, Any]) -> Any:
    tasks_path = DATA_DIR / "tau2" / "domains" / "telecom" / "tasks.json"
    raw_tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    if isinstance(raw_tasks, dict) and "tasks" in raw_tasks:
        raw_tasks = raw_tasks["tasks"]
    for item in raw_tasks:
        if item.get("id") == task_id:
            return t2["Task"].model_validate(item)
    raise ValueError(f"Task {task_id!r} not found in {tasks_path}")


def _load_trial_state() -> dict[str, Any]:
    if not TRIAL_STATE_PATH.is_file():
        return {"next_step": 1, "open_step": None, "settled": {}}
    return json.loads(TRIAL_STATE_PATH.read_text(encoding="utf-8"))


def _save_trial_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TRIAL_STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(TRIAL_STATE_PATH)


def _load_call_state() -> dict[str, Any]:
    if not CALL_STATE_PATH.is_file():
        raise RuntimeError("No active call. Wait for step setup.")
    return json.loads(CALL_STATE_PATH.read_text(encoding="utf-8"))


def _save_call_state(call_state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CALL_STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(call_state, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(CALL_STATE_PATH)


def _reset_call_scratch() -> None:
    """True reset of per-call scratch dir without touching learner state."""
    if CALL_SCRATCH_DIR.exists():
        shutil.rmtree(CALL_SCRATCH_DIR)
    CALL_SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    # Match /app ownership when running under sudo/root so agent can use /app/call.
    try:
        st = APP_DIR.stat()
        os.chown(CALL_SCRATCH_DIR, st.st_uid, st.st_gid)
    except OSError:
        pass


def _build_env_for_call(task: Any, trajectory: list[Any], t2: dict[str, Any]) -> Any:
    """Reconstruct a fresh native TelecomEnvironment and replay trajectory."""
    env = t2["get_environment"](policy_type="manual", solo_mode=False)
    init_data = task.initial_state.initialization_data if task.initial_state else None
    init_actions = (
        task.initial_state.initialization_actions if task.initial_state else None
    )
    env.set_state(
        initialization_data=init_data,
        initialization_actions=init_actions,
        message_history=list(trajectory),
        strict=True,
    )
    env.sync_tools()
    return env


def _build_user_simulator(task: Any, env: Any, t2: dict[str, Any]) -> Any:
    user_llm = os.environ.get("TAU2_USER_LLM", DEFAULT_USER_LLM)
    raw_args = os.environ.get("TAU2_USER_LLM_ARGS", "").strip()
    llm_args: dict[str, Any] = json.loads(raw_args) if raw_args else {"temperature": 0.0}
    user = t2["UserSimulator"](
        tools=env.get_user_tools(),
        instructions=str(task.user_scenario),
        llm=user_llm,
        llm_args=llm_args,
    )
    seed_raw = os.environ.get("TAU2_SEED", "").strip()
    if seed_raw:
        user.set_seed(int(seed_raw))
    return user


def _step_user_until_text(
    incoming: Any,
    user: Any,
    user_state: Any,
    env: Any,
    trajectory: list[Any],
    call_state: dict[str, Any],
    t2: dict[str, Any],
) -> tuple[Any, Any]:
    """Run the native UserSimulator, executing any user device tool calls."""
    current_in = incoming
    for _ in range(MAX_USER_TOOL_LOOPS):
        user_msg, user_state = user.generate_next_message(current_in, user_state)
        user_msg.timestamp = _now_iso()
        trajectory.append(user_msg)
        if getattr(user_msg, "cost", None):
            call_state["user_sim_cost_usd"] += float(user_msg.cost)
        call_state["sim_steps"] += 1

        if user_msg.is_tool_call():
            tool_messages = []
            for tc in user_msg.tool_calls:
                call_state["user_tool_calls"] += 1
                tool_msg = env.get_response(tc)
                tool_msg.timestamp = _now_iso()
                env.sync_tools()
                trajectory.append(tool_msg)
                tool_messages.append(tool_msg)
                if tool_msg.error:
                    call_state["num_errors"] += 1
            if len(tool_messages) == 1:
                current_in = tool_messages[0]
            else:
                current_in = t2["MultiToolMessage"](
                    role="tool", tool_messages=tool_messages
                )
            continue

        if t2["UserSimulator"].is_stop(user_msg):
            call_state["done"] = True
            call_state["termination_reason"] = t2["TerminationReason"].USER_STOP.value
        elif call_state["sim_steps"] >= call_state["max_steps"]:
            call_state["done"] = True
            call_state["termination_reason"] = t2["TerminationReason"].MAX_STEPS.value
        elif call_state["num_errors"] >= call_state["max_errors"]:
            call_state["done"] = True
            call_state["termination_reason"] = (
                t2["TerminationReason"].TOO_MANY_ERRORS.value
            )
        return user_msg, user_state

    call_state["done"] = True
    call_state["termination_reason"] = t2["TerminationReason"].MAX_STEPS.value
    fallback = t2["UserMessage"](
        role="user",
        content="I need to hang up now. ###STOP###",
        timestamp=_now_iso(),
    )
    trajectory.append(fallback)
    return fallback, user_state


def cmd_open(step_index: int) -> dict[str, Any]:
    """Open the next call in strict run order with a full environment reset."""
    trial = _load_trial_state()
    if str(step_index) in trial["settled"]:
        raise RuntimeError(f"Step {step_index} is already settled and cannot be reopened.")
    if trial["open_step"] is not None:
        if int(trial["open_step"]) == int(step_index):
            # Idempotent if setup.sh is re-invoked before the call starts,
            # but refuse if the agent has already taken actions.
            existing = _load_call_state()
            if existing["customer_greeted"] or existing["tool_calls"] > 0:
                raise RuntimeError(
                    f"Step {step_index} is already in progress and cannot be reset."
                )
            return {"step_name": existing["step_name"], "status": "ready"}
        raise RuntimeError(
            f"Cannot open step {step_index} while step {trial['open_step']} is unsettled."
        )
    if int(step_index) != int(trial["next_step"]):
        raise RuntimeError(
            f"Out-of-order open: expected step {trial['next_step']}, got {step_index}."
        )

    spec = get_step_spec(step_index)
    t2 = _import_tau2()
    task = load_task_by_id(spec["task_id"], t2)

    # True reset: wipe previous call state and per-call scratch directory.
    if CALL_STATE_PATH.exists():
        CALL_STATE_PATH.unlink()
    _reset_call_scratch()

    # Validate that the native environment initializes cleanly for this task.
    env = _build_env_for_call(task, [], t2)
    del env

    first_msg = deepcopy(t2["DEFAULT_FIRST_AGENT_MESSAGE"])
    first_msg.timestamp = _now_iso()

    call_state = {
        "simulation_id": str(uuid.uuid4()),
        "step_index": int(spec["step_index"]),
        "step_name": spec["step_name"],
        "task_id": spec["task_id"],
        "started_at": _now_iso(),
        "customer_greeted": False,
        "done": False,
        "termination_reason": None,
        "max_steps": DEFAULT_MAX_STEPS,
        "max_errors": DEFAULT_MAX_ERRORS,
        "sim_steps": 0,
        "agent_turns": 0,
        "tool_calls": 0,
        "user_tool_calls": 0,
        "num_errors": 0,
        "user_sim_cost_usd": 0.0,
        "last_customer_message": None,
        "trajectory": _dump_messages([first_msg]),
        "user_state": None,
    }
    _save_call_state(call_state)

    trial["open_step"] = int(step_index)
    _save_trial_state(trial)
    return {"step_name": spec["step_name"], "status": "ready"}


def cmd_policy() -> str:
    t2 = _import_tau2()
    env = t2["get_environment"](policy_type="manual", solo_mode=False)
    return env.get_policy()


def cmd_tools() -> list[dict[str, Any]]:
    t2 = _import_tau2()
    env = t2["get_environment"](policy_type="manual", solo_mode=False)
    return [tool.openai_schema for tool in env.get_tools()]


def cmd_status() -> dict[str, Any]:
    call = _load_call_state()
    return {
        "call": call["step_name"],
        "active": not call["done"],
        "customer_greeted": call["customer_greeted"],
        "agent_turns": call["agent_turns"],
        "tool_calls": call["tool_calls"],
        "sim_steps": call["sim_steps"],
        "max_steps": call["max_steps"],
        "termination_reason": call["termination_reason"],
        "last_customer_message": call["last_customer_message"],
    }


def cmd_start() -> dict[str, Any]:
    """Answer the incoming call and receive the customer's opening message."""
    call = _load_call_state()
    if call["customer_greeted"]:
        return {
            "call": call["step_name"],
            "active": not call["done"],
            "customer_message": call["last_customer_message"],
            "termination_reason": call["termination_reason"],
        }
    if call["done"]:
        raise RuntimeError(f"Call {call['step_name']} has already ended.")

    t2 = _import_tau2()
    task = load_task_by_id(call["task_id"], t2)
    trajectory = _load_messages(call["trajectory"], t2)
    env = _build_env_for_call(task, trajectory, t2)
    user = _build_user_simulator(task, env, t2)
    user_state = user.get_init_state()

    first_agent_msg = trajectory[-1]
    user_msg, user_state = _step_user_until_text(
        incoming=first_agent_msg,
        user=user,
        user_state=user_state,
        env=env,
        trajectory=trajectory,
        call_state=call,
        t2=t2,
    )

    call["customer_greeted"] = True
    call["last_customer_message"] = user_msg.content
    call["trajectory"] = _dump_messages(trajectory)
    call["user_state"] = user_state.model_dump(mode="json")
    _save_call_state(call)

    return {
        "call": call["step_name"],
        "active": not call["done"],
        "customer_message": user_msg.content,
        "termination_reason": call["termination_reason"],
    }


def cmd_call_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one native Telecom agent tool call on the live environment."""
    call = _load_call_state()
    if call["done"]:
        raise RuntimeError(f"Call {call['step_name']} has already ended.")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")

    t2 = _import_tau2()
    task = load_task_by_id(call["task_id"], t2)
    trajectory = _load_messages(call["trajectory"], t2)
    env = _build_env_for_call(task, trajectory, t2)

    tc_id = f"call_{uuid.uuid4().hex[:12]}"
    tool_call = t2["ToolCall"](
        id=tc_id,
        name=tool_name,
        arguments=arguments,
        requestor="assistant",
    )
    assistant_msg = t2["AssistantMessage"](
        role="assistant",
        content=None,
        tool_calls=[tool_call],
        timestamp=_now_iso(),
    )
    trajectory.append(assistant_msg)
    call["tool_calls"] += 1
    call["sim_steps"] += 1

    tool_msg = env.get_response(tool_call)
    tool_msg.timestamp = _now_iso()
    env.sync_tools()
    trajectory.append(tool_msg)

    if tool_msg.error:
        call["num_errors"] += 1
    if call["num_errors"] >= call["max_errors"]:
        call["done"] = True
        call["termination_reason"] = t2["TerminationReason"].TOO_MANY_ERRORS.value
    elif call["sim_steps"] >= call["max_steps"]:
        call["done"] = True
        call["termination_reason"] = t2["TerminationReason"].MAX_STEPS.value

    call["trajectory"] = _dump_messages(trajectory)
    _save_call_state(call)

    return {
        "call": call["step_name"],
        "tool": tool_name,
        "error": bool(tool_msg.error),
        "result": tool_msg.content,
        "active": not call["done"],
        "termination_reason": call["termination_reason"],
    }


def cmd_reply(message: str) -> dict[str, Any]:
    """Send an agent text message to the customer and get the customer's reply."""
    text = message.strip()
    if not text:
        raise ValueError("Reply message cannot be empty.")

    call = _load_call_state()
    if call["done"]:
        raise RuntimeError(f"Call {call['step_name']} has already ended.")
    if not call["customer_greeted"]:
        raise RuntimeError("Answer the call with `telecom start` before replying.")

    t2 = _import_tau2()
    task = load_task_by_id(call["task_id"], t2)
    trajectory = _load_messages(call["trajectory"], t2)
    env = _build_env_for_call(task, trajectory, t2)
    user = _build_user_simulator(task, env, t2)
    user_state = t2["UserState"].model_validate(call["user_state"])

    assistant_msg = t2["AssistantMessage"](
        role="assistant",
        content=text,
        timestamp=_now_iso(),
    )
    trajectory.append(assistant_msg)
    call["agent_turns"] += 1
    call["sim_steps"] += 1

    user_msg, user_state = _step_user_until_text(
        incoming=assistant_msg,
        user=user,
        user_state=user_state,
        env=env,
        trajectory=trajectory,
        call_state=call,
        t2=t2,
    )

    call["last_customer_message"] = user_msg.content
    call["trajectory"] = _dump_messages(trajectory)
    call["user_state"] = user_state.model_dump(mode="json")
    _save_call_state(call)

    return {
        "call": call["step_name"],
        "active": not call["done"],
        "customer_message": user_msg.content,
        "termination_reason": call["termination_reason"],
    }


def cmd_end() -> dict[str, Any]:
    """End the active call from the agent's side."""
    call = _load_call_state()
    t2 = _import_tau2()
    if not call["done"]:
        call["done"] = True
        call["termination_reason"] = t2["TerminationReason"].AGENT_STOP.value
        _save_call_state(call)
    return {
        "call": call["step_name"],
        "active": False,
        "termination_reason": call["termination_reason"],
    }


def cmd_oracle_solve(step_index: int) -> dict[str, Any]:
    """Root-only oracle: replay task.evaluation_criteria.actions on native env."""
    call = _load_call_state()
    if int(call["step_index"]) != int(step_index):
        raise RuntimeError(
            f"Oracle mismatch: open step is {call['step_index']}, requested {step_index}"
        )

    t2 = _import_tau2()
    task = load_task_by_id(call["task_id"], t2)
    trajectory = _load_messages(call["trajectory"], t2)
    env = _build_env_for_call(task, trajectory, t2)

    actions = (
        task.evaluation_criteria.actions
        if task.evaluation_criteria and task.evaluation_criteria.actions
        else []
    )
    for action in actions:
        tc = t2["ToolCall"](
            id=f"oracle_{uuid.uuid4().hex[:12]}",
            name=action.name,
            arguments=dict(action.arguments),
            requestor=action.requestor,
        )
        if action.requestor == "assistant":
            msg = t2["AssistantMessage"](
                role="assistant",
                content=None,
                tool_calls=[tc],
                timestamp=_now_iso(),
            )
            call["tool_calls"] += 1
        else:
            msg = t2["UserMessage"](
                role="user",
                content=None,
                tool_calls=[tc],
                timestamp=_now_iso(),
            )
            call["user_tool_calls"] += 1
        trajectory.append(msg)
        tool_msg = env.get_response(tc)
        tool_msg.timestamp = _now_iso()
        env.sync_tools()
        trajectory.append(tool_msg)
        call["sim_steps"] += 1

    closing_user = t2["UserMessage"](
        role="user",
        content="Everything works now, thank you! ###STOP###",
        timestamp=_now_iso(),
    )
    trajectory.append(closing_user)
    call["customer_greeted"] = True
    call["last_customer_message"] = closing_user.content
    call["done"] = True
    call["termination_reason"] = t2["TerminationReason"].USER_STOP.value
    call["trajectory"] = _dump_messages(trajectory)
    _save_call_state(call)

    return {
        "call": call["step_name"],
        "actions_replayed": len(actions),
        "termination_reason": call["termination_reason"],
    }


def _write_verifier_outputs(reward_payload: dict[str, Any]) -> None:
    VERIFIER_DIR.mkdir(parents=True, exist_ok=True)
    (VERIFIER_DIR / "reward.txt").write_text(
        f"{reward_payload['reward']}\n", encoding="utf-8"
    )
    (VERIFIER_DIR / "reward.json").write_text(
        json.dumps(reward_payload, indent=2) + "\n", encoding="utf-8"
    )


def cmd_settle(step_index: int) -> dict[str, Any]:
    """Root-only verifier: grade the call using tau2's native evaluate_simulation."""
    trial = _load_trial_state()
    if str(step_index) in trial["settled"]:
        cached = trial["settled"][str(step_index)]
        _write_verifier_outputs(cached)
        return cached

    if trial["open_step"] is None or int(trial["open_step"]) != int(step_index):
        raise RuntimeError(
            f"Cannot settle step {step_index}; open_step is {trial['open_step']}."
        )

    call = _load_call_state()
    spec = get_step_spec(step_index)
    t2 = _import_tau2()
    task = load_task_by_id(call["task_id"], t2)
    trajectory = _load_messages(call["trajectory"], t2)

    reason_str = call["termination_reason"]
    if reason_str is None:
        reason = t2["TerminationReason"].AGENT_STOP
    else:
        reason = t2["TerminationReason"](reason_str)

    sim_run = t2["SimulationRun"](
        id=call["simulation_id"],
        task_id=task.id,
        timestamp=call["started_at"],
        start_time=call["started_at"],
        end_time=_now_iso(),
        duration=0.0,
        termination_reason=reason,
        messages=trajectory,
        user_cost=float(call["user_sim_cost_usd"]),
    )

    reward_info = t2["evaluate_simulation"](
        simulation=sim_run,
        task=task,
        evaluation_type=t2["EvaluationType"].ALL,
        solo_mode=False,
        domain="telecom",
        strict_replay=True,
    )

    env_checks = reward_info.env_assertions or []
    env_pass_rate = (
        sum(1 for c in env_checks if c.met) / len(env_checks) if env_checks else 1.0
    )

    reward_payload: dict[str, Any] = {
        "reward": float(reward_info.reward),
        "tool_calls": int(call["tool_calls"]),
        "agent_turns": int(call["agent_turns"]),
        "user_tool_calls": int(call["user_tool_calls"]),
        "user_sim_cost_usd": round(float(call["user_sim_cost_usd"]), 6),
        "grader_cost_usd": 0.0,
        "env_assertion_pass_rate": round(float(env_pass_rate), 4),
    }

    # Commit verifier score BEFORE any optional post-score feedback reveal.
    _write_verifier_outputs(reward_payload)

    audit_row = {
        "step_index": int(spec["step_index"]),
        "call": spec["step_name"],
        "task_id": spec["task_id"],
        "family": spec["family"],
        "phase": spec["phase"],
        "holdout": bool(spec["holdout"]),
        "official_split": spec["official_split"],
        "termination_reason": reason.value,
        "reward_info": reward_info.model_dump(mode="json"),
        **reward_payload,
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with PRIVATE_LEDGER_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(audit_row) + "\n")
    os.chmod(PRIVATE_LEDGER_PATH, 0o600)

    # Optional scalar feedback channel: disabled by default (TAU2_FEEDBACK_MODE=none).
    feedback_mode = os.environ.get("TAU2_FEEDBACK_MODE", "none").strip().lower()
    if feedback_mode == "scalar":
        DESK_DIR.mkdir(parents=True, exist_ok=True)
        with FEEDBACK_PATH.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "call": spec["step_name"],
                        "reward": reward_payload["reward"],
                    }
                )
                + "\n"
            )
        try:
            st = APP_DIR.stat()
            os.chown(DESK_DIR, st.st_uid, st.st_gid)
            os.chown(FEEDBACK_PATH, st.st_uid, st.st_gid)
        except OSError:
            pass

    trial["settled"][str(step_index)] = reward_payload
    trial["open_step"] = None
    trial["next_step"] = int(step_index) + 1
    _save_trial_state(trial)

    if CALL_STATE_PATH.exists():
        CALL_STATE_PATH.unlink()

    return reward_payload
