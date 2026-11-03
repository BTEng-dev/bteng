"""Fallback (Selector) control node."""

from __future__ import annotations

from bteng.core.node import ControlNode, NodeStatus


class FallbackNode(ControlNode):
    """Tick children left-to-right.

    * Child FAILURE → advance to next child.
    * Child RUNNING → return RUNNING (resume next tick).
    * Child SUCCESS → halt remaining, return SUCCESS.
    * Child SKIPPED → passed over: advance to next child.
    * All children done → return FAILURE, or SKIPPED if every child was
      skipped.
    """

    def __init__(self, name: str = "Fallback", children=None, config=None):
        super().__init__(name, children or [], config)
        self._current_idx: int = 0

    def tick(self) -> NodeStatus:
        while self._current_idx < len(self._children):
            child = self._children[self._current_idx]
            status = child.execute_tick()

            if status == NodeStatus.SUCCESS:
                self._halt_children()
                self._current_idx = 0
                return NodeStatus.SUCCESS

            if status == NodeStatus.RUNNING:
                return NodeStatus.RUNNING

            # FAILURE or SKIPPED → advance
            self._current_idx += 1

        self._current_idx = 0
        if self._all_children_skipped():
            return NodeStatus.SKIPPED
        return NodeStatus.FAILURE

    def halt(self) -> None:
        super().halt()
        self._current_idx = 0
