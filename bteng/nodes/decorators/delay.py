"""Delay decorator (BehaviorTree.CPP's name and port)."""

from __future__ import annotations

from typing import Optional

from bteng.concurrency.clock import Clock, WallClock
from bteng.core.node import DecoratorNode, NodeStatus


class Delay(DecoratorNode):
    """Wait ``delay_msec`` milliseconds, then tick the child and return its status.

    The node is RUNNING while it waits; it never blocks the tick.  The wait
    starts on the first tick of an activation and is re-armed after the child
    settles or the node is halted.

    Units: XML / port in **milliseconds**; the Python constructor's ``delay``
    is in seconds, like ``Timeout(duration=)``.
    """

    def __init__(
        self,
        name: str = "Delay",
        child=None,
        config=None,
        delay: float = 0.0,
        clock: Optional[Clock] = None,
    ):
        super().__init__(name, child, config)
        self._delay = delay
        self._clock: Clock = clock or WallClock()
        self._fire_at: Optional[float] = None

    @classmethod
    def provided_ports(cls):
        from bteng.core.node import InputPort

        return [InputPort("delay_msec", "Milliseconds to wait before ticking the child",
                          default=0)]

    def _wait(self) -> float:
        raw = self.get_input("delay_msec", None)
        if raw is None:
            return self._delay
        try:
            return float(raw) / 1000.0
        except (TypeError, ValueError):
            self.set_feedback_message(
                f"delay_msec={raw!r} is not a number of milliseconds; "
                f"using {self._delay * 1000:g}"
            )
            return self._delay

    def tick(self) -> NodeStatus:
        now = self._clock.monotonic()
        if self._fire_at is None:
            self._fire_at = now + self._wait()
        if now < self._fire_at:
            return NodeStatus.RUNNING

        status = self._child.execute_tick()
        if status != NodeStatus.RUNNING:
            self._fire_at = None
        return status

    def _on_halt(self) -> None:
        self._fire_at = None

    def _on_reset(self) -> None:
        self._fire_at = None
