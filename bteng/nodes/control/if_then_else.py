"""IfThenElse and WhileDoElse control nodes (BehaviorTree.CPP v4 semantics)."""

from __future__ import annotations

from typing import Optional

from bteng.core.node import ControlNode, NodeStatus

_UNDECIDED: Optional[int] = None


class _Branching(ControlNode):
    """Shared shape: children[0] is the condition, [1] the then-branch, [2] the else."""

    def __init__(self, name: str, children=None, config=None):
        super().__init__(name, children or [], config)
        self._branch: Optional[int] = _UNDECIDED

    def _check_arity(self) -> None:
        if not 2 <= len(self._children) <= 3:
            raise ValueError(
                f"{type(self).__name__} {self.name!r} needs 2 or 3 children "
                f"(condition, then[, else]), has {len(self._children)}"
            )

    def _halt_from(self, first: int) -> None:
        from bteng.core.node import halt_all
        halt_all(self._children[first:])

    def _on_halt(self) -> None:
        self._branch = _UNDECIDED

    def _on_reset(self) -> None:
        self._branch = _UNDECIDED


class IfThenElse(_Branching):
    """children[0] decides once: SUCCESS runs children[1], FAILURE runs children[2].

    * The condition is ticked only until it settles; after that the chosen
      branch keeps running even if the condition would now answer differently
      (use WhileDoElse to re-check every tick).
    * Without an else-branch, a failed condition returns FAILURE.
    * A RUNNING condition returns RUNNING; a SKIPPED condition returns SKIPPED
      and runs neither branch.
    * The node returns the chosen branch's status.
    """

    def __init__(self, name: str = "IfThenElse", children=None, config=None):
        super().__init__(name, children, config)

    def tick(self) -> NodeStatus:
        self._check_arity()
        if self._branch is _UNDECIDED:
            cond = self._children[0].execute_tick()
            if cond == NodeStatus.RUNNING:
                return NodeStatus.RUNNING
            if cond == NodeStatus.SKIPPED:
                self._halt_children()
                return NodeStatus.SKIPPED
            if cond == NodeStatus.SUCCESS:
                self._branch = 1
            elif len(self._children) < 3:
                return NodeStatus.FAILURE
            else:
                self._branch = 2

        status = self._children[self._branch].execute_tick()
        if status != NodeStatus.RUNNING:
            self._branch = _UNDECIDED
            self._halt_children()
        return status


class WhileDoElse(_Branching):
    """Like IfThenElse, but the condition is re-checked on every tick.

    If the answer flips while a branch is RUNNING, that branch is halted before
    the other one starts — two branches are never live at once.  A RUNNING or
    SKIPPED condition halts both branches and returns RUNNING / SKIPPED.
    Without an else-branch, a failed condition halts the then-branch and
    returns FAILURE.
    """

    def __init__(self, name: str = "WhileDoElse", children=None, config=None):
        super().__init__(name, children, config)

    def tick(self) -> NodeStatus:
        self._check_arity()
        cond = self._children[0].execute_tick()
        if cond in (NodeStatus.RUNNING, NodeStatus.SKIPPED):
            self._halt_from(1)
            self._branch = _UNDECIDED
            return cond
        if cond == NodeStatus.SUCCESS:
            wanted = 1
        elif len(self._children) < 3:
            self._halt_from(1)
            self._branch = _UNDECIDED
            return NodeStatus.FAILURE
        else:
            wanted = 2

        if self._branch is not _UNDECIDED and self._branch != wanted:
            self._children[self._branch].halt()
        self._branch = wanted

        status = self._children[wanted].execute_tick()
        if status != NodeStatus.RUNNING:
            self._branch = _UNDECIDED
            self._halt_from(1)
        return status
