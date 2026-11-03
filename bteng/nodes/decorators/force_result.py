"""ForceSuccess / ForceFailure decorators."""

from __future__ import annotations

from bteng.core.node import DecoratorNode, NodeStatus


class ForceSuccess(DecoratorNode):
    """Return SUCCESS once the child completes.

    RUNNING and SKIPPED pass through: a skipped child did not run, so there is
    no outcome to force.  (Same as BehaviorTree.CPP.)
    """

    def __init__(self, name: str = "ForceSuccess", child=None, config=None):
        super().__init__(name, child, config)

    def tick(self) -> NodeStatus:
        status = self._child.execute_tick()
        if status in (NodeStatus.RUNNING, NodeStatus.SKIPPED):
            return status
        return NodeStatus.SUCCESS


class ForceFailure(DecoratorNode):
    """Return FAILURE once the child completes.

    RUNNING and SKIPPED pass through: a skipped child did not run, so there is
    no outcome to force.  (Same as BehaviorTree.CPP.)
    """

    def __init__(self, name: str = "ForceFailure", child=None, config=None):
        super().__init__(name, child, config)

    def tick(self) -> NodeStatus:
        status = self._child.execute_tick()
        if status in (NodeStatus.RUNNING, NodeStatus.SKIPPED):
            return status
        return NodeStatus.FAILURE
