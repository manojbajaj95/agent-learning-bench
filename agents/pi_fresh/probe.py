"""No-model agent that checks the fresh-files reset of PiFreshAgent."""

from __future__ import annotations

import shlex
from typing import override

from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from agents.pi_fresh.agent import IMAGE_COPY, RESTORE_ROOT, WIPE_ROOTS, PiFreshAgent

PROBE = ".alb-probe"


class MemoryProbeAgent(PiFreshAgent):
    """Each step: fail if an earlier step's probe files survive or an image file
    under /app is gone, then write new probe files and delete the image files."""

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
        listed = await self.exec_as_root(
            environment,
            command=f"cd {IMAGE_COPY} 2>/dev/null && find {RESTORE_ROOT[1:]} ! -type d 2>/dev/null | sort; true",
        )
        image = [f"/{f}" for f in (getattr(listed, "stdout", "") or "").split()]
        if image:
            gone = await self.exec_as_agent(
                environment,
                command=" ".join(["for f in", *map(shlex.quote, image), '; do [ -e "$f" ] || echo "$f"; done; true']),
            )
            missing = (getattr(gone, "stdout", "") or "").split()
            if missing:
                raise RuntimeError(f"image files were not put back: {missing}")
            await self.exec_as_agent(
                environment,
                command=" ".join(["rm -f", *map(shlex.quote, image), "2>/dev/null; true"]),
            )
        await self.exec_as_agent(
            environment,
            command=(
                f"for r in {roots}; do [ -w \"$r\" ] || continue; "
                f"mkdir -p \"$r/{PROBE}-dir\" && echo note > \"$r/{PROBE}-dir/note\" "
                f"&& echo note > \"$r/{PROBE}-file\"; done; true"
            ),
        )
