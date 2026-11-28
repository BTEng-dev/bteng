"""KeepRunningUntilFailure decorator (BehaviorTree.CPP's name)."""

from __future__ import annotations

from bteng.core.node import DecoratorNode, NodeStatus


class KeepRunningUntilFailure(DecoratorNode):
    """Return RUNNING while the child succeeds or runs; FAILURE once it fails.

    A succeeded child is ticked again on the next tick, so this loops the child
    until it fails.  A SKIPPED child passes through as SKIPPED.
    """

    def __init__(self, name: str = "KeepRunningUntilFailure", child=None, config=None):
        super().__init__(name, child, config)

    def tick(self) -> NodeStatus:
        status = self._child.execute_tick()
        if status in (NodeStatus.FAILURE, NodeStatus.SKIPPED):
            return status
        return NodeStatus.RUNNING
