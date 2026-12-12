"""Parallel control node."""
from __future__ import annotations

from enum import Enum
from typing import List, Optional, Tuple

from bteng.core.node import ControlNode, NodeStatus, TreeNode


# ── ParallelPolicy ────────────────────────────────────────────────────────────

class ParallelPolicy(Enum):
    """Controls when ParallelNode decides to return SUCCESS or FAILURE.

    Each policy fixes *both* thresholds — a policy that only pinned
    success_threshold left failure_threshold at its default of 1, so the first
    child to fail aborted the node no matter what the policy promised.

    REQUIRE_ALL_SUCCESS   — SUCCESS only when every child has succeeded;
                            the first FAILURE aborts.
                            Thresholds: success=n, failure=1.
    REQUIRE_ONE_SUCCESS   — SUCCESS as soon as any single child succeeds.
                            Failing children do NOT abort the node; the others
                            keep running and can still succeed.  FAILURE only
                            once every child has failed.  success_threshold is
                            ignored.  Thresholds: success=1, failure=n.
    REQUIRE_ALL_COMPLETE  — Wait for every child to finish, then decide with
                            success_threshold (<= 0 = all must succeed).
                            Nothing is decided — and no still-running child is
                            halted — before every child has completed.
    """
    REQUIRE_ALL_SUCCESS  = "require_all_success"
    REQUIRE_ONE_SUCCESS  = "require_one_success"
    REQUIRE_ALL_COMPLETE = "require_all_complete"


# ── ParallelNode ──────────────────────────────────────────────────────────────

