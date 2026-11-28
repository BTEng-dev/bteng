"""Repeat decorator (BehaviorTree.CPP's name and port)."""

from __future__ import annotations

from bteng.core.node import DecoratorNode, NodeStatus


class Repeat(DecoratorNode):
    """Run the child until it has succeeded ``num_cycles`` times.

    * One child cycle per tick: between cycles the node returns RUNNING, so a
      tick's cost never depends on how fast the child settles.
    * Child FAILURE → FAILURE (the count restarts next time).
    * Child SKIPPED → SKIPPED (the count restarts; a skip is not a cycle).
    * ``num_cycles`` < 0 repeats forever (RUNNING until the child fails);
      0 returns SUCCESS without running the child.

    ``num_cycles`` is an input port re-read every tick, so it may come from the
    blackboard: ``<Repeat num_cycles="{laps}">``.
    """

    def __init__(self, name: str = "Repeat", child=None, config=None, num_cycles: int = 1):
        super().__init__(name, child, config)
        self._num_cycles = num_cycles
        self._completed = 0

    @classmethod
    def provided_ports(cls):
        from bteng.core.node import InputPort

        return [InputPort("num_cycles", "Successful child cycles required; -1 repeats forever",
                          default=1)]

    def _budget(self) -> int:
        raw = self.get_input("num_cycles", self._num_cycles)
        try:
            return int(raw)
        except (TypeError, ValueError):
            self.set_feedback_message(
                f"num_cycles={raw!r} is not an integer; using {self._num_cycles}"
            )
            return self._num_cycles

    def tick(self) -> NodeStatus:
        cycles = self._budget()
        forever = cycles < 0
        if self._status != NodeStatus.RUNNING:
            self._completed = 0
        if not forever and self._completed >= cycles:
            self._completed = 0
            return NodeStatus.SUCCESS

        status = self._child.execute_tick()
        if status == NodeStatus.RUNNING:
            return NodeStatus.RUNNING
        if status == NodeStatus.FAILURE:
            self._completed = 0
            return NodeStatus.FAILURE
        if status == NodeStatus.SKIPPED:
            self._completed = 0
            self._child.halt()
            return NodeStatus.SKIPPED

        self._completed += 1
        self._child.halt()  # back to IDLE so the next cycle starts it fresh
        if not forever and self._completed >= cycles:
            self._completed = 0
            return NodeStatus.SUCCESS
        self.set_feedback_message(
            f"cycle {self._completed}/{'∞' if forever else cycles} done"
        )
        return NodeStatus.RUNNING

    def _on_halt(self) -> None:
        self._completed = 0
