"""Timeout decorator."""

from __future__ import annotations

from typing import Optional

from bteng.concurrency.clock import Clock, WallClock
from bteng.core.node import DecoratorNode, NodeStatus


class Timeout(DecoratorNode):
    """Halt child and return FAILURE if it runs longer than its time budget.

    Otherwise returns the child's status unchanged, SKIPPED included.

    Units differ between the two ways of building one, on purpose:

    - **XML / ports: milliseconds.**  ``<Timeout duration="2500">`` is 2.5 s.
      ``msec`` (BehaviorTree.CPP's name) is accepted as a synonym.  Both are
      input ports re-read every tick, so ``duration="{budget_ms}"`` reads a
      millisecond value from the blackboard.
    - **Python constructor: seconds.**  ``Timeout(duration=2.5)`` is 2.5 s,
      used when no port supplies a value.
    """

    def __init__(
        self,
        name: str = "Timeout",
        child=None,
        config=None,
        duration: float = 1.0,
        clock: Optional[Clock] = None,
    ):
        super().__init__(name, child, config)
        self._duration = duration
        self._clock: Clock = clock or WallClock()
        self._start_time: Optional[float] = None

    @classmethod
    def provided_ports(cls):
        from bteng.core.node import InputPort

        return [
            InputPort("duration", "Milliseconds the child may run before it is halted",
                      default=1000),
            InputPort("msec", "Synonym of duration (BehaviorTree.CPP name), milliseconds",
                      default=1000),
        ]

    def _budget(self) -> float:
        """Seconds allowed this tick: a port (milliseconds), else the ctor value."""
        for port in ("duration", "msec"):
            raw = self.get_input(port, None)
            if raw is None:
                continue
            try:
                return float(raw) / 1000.0
            except (TypeError, ValueError):
                self.set_feedback_message(
                    f"{port}={raw!r} is not a number of milliseconds; "
                    f"using {self._duration * 1000:g}"
                )
                return self._duration
        return self._duration

    def tick(self) -> NodeStatus:
        duration = self._budget()
        now = self._clock.monotonic()
        if self._status != NodeStatus.RUNNING:
            self._start_time = now

        if now - self._start_time > duration:  # type: ignore[operator]
            self._child.halt()
            return NodeStatus.FAILURE

        return self._child.execute_tick()

    def _on_halt(self) -> None:
        self._start_time = None