class ParallelNode(ControlNode):
    """Tick the unfinished children left-to-right; stop once the outcome is decided.

    The thresholds are checked after every child, as in BehaviorTree.CPP's
    ParallelNode: SUCCESS once success_threshold children have succeeded,
    FAILURE once failure_threshold have failed or once too few are left that
    could still succeed.  The children after the deciding one are not ticked,
    and any still RUNNING are halted.  REQUIRE_ALL_COMPLETE is the exception:
    it ticks every child and decides only when all have finished.

    Args:
        success_threshold:
            How many children must succeed for overall SUCCESS.
            Any value <= 0 (the default is -1) means *all children*, recomputed
            each tick from the live child count, so dynamic INSERT/REMOVE is
            safe.  A value larger than the child count is clamped down to it.
            Ignored when policy=REQUIRE_ONE_SUCCESS.
            Also readable from the ``success_count`` input port (the
            BehaviorTree.CPP name), re-read every tick: in XML
            ``<Parallel success_count="{max_ok}"/>``, or programmatically
            ``NodeConfig(input_ports={"success_count": "max_ok"})``.
        failure_threshold:
            How many children must fail for overall FAILURE. Default = 1.
            Clamped into [1, child count].  Readable from the
            ``failure_count`` input port the same way.
        policy:
            ParallelPolicy enum controlling result computation.  When provided
            it determines BOTH thresholds; see ParallelPolicy.

    Both thresholds are clamped to the live child count.  Without that clamp a
    threshold larger than the number of children could never be met, and since
    tick() does not re-tick a child that already reached SUCCESS/FAILURE the
    node stayed RUNNING forever with nothing left to run.  For the same reason
    the node decides (SUCCESS if the success threshold was met, else FAILURE)
    as soon as every child has completed.

    Skipped children (a precondition said SKIPPED) are passed over: they are
    left out of the child count before both thresholds are applied, and they
    are re-ticked every tick, like RUNNING ones, so a child whose ``_skipIf``
    turns false joins in.  If every child is skipped the node returns SKIPPED.

    With no children the node returns SUCCESS: "all children succeeded" is
    vacuously true, which is the documented meaning of the default threshold,
    and it matches SequenceNode([]) → SUCCESS.  (FallbackNode([]) → FAILURE
    because there its default is "some child must succeed".)
    """

    def __init__(
        self,
        name:               str                         = "Parallel",
        children:           Optional[List[TreeNode]]   = None,
        config=None,
        success_threshold:  int                         = -1,
        failure_threshold:  int                         = 1,
        policy:             Optional[ParallelPolicy]   = None,
    ) -> None:
        super().__init__(name, children or [], config)
        self._policy                = policy
        self._failure_threshold     = failure_threshold
        # Store the raw threshold; -1 means "use all children" (resolved lazily in tick()).
        # This avoids stale threshold when children are added/removed after construction.
        self._raw_success_threshold = success_threshold

    def _raw_threshold_from_port(self) -> int:
        """Resolve the success_count input port, falling back to the ctor value.

        success_count is a declared input port, so it may be remapped to a
        blackboard key via NodeConfig(input_ports=...).  Reading it here is what
        makes that mapping take effect; previously the port was decorative and
        only the constructor argument counted.  XML reaches this path too:
        parser._control_kwargs leaves a {ref} out of the constructor kwargs so
        that _build_config can bind it as a port instead.
        """
        raw = self.get_input("success_count", self._raw_success_threshold)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return self._raw_success_threshold

    def _effective_thresholds(self, n: Optional[int] = None) -> Tuple[int, int]:
        """Return (success_threshold, failure_threshold) for *n* children.

        *n* defaults to the live child count; tick() passes the number of
        children that were not skipped.  Both thresholds are clamped to it; an
        unreachable threshold is what used to livelock the node.
        """
        if n is None:
            n = len(self._children)
        return self._thresholds_for(
            n, self._raw_threshold_from_port(), self._failure_from_port())

    def _thresholds_for(self, n: int, raw_success: int,
                        raw_failure: int) -> Tuple[int, int]:
        """_effective_thresholds() with the port values already read."""
        if n == 0:
            return 0, 0

        if self._policy is ParallelPolicy.REQUIRE_ONE_SUCCESS:
            # One success wins; only an all-failure outcome loses.
            return 1, n
        if self._policy is ParallelPolicy.REQUIRE_ALL_SUCCESS:
            return n, 1
        if self._policy is ParallelPolicy.REQUIRE_ALL_COMPLETE:
            success = n if raw_success <= 0 else min(raw_success, n)
            # Never abort early: tick() gates this policy on completion anyway.
            return success, n

        success = n if raw_success <= 0 else min(raw_success, n)  # <= 0 means "all children"
        failure = min(max(raw_failure, 1), n)  # 0/negative fails instantly
        return success, failure

    def _failure_from_port(self) -> int:
        """failure_threshold from the blackboard, else the constructor value."""
        raw = self.get_input("failure_count", self._failure_threshold)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return self._failure_threshold

    # Kept for backward compatibility with anything that introspected it.
    def _effective_success_threshold(self) -> int:
        return self._effective_thresholds()[0]

    def tick(self) -> NodeStatus:
        n = len(self._children)
        if n == 0:
            # Vacuous: "all zero children succeeded".  Returning RUNNING here
            # (what REQUIRE_ONE_SUCCESS used to do) can never be escaped.
            return NodeStatus.SUCCESS

        # Children that completed on an earlier tick are not re-ticked, but
        # they count from the start: the outcome can be decided before the
        # loop reaches them.
        success_count = sum(c.status == NodeStatus.SUCCESS for c in self._children)
        failure_count = sum(c.status == NodeStatus.FAILURE for c in self._children)
        skipped_count = 0
        early_exit = self._policy is not ParallelPolicy.REQUIRE_ALL_COMPLETE
        # Read the ports once per tick, not once per child.
        raw_success = self._raw_threshold_from_port()
        raw_failure = self._failure_from_port()

        for child in self._children:
            if child.status not in (NodeStatus.SUCCESS, NodeStatus.FAILURE):
                child_status = child.execute_tick()
                if child_status == NodeStatus.SUCCESS:
                    success_count += 1
                elif child_status == NodeStatus.FAILURE:
                    failure_count += 1
                elif child_status == NodeStatus.SKIPPED:
                    skipped_count += 1

            if not early_exit:
                continue
            # Decide after every child, as BehaviorTree.CPP does: once the
            # outcome is fixed, the children after this one are not ticked.
            # Children not reached yet count as active, so `active` can only
            # shrink by the end of the loop; each threshold is monotone in it,
            # so a decision taken here is the one the full count would take.
            active = len(self._children) - skipped_count
            if active == 0:
                continue
            success_threshold, failure_threshold = self._thresholds_for(
                active, raw_success, raw_failure)
            if success_count >= success_threshold:
                return self._finish(True)
            if failure_count >= failure_threshold:
                return self._finish(False)
            if active - failure_count < success_threshold:
                # Too few children left that could still succeed.
                return self._finish(False)

        # Skipped children take no part: count only the ones that are active.
        n = len(self._children) - skipped_count
        if n == 0:
            return self._finish_with(NodeStatus.SKIPPED)
        success_threshold, failure_threshold = self._thresholds_for(
            n, raw_success, raw_failure)
        completed = success_count + failure_count

        if not early_exit:
            # REQUIRE_ALL_COMPLETE: "wait for every child to finish" — no early
            # exit in either direction, so a still-running child is never
            # halted mid-flight.
            if completed < n:
                return NodeStatus.RUNNING
            return self._finish(success_count >= success_threshold)

        if completed >= n:
            # Every child is terminal and neither threshold fired.  Nothing will
            # ever change (completed children are not re-ticked), so decide now
            # instead of hanging: the success threshold was not reached.
            return self._finish(False)

        return NodeStatus.RUNNING

    def _finish(self, succeeded: bool) -> NodeStatus:
        return self._finish_with(NodeStatus.SUCCESS if succeeded else NodeStatus.FAILURE)

    def _finish_with(self, result: NodeStatus) -> NodeStatus:
        self._halt_running_children()
        self._reset_children_status()
        return result

    def halt(self) -> None:
        was_running = self._status == NodeStatus.RUNNING
        if was_running:
            self._on_halt()
            # This override does not call super().halt(), so the inspector
            # notification has to happen here too or a halted Parallel stays in
            # running_nodes() forever.
            self._notify_halt()
        from bteng.core.node import _finish_halt
        error = None
        try:
            self._halt_running_children()
        except Exception as exc:  # noqa: BLE001 - re-raised by _finish_halt
            error = exc
        self._reset_children_status()
        _finish_halt(self, was_running, error)

    def _halt_running_children(self) -> None:
        from bteng.core.node import halt_all
        halt_all([c for c in self._children if c.status == NodeStatus.RUNNING])

    def _reset_children_status(self) -> None:
        """Reset completed (non-RUNNING) children — and their subtrees — to IDLE.

        This used to call ``child._on_reset()`` on the child only, despite the
        comment claiming reset_node().  Nodes that keep activation state outside
        ``_status`` and only clear it in ``_on_halt()`` (RateController's
        _last_tick/_last_status, Timeout's _start_time) therefore came back
        stale on the next activation: RateController replayed its previous
        status without ticking its child at all.  Descendants were missed too,
        so a SequenceNode grandchild kept its _current_idx.
        """
        for child in self._children:
            if child.status in (NodeStatus.RUNNING, NodeStatus.IDLE):
                continue
            self._reset_subtree(child)

    @staticmethod
    def _reset_subtree(node: TreeNode) -> None:
        """TreeNode.reset_node(), but with _on_halt() gated on RUNNING.

        reset_node() calls _on_halt() unconditionally, so using it verbatim
        would deliver on_halted() to every StatefulActionNode in the subtree
        that finished SUCCESS — an event StatefulActionNode documents as
        "called when the node is externally halted (was RUNNING)", and which a
        ROS action node implements as "cancel the goal".  Cancelling a goal
        that already succeeded is worse than the stale state we are clearing,
        so _on_halt() fires only for nodes that really are RUNNING (the callers
        run _halt_running_children() first, so normally none are).
        """
        if node.status is NodeStatus.RUNNING:
            node._on_halt()
        node._on_reset()
        node._status           = NodeStatus.IDLE
        node._feedback_message = ""
        for grandchild in node.get_children():
            ParallelNode._reset_subtree(grandchild)

    @classmethod
    def provided_ports(cls):
        from bteng.core.node import InputPort
        # The default must be declared here, not only as a constructor argument:
        # validate_node() treats a defaultless input port as required, so without
        # it ParallelNode("p", children=[...]) — and a bare <Parallel> in XML —
        # were rejected at set_tree() even though -1 ("all children") is the
        # documented default.
        # failure_threshold must be declared for the same reason, plus one more:
        # validate_node() rejects a mapping to an undeclared port, so leaving it
        # out made failure_threshold="{key}" a validation error even though the
        # parser binds it and _failure_from_port() reads it every tick.
        # The declared defaults mirror the constructor's; get_input() resolves
        # against the fallback passed at the call site, so declaring them here
        # changes validation only, never the value a tick sees.
        # Port names are BehaviorTree.CPP's (success_count / failure_count);
        # the constructor keeps the Python names (success_threshold /
        # failure_threshold).
        return [
            InputPort("success_count",
                      "Min successes for overall SUCCESS (<=0 = all children)",
                      default=-1),
            InputPort("failure_count",
                      "Min failures for overall FAILURE (clamped to >=1)",
                      default=1),
        ]
