from __future__ import annotations

from dataclasses import dataclass, field

from .runner import RUNNING, ServiceRunner


@dataclass
class GroupView:
    """A named set of services from .jmr/settings.json, resolved against the scanned workspace."""

    name: str
    members: list[str]
    runners: list[ServiceRunner] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @classmethod
    def resolve(cls, name: str, members: list[str], runners: dict[str, ServiceRunner]) -> "GroupView":
        return cls(name, list(members), [runners[m] for m in members if m in runners],
                   [m for m in members if m not in runners])

    @property
    def running(self) -> int:
        return sum(r.state == RUNNING for r in self.runners)

    @property
    def active(self) -> int:
        return sum(r.active for r in self.runners)

    @property
    def failed(self) -> int:
        return sum(r.state == "failed" for r in self.runners)

    @property
    def external(self) -> int:
        return sum(r.external is not None and not r.active for r in self.runners)

    def start(self, build: bool = True) -> list[str]:
        return [r.name for r in self.runners if not r.active and r.start(build=build)]

    def stop(self) -> list[str]:
        out = [r.name for r in self.runners if r.active]
        for r in self.runners:
            r.stop()
        return out

    def restart(self, build: bool = True) -> list[str]:
        for r in self.runners:
            r.restart(build=build)
        return [r.name for r in self.runners]

    def start_exclusive(self, all_runners: dict[str, ServiceRunner], build: bool = True) -> tuple[list[str], list[str]]:
        """Stops every service outside the group, then starts the group."""
        mine = {r.name for r in self.runners}
        stopped = [r.name for r in all_runners.values() if r.name not in mine and r.active]
        for name in stopped:
            all_runners[name].stop()
        return self.start(build), stopped

    def summary(self) -> str:
        if not self.members:
            return "pusta"
        text = f"{self.running}/{len(self.runners)} działa"
        if self.missing:
            text += f", brak: {len(self.missing)}"
        return text

    def to_json(self) -> dict:
        return {"name": self.name, "services": list(self.members), "missing": list(self.missing),
                "running": self.running, "active": self.active, "failed": self.failed, "external": self.external}


def start_all_targets(runners: dict[str, ServiceRunner]) -> list[ServiceRunner]:
    """What "start all" starts: every idle service, but only one run configuration per service
    (the first, unless one of them is already active), because variants usually share a port."""
    busy = {r.service.base for r in runners.values() if r.service.variant and r.active}
    out: list[ServiceRunner] = []
    seen: set[str] = set()
    for r in runners.values():
        if r.active:
            continue
        if r.service.variant:
            if r.service.base in busy or r.service.base in seen:
                continue
            seen.add(r.service.base)
        out.append(r)
    return out
