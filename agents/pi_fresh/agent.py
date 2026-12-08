"""Harbor pi that keeps no agent-written files between steps."""

from __future__ import annotations

import shlex
from typing import override

from harbor.agents.installed.pi import Pi
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

STATE_DIR = "/var/lib/alb-fresh"
MARKER = f"{STATE_DIR}/step-end"
START = f"{STATE_DIR}/installed"
IMAGE_DIRS = f"{STATE_DIR}/image-dirs"
IMAGE_COPY = f"{STATE_DIR}/image"
RESTORE_ROOT = "/app"
WIPE_ROOTS = ("/app", "/home/agent", "/tmp", "/var/tmp")


def wipe_command(uid: int | str = "agent") -> str:
    """Shell that deletes what `uid` wrote before the last step ended.

    ctime is set by the kernel, so the agent cannot backdate a file. Files
    from the image and agent install are older than START; files from the
    next step's workdir upload and setup.sh are newer than MARKER. Both stay.
    An image file under /app that the agent changed is put back as the image
    had it, since the agent may not be able to recreate it (a root-owned dir).
    """
    roots = " ".join(shlex.quote(r) for r in WIPE_ROOTS)
    user = shlex.quote(str(uid))
    return (
        f"[ -f {MARKER} ] && [ -f {START} ] || exit 0; "
        f"for r in {roots}; do [ -d \"$r\" ] || continue; "
        f"dirs=$(find \"$r\" -xdev -mindepth 1 -depth -type d -user {user} -cnewer {START} ! -cnewer {MARKER} 2>/dev/null | grep -vxF -f {IMAGE_DIRS}); "
        f"find \"$r\" -xdev -mindepth 1 -user {user} ! -type d -cnewer {START} ! -cnewer {MARKER} -delete 2>/dev/null; "
        "[ -n \"$dirs\" ] && printf '%s\\n' \"$dirs\" | xargs -r -d '\\n' rmdir 2>/dev/null; "
        f"done; [ -d {IMAGE_COPY}{RESTORE_ROOT} ] && cp -an {IMAGE_COPY}{RESTORE_ROOT}/. {RESTORE_ROOT}/; true"
    )


class PiFreshAgent(Pi):
    """Pi that starts every step with no files the agent wrote earlier.

    Harbor keeps the container between steps, so plain pi can carry notes,
    caches and old answers from one step to the next. Root-owned engine state
    is kept.
    """

    @staticmethod
    @override
    def name() -> str:
        return "pi-fresh"

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        await super().install(environment)
        await self._record_image(environment)

    async def _record_image(self, environment: BaseEnvironment) -> None:
        roots = " ".join(shlex.quote(r) for r in WIPE_ROOTS)
        await self.exec_as_root(
            environment,
            command=(
                f"mkdir -p {IMAGE_COPY} && chmod 700 {STATE_DIR} && "
                f"find {roots} -xdev -type d 2>/dev/null > {IMAGE_DIRS}; "
                f"[ -f {START} ] || (cd / && find {RESTORE_ROOT[1:]} -xdev -user agent ! -type d "
                f"-exec cp -a --parents {{}} {IMAGE_COPY}/ \\; 2>/dev/null); "
                f"[ -f {START} ] || touch {START}; true"
            ),
        )

    @override
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        await self.exec_as_root(environment, command=wipe_command())
        await self._own_logs(environment)
        try:
            await self._run_agent(instruction, environment, context)
        finally:
            await self.exec_as_root(environment, command=f"touch {MARKER}")

    async def _own_logs(self, environment: BaseEnvironment) -> None:
        # Harbor chowns the logs mount to the host user after each step; a
        # resumed step keeps that dir, so pi could not write its log or session.
        uid = (await self.exec_as_agent(environment, command="id -u")).stdout
        uid = (uid or "").strip()
        if uid.isdigit():
            logs = shlex.quote(str(self.environment_logs_dir))
            await self.exec_as_root(environment, command=f"chown -R {uid} {logs} 2>/dev/null; true")

    async def _run_agent(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        await super().run(instruction, environment, context)
