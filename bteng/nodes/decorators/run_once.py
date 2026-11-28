"""RunOnce decorator (BehaviorTree.CPP v4's name and port)."""

from __future__ import annotations

from typing import Optional

from bteng.core.node import DecoratorNode, NodeStatus
from bteng.nodes.decorators._ports import as_bool


class RunOnce(DecoratorNode):
    """Run the child to completion once; afterwards do not run it again.

    After the child has returned SUCCESS or FAILURE once, every later tick
    returns SKIPPED — or, with ``then_skip="false"``, that first result again.

    "Once" survives halts: halting the node does not re-arm it.  Only
    ``reset_node()`` (a full restart of the subtree) does.
    """

    def __init__(self, name: str = "RunOnce", child=None, config=None, then_skip: bool = True):
        super().__init__(name, child, config)
        self._then_skip = then_skip
        self._done = False
        self._cached: Optional[NodeStatus] = None

    @classmethod
    def provided_ports(cls):
        from bteng.core.node import InputPort

        return [InputPort("then_skip",
                          "After the first run: true returns SKIPPED, false replays its result",
                          default=True)]

    def tick(self) -> NodeStatus:
        if self._done:
            raw = self.get_input("then_skip", self._then_skip)
            try:
                skip = as_bool(raw)
            except ValueError:
                self.set_feedback_message(f"then_skip={raw!r} is not a boolean; using {self._then_skip}")
                skip = self._then_skip
            return NodeStatus.SKIPPED if skip else self._cached  # type: ignore[return-value]

        status = self._child.execute_tick()
        if status in (NodeStatus.SUCCESS, NodeStatus.FAILURE):
            self._done = True
            self._cached = status
        return status

    def _on_reset(self) -> None:
        self._done = False
        self._cached = None
