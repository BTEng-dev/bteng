"""SequenceWithMemory control node (BehaviorTree.CPP's name; alias SequenceStar)."""

from __future__ import annotations

from bteng.core.node import ControlNode, NodeStatus


class SequenceWithMemory(ControlNode):
    """A Sequence that does not rewind after a failure.

    * Child SUCCESS or SKIPPED → advance to the next child.
    * Child RUNNING → return RUNNING (resume at the same child next tick).
    * Child FAILURE → return FAILURE **and remember that child**: the next
      activation starts at the failed child, not at the first one.  Children
      that already succeeded are not run again.
    * All children done → return SUCCESS (SKIPPED if every child was skipped)
      and start from the first child next time.

    Halting the node while it is RUNNING clears the memory.

    Use it where earlier steps are expensive or must not repeat — e.g. a pick
    that already succeeded should not be redone because the place failed.
    """

    def __init__(self, name: str = "SequenceWithMemory", children=None, config=None):
        super().__init__(name, children or [], config)
        self._current_idx: int = 0

    def tick(self) -> NodeStatus:
        while self._current_idx < len(self._children):
            status = self._children[self._current_idx].execute_tick()
            if status == NodeStatus.RUNNING:
                return NodeStatus.RUNNING
            if status == NodeStatus.FAILURE:
                return NodeStatus.FAILURE  # memory kept: retry this child next time
            self._current_idx += 1  # SUCCESS or SKIPPED

        result = NodeStatus.SKIPPED if self._all_children_skipped() else NodeStatus.SUCCESS
        self._current_idx = 0
        self._halt_children()
        return result

    def _on_halt(self) -> None:
        self._current_idx = 0

    def _on_reset(self) -> None:
        self._current_idx = 0
