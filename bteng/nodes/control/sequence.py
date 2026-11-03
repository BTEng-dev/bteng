"""Sequence control node."""

from __future__ import annotations

from bteng.core.node import ControlNode, NodeStatus


class SequenceNode(ControlNode):
    """Tick children left-to-right.

    * Child SUCCESS → advance to next child.
    * Child RUNNING → return RUNNING (resume next tick).
    * Child FAILURE → halt all, return FAILURE.
    * Child SKIPPED → passed over: advance to next child.
    * All children done → return SUCCESS, or SKIPPED if every child was
      skipped.
    """

    def __init__(self, name: str = "Sequence", children=None, config=None):
        super().__init__(name, children or [], config)
        self._current_idx: int = 0

    def tick(self) -> NodeStatus:
        while self._current_idx < len(self._children):
            child = self._children[self._current_idx]
            status = child.execute_tick()

            if status == NodeStatus.RUNNING:
                return NodeStatus.RUNNING

            if status == NodeStatus.FAILURE:
                self._halt_children()
                self._current_idx = 0
                return NodeStatus.FAILURE

            # SUCCESS or SKIPPED → advance
            self._current_idx += 1

        self._current_idx = 0
        if self._all_children_skipped():
            return NodeStatus.SKIPPED
        return NodeStatus.SUCCESS

    def halt(self) -> None:
        super().halt()
        self._current_idx = 0
