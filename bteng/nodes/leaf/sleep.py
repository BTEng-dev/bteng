"""Sleep leaf (BehaviorTree.CPP's name; ``msec`` port, ``duration`` synonym)."""

from __future__ import annotations

from typing import List, Optional

from bteng.concurrency.clock import Clock, WallClock
from bteng.core.node import InputPort, NodeConfig, NodeStatus, PortDefinition
from bteng.nodes.leaf.action import ActionNode

_PORTS = ("msec", "duration")


class Sleep(ActionNode):
    """Return RUNNING for a number of milliseconds, then SUCCESS.

    ``<Sleep msec="500"/>`` (BehaviorTree.CPP) and ``<Sleep duration="500"/>``
    (BTEng) are the same: both are **milliseconds**, like ``Timeout``.  Either
    may be a blackboard reference.  It never blocks the tick thread.

    Giving both, or a literal that is not a non-negative number, fails when the
    tree is built.
    """

    def __init__(
        self,
        name: str = "Sleep",
        config: Optional[NodeConfig] = None,
        clock: Optional[Clock] = None,
    ):
        super().__init__(name, config)
        self._clock: Clock = clock or WallClock()
        self._fire_at: Optional[float] = None
        self._check_config()

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        # No declared defaults: a seeded default would make "both given"
        # undetectable.  Absent means 0 ms.
        return [
            InputPort("msec", "Milliseconds to stay RUNNING", required=False),
            InputPort("duration", "Synonym of msec (BTEng name), milliseconds",
                      required=False),
        ]

    def _given(self) -> List[str]:
        cfg = self._config
        return [p for p in _PORTS if p in cfg.params or p in cfg.input_ports]

    def _check_config(self) -> None:
        given = self._given()
        if len(given) > 1:
            raise ValueError(
                f"Sleep {self.name!r}: give either msec or duration (both are "
                f"milliseconds), not both"
            )
        for port in given:
            if port in self._config.params:
                raw = self._config.params[port]
                try:
                    ok = float(raw) >= 0
                except (TypeError, ValueError):
                    ok = False
                if not ok:
                    raise ValueError(
                        f"Sleep {self.name!r}: {port}={raw!r} must be a non-negative "
                        f"number of milliseconds"
                    )

    def _seconds(self) -> Optional[float]:
        for port in _PORTS:
            raw = self.get_input(port, None)
            if raw is None:
                continue
            try:
                return max(float(raw), 0.0) / 1000.0
            except (TypeError, ValueError):
                self.set_feedback_message(f"{port}={raw!r} is not a number of milliseconds")
                return None
        return 0.0

    def tick(self) -> NodeStatus:
        now = self._clock.monotonic()
        if self._fire_at is None:
            seconds = self._seconds()
            if seconds is None:
                return NodeStatus.FAILURE
            self._fire_at = now + seconds
        if now < self._fire_at:
            return NodeStatus.RUNNING
        self._fire_at = None
        return NodeStatus.SUCCESS

    def _on_halt(self) -> None:
        self._fire_at = None

    def _on_reset(self) -> None:
        self._fire_at = None
