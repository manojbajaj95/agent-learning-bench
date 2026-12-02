"""No-model agent that checks the fresh-files reset of PiFreshAgent."""

from __future__ import annotations

from typing import override

from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from agents.pi_fresh.agent import WIPE_ROOTS, PiFreshAgent

PROBE = ".alb-probe"


class MemoryProbeAgent(PiFreshAgent):
    """Each step: fail if an earlier step's probe files survive, then write new ones."""

    @staticmethod
    @override
    def name() -> str:
        return "memory-probe"

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        await self._record_image(environment)

    @override
    async def _run_agent(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        roots = " ".join(WIPE_ROOTS)
        found = await self.exec_as_agent(
            environment,
            command=f"find {roots} -xdev -name '{PROBE}*' 2>/dev/null | sort; true",
        )
        leaked = (getattr(found, "stdout", "") or "").strip()
        if leaked:
            raise RuntimeError(f"files from an earlier step survived: {leaked.split()}")
        await self.exec_as_agent(
            environment,
            command=(
                f"for r in {roots}; do [ -w \"$r\" ] || continue; "
                f"mkdir -p \"$r/{PROBE}-dir\" && echo note > \"$r/{PROBE}-dir/note\" "
                f"&& echo note > \"$r/{PROBE}-file\"; done; true"
            ),
        )
