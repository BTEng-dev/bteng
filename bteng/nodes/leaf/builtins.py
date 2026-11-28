"""Built-in leaf nodes — blackboard utilities and status stubs."""
from __future__ import annotations

from bteng.core.node import InputPort, NodeStatus, PortDefinition
from bteng.nodes.leaf.action import ActionNode
from bteng.nodes.leaf.condition import ConditionNode
from typing import List


class AlwaysSuccess(ActionNode):
    """Always returns SUCCESS. Useful as a placeholder or default branch."""

    def tick(self) -> NodeStatus:
        return NodeStatus.SUCCESS


class AlwaysFailure(ActionNode):
    """Always returns FAILURE. Useful for forcing re-evaluation or testing."""

    def tick(self) -> NodeStatus:
        return NodeStatus.FAILURE


class AlwaysRunning(ActionNode):
    """Always returns RUNNING. Useful for blocking a branch indefinitely."""

    def tick(self) -> NodeStatus:
        return NodeStatus.RUNNING


class SetBlackboard(ActionNode):
    """Write a static value to a blackboard key.

    Ports:
        output_key (input) — blackboard key to write (BehaviorTree.CPP's name)
        key        (input) — the same, BTEng's original name
        value      (input) — value to write

    ``<SetBlackboard output_key="speed" value="0.5"/>`` and
    ``<SetBlackboard key="speed" value="0.5"/>`` are equivalent.
    """

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        return [
            InputPort("output_key", "Blackboard key to write (BehaviorTree.CPP name)",
                      required=False),
            InputPort("key",   "Blackboard key to write", required=False),
            InputPort("value", "Value to write"),
        ]

    @classmethod
    def port_alternatives(cls) -> List[tuple]:
        return [("output_key", "key")]

    def tick(self) -> NodeStatus:
        key = self.get_input("output_key")
        if key is None:
            key = self.get_input("key")
        if key is None:
            self.set_feedback_message("port 'output_key' (or 'key') not set")
            return NodeStatus.FAILURE
        if self._config.blackboard is None:
            self.set_feedback_message("no blackboard attached")
            return NodeStatus.FAILURE
        value = self.get_input("value")
        self._config.blackboard.set(key, value, writer=self.uid)
        self.set_feedback_message(f"{key} = {value!r}")
        return NodeStatus.SUCCESS


class CheckBlackboard(ConditionNode):
    """Return SUCCESS if a blackboard key exists and is not None.

    Ports:
        key (input) — blackboard key to check
    """

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        return [
            InputPort("key", "Blackboard key to check"),
        ]

    def tick(self) -> NodeStatus:
        key = self.get_input("key")
        if key is None:
            self.set_feedback_message("port 'key' not set")
            return NodeStatus.FAILURE
        if self._config.blackboard is None or not self._config.blackboard.has(key):
            self.set_feedback_message(f"{key!r} not set")
            return NodeStatus.FAILURE
        value = self._config.blackboard.get(key)
        self.set_feedback_message(f"{key!r} = {value!r}")
        return NodeStatus.SUCCESS
