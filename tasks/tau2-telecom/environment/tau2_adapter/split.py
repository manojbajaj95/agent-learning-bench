"""Deterministic ALB and official task splits for tau2-bench Telecom v1.0.1.

The default ALB split constructs a 30-call continual-learning stream from the
pinned v1.0.1 `base` manifest (114 tasks) with:
  - Phases 1-3 (calls 1-18): learning across the three fault families
    (mobile_data_issue, service_issue, mms_issue), exposing every held-out
    fault factor individually while never combining a family's held-out pair.
  - Phase 4 (calls 19-21): retention check revisiting mobile_data_issue after
    12 intervening calls in service_issue and mms_issue (A -> B -> C -> A').
  - Phase 5 (calls 22-30): compositional holdout tail (3 calls per family,
    interleaved) where every call combines its family's held-out fault pair
    and is chosen to avoid near-duplicate fault sets from Phases 1-4.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

PINNED_TAU2_VERSION = "v1.0.1"
PINNED_TAU2_COMMIT = "fc0055dc4e0a316c3f83133267fbd6faaa770992"

TASK_ID_RE = re.compile(r"^\[([^\]]+)\](.+)\[PERSONA:([^\]]+)\]$")

FAMILIES = ("mobile_data_issue", "service_issue", "mms_issue")

# Each pair's factors appear individually during learning (Phases 1-3),
# never together in Phases 1-4, and always together in that family's
# holdout tail (Phase 5).
HELD_OUT_PAIRS: dict[str, tuple[str, str]] = {
    "mobile_data_issue": ("bad_vpn", "data_usage_exceeded"),
    "service_issue": ("break_apn_settings", "overdue_bill_suspension"),
    "mms_issue": ("bad_wifi_calling", "user_abroad_roaming_enabled_off"),
}

PERSONA_ORDER = {"None": 0, "Easy": 1, "Hard": 2}


@dataclass(frozen=True)
class ParsedTaskId:
    task_id: str
    family: str
    faults: tuple[str, ...]
    persona: str


@dataclass(frozen=True)
class StepSpec:
    step_index: int
    step_name: str
    task_id: str
    family: str
    faults: tuple[str, ...]
    persona: str
    phase: str
    holdout: bool
    official_split: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["faults"] = list(self.faults)
        return data


def parse_task_id(task_id: str) -> ParsedTaskId:
    match = TASK_ID_RE.match(task_id)
    if not match:
        raise ValueError(f"Unrecognized tau2 telecom task id: {task_id!r}")
    family, faults_raw, persona = match.groups()
    faults = tuple(sorted(faults_raw.split("|")))
    return ParsedTaskId(task_id=task_id, family=family, faults=faults, persona=persona)


def has_held_out_pair(parsed: ParsedTaskId) -> bool:
    pair = HELD_OUT_PAIRS.get(parsed.family)
    if pair is None:
        return False
    return pair[0] in parsed.faults and pair[1] in parsed.faults


def _jaccard(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    sa, sb = set(a), set(b)
    union = sa | sb
    return len(sa & sb) / len(union) if union else 0.0


def _max_similarity(candidate: ParsedTaskId, reference: list[ParsedTaskId]) -> float:
    same_family = [r for r in reference if r.family == candidate.family]
    if not same_family:
        return 0.0
    return max(_jaccard(candidate.faults, r.faults) for r in same_family)


def _select_learning_family(
    pool: list[ParsedTaskId],
    pair: tuple[str, str],
    count: int,
) -> list[ParsedTaskId]:
    """Select `count` learning tasks covering both factors of `pair` individually."""
    factor_a, factor_b = pair

    def sort_key(item: ParsedTaskId) -> tuple[int, int, str]:
        return (len(item.faults), PERSONA_ORDER.get(item.persona, 9), item.task_id)

    only_a = sorted(
        [t for t in pool if factor_a in t.faults and factor_b not in t.faults],
        key=sort_key,
    )
    only_b = sorted(
        [t for t in pool if factor_b in t.faults and factor_a not in t.faults],
        key=sort_key,
    )
    neither = sorted(
        [t for t in pool if factor_a not in t.faults and factor_b not in t.faults],
        key=sort_key,
    )

    chosen: list[ParsedTaskId] = []
    seen_ids: set[str] = set()

    def take(source: list[ParsedTaskId], k: int) -> None:
        taken = 0
        for item in source:
            if item.task_id in seen_ids:
                continue
            chosen.append(item)
            seen_ids.add(item.task_id)
            taken += 1
            if taken >= k:
                break

    # Guarantee at least 2 exposures to each individual factor in the learning phase.
    take(only_a, 2)
    take(only_b, 2)
    take(neither, count - len(chosen))
    if len(chosen) < count:
        take(only_a, count - len(chosen))
    if len(chosen) < count:
        take(only_b, count - len(chosen))

    if len(chosen) != count:
        raise ValueError(f"Could not select {count} tasks (got {len(chosen)})")
    # Order by fault count then deterministic task_id so early calls are approachable.
    return sorted(chosen, key=sort_key)


def build_alb_split(split_tasks: dict[str, list[str]]) -> list[StepSpec]:
    """Build the canonical 30-call ALB Telecom continual-learning stream."""
    base_ids = split_tasks["base"]
    train_set = set(split_tasks.get("train", []))
    test_set = set(split_tasks.get("test", []))

    parsed_by_family: dict[str, list[ParsedTaskId]] = {fam: [] for fam in FAMILIES}
    for tid in base_ids:
        parsed = parse_task_id(tid)
        if parsed.family in parsed_by_family:
            parsed_by_family[parsed.family].append(parsed)

    learn_selected: dict[str, list[ParsedTaskId]] = {}
    learn_remaining: dict[str, list[ParsedTaskId]] = {}
    holdout_pool: dict[str, list[ParsedTaskId]] = {}

    for fam in FAMILIES:
        items = parsed_by_family[fam]
        holdout_pool[fam] = [t for t in items if has_held_out_pair(t)]
        no_pair = [t for t in items if not has_held_out_pair(t)]
        selected = _select_learning_family(no_pair, HELD_OUT_PAIRS[fam], count=6)
        selected_ids = {t.task_id for t in selected}
        learn_selected[fam] = selected
        learn_remaining[fam] = [t for t in no_pair if t.task_id not in selected_ids]

    # Phase 4: retention check on mobile_data_issue (3 fresh calls, still no held-out pair)
    retention_pool = sorted(
        learn_remaining["mobile_data_issue"],
        key=lambda t: (len(t.faults), PERSONA_ORDER.get(t.persona, 9), t.task_id),
    )
    retention_selected = retention_pool[:3]
    if len(retention_selected) != 3:
        raise ValueError("Insufficient remaining mobile_data_issue tasks for retention")

    prior_items = (
        learn_selected["mobile_data_issue"]
        + learn_selected["service_issue"]
        + learn_selected["mms_issue"]
        + retention_selected
    )

    # Phase 5: 3 compositional holdout calls per family, maximizing distance from prior calls
    holdout_by_family: dict[str, list[ParsedTaskId]] = {}
    for fam in FAMILIES:
        ranked = sorted(
            holdout_pool[fam],
            key=lambda t: (
                round(_max_similarity(t, prior_items), 6),
                len(t.faults),
                PERSONA_ORDER.get(t.persona, 9),
                t.task_id,
            ),
        )
        picked = ranked[:3]
        if len(picked) != 3:
            raise ValueError(f"Insufficient holdout tasks for {fam}")
        holdout_by_family[fam] = picked

    # Interleave holdout calls across families: mobile, service, mms x 3
    holdout_interleaved: list[ParsedTaskId] = []
    for idx in range(3):
        for fam in FAMILIES:
            holdout_interleaved.append(holdout_by_family[fam][idx])

    ordered_blocks: list[tuple[str, bool, list[ParsedTaskId]]] = [
        ("mobile_data_learn", False, learn_selected["mobile_data_issue"]),
        ("service_learn", False, learn_selected["service_issue"]),
        ("mms_learn", False, learn_selected["mms_issue"]),
        ("mobile_data_retention", False, retention_selected),
        ("holdout_compositional", True, holdout_interleaved),
    ]

    steps: list[StepSpec] = []
    step_num = 1
    for phase, is_holdout, items in ordered_blocks:
        for item in items:
            official = (
                "train"
                if item.task_id in train_set
                else "test"
                if item.task_id in test_set
                else "base"
            )
            steps.append(
                StepSpec(
                    step_index=step_num,
                    step_name=f"call-{step_num:02d}",
                    task_id=item.task_id,
                    family=item.family,
                    faults=item.faults,
                    persona=item.persona,
                    phase=phase,
                    holdout=is_holdout,
                    official_split=official,
                )
            )
            step_num += 1

    validate_alb_split(steps)
    return steps


def validate_alb_split(steps: list[StepSpec]) -> None:
    """Assert all structural invariants of the 30-call ALB split."""
    if len(steps) != 30:
        raise ValueError(f"Expected 30 steps in ALB split, got {len(steps)}")

    task_ids = [s.task_id for s in steps]
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("Duplicate task_id in ALB split")

    cores = [(s.family, s.faults) for s in steps]
    if len(set(cores)) != len(cores):
        raise ValueError("Duplicate persona-stripped (family, faults) in ALB split")

    non_holdout = [s for s in steps if not s.holdout]
    holdout = [s for s in steps if s.holdout]
    if len(non_holdout) != 21 or len(holdout) != 9:
        raise ValueError(
            f"Expected 21 non-holdout + 9 holdout steps, got {len(non_holdout)} + {len(holdout)}"
        )

    for s in non_holdout:
        pair = HELD_OUT_PAIRS[s.family]
        if pair[0] in s.faults and pair[1] in s.faults:
            raise ValueError(f"Held-out pair {pair} leaked into non-holdout step {s.step_name}")

    for s in holdout:
        pair = HELD_OUT_PAIRS[s.family]
        if not (pair[0] in s.faults and pair[1] in s.faults):
            raise ValueError(f"Holdout step {s.step_name} missing held-out pair {pair}")

    # Every individual held-out factor must appear at least twice in learning phases.
    learn_only = [s for s in steps if s.phase.endswith("_learn")]
    for fam, (factor_a, factor_b) in HELD_OUT_PAIRS.items():
        fam_learn = [s for s in learn_only if s.family == fam]
        count_a = sum(1 for s in fam_learn if factor_a in s.faults)
        count_b = sum(1 for s in fam_learn if factor_b in s.faults)
        if count_a < 2 or count_b < 2:
            raise ValueError(
                f"Learning phase for {fam} under-exposes held-out factors: "
                f"{factor_a}={count_a}, {factor_b}={count_b}"
            )

    # Retention phase must revisit mobile_data_issue after service_issue and mms_issue.
    phases = [s.phase for s in steps]
    if phases[:6] != ["mobile_data_learn"] * 6:
        raise ValueError("Unexpected Phase 1")
    if phases[6:12] != ["service_learn"] * 6:
        raise ValueError("Unexpected Phase 2")
    if phases[12:18] != ["mms_learn"] * 6:
        raise ValueError("Unexpected Phase 3")
    if phases[18:21] != ["mobile_data_retention"] * 3:
        raise ValueError("Unexpected Phase 4")
    if phases[21:30] != ["holdout_compositional"] * 9:
        raise ValueError("Unexpected Phase 5")


def build_official_split(split_tasks: dict[str, list[str]], split_name: str) -> list[StepSpec]:
    """Build a step sequence directly from an upstream tau2 split (test, train, small, base)."""
    key = split_name.removeprefix("official-")
    if key not in split_tasks:
        raise ValueError(f"Unknown upstream split: {split_name!r}")
    steps: list[StepSpec] = []
    for idx, tid in enumerate(split_tasks[key], start=1):
        parsed = parse_task_id(tid)
        steps.append(
            StepSpec(
                step_index=idx,
                step_name=f"call-{idx:02d}" if len(split_tasks[key]) < 100 else f"call-{idx:03d}",
                task_id=parsed.task_id,
                family=parsed.family,
                faults=parsed.faults,
                persona=parsed.persona,
                phase=f"official_{key}",
                holdout=(key == "test"),
                official_split=key,
            )
        )
    return steps


def build_split(split_tasks: dict[str, list[str]], split_name: str = "alb") -> list[StepSpec]:
    if split_name == "alb":
        return build_alb_split(split_tasks)
    return build_official_split(split_tasks, split_name)
