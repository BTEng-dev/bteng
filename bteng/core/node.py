"""Core node abstractions for BTEng."""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Union

if TYPE_CHECKING:
    from bteng.blackboard.blackboard import Blackboard
    from bteng.logging.tracer import ExecutionTracer
    from bteng.introspection.inspector import Inspector

# ── Type alias ────────────────────────────────────────────────────────────────

NodeID = str  # unique node identity; matches C++ NodeID (uint64_t) semantically


# ── Enums ─────────────────────────────────────────────────────────────────────

class NodeStatus(Enum):
    IDLE    = "IDLE"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    SKIPPED = "SKIPPED"   # a precondition stopped the node; see PreCond


class PreCond(Enum):
    """The four preconditions, in the order they are checked.

    The value is the XML attribute name (BehaviorTree.CPP spelling).
    FAILURE_IF, SUCCESS_IF and SKIP_IF are checked only when the node is not
    RUNNING; WHILE is checked on every tick.
    """
    FAILURE_IF = "_failureIf"
    SUCCESS_IF = "_successIf"
    SKIP_IF    = "_skipIf"
    WHILE      = "_while"


class PreconditionError(RuntimeError):
    """A precondition could not be evaluated (missing key, type error, ...)."""


class PostCond(Enum):
    """The four postconditions.  The value is the XML attribute name.

    ON_SUCCESS / ON_FAILURE run when the node's result for a tick is SUCCESS /
    FAILURE, then POST runs for either.  ON_HALTED runs when a RUNNING node is
    halted.  Nothing runs for RUNNING or SKIPPED.
    """
    ON_SUCCESS = "_onSuccess"
    ON_FAILURE = "_onFailure"
    POST       = "_post"
    ON_HALTED  = "_onHalted"


class PostconditionError(RuntimeError):
    """A postcondition script failed when it ran (missing key, type error, ...).

    ``node`` is the node's name, ``attr`` the attribute (``"_onSuccess"``, ...)
    and ``key`` the blackboard key the failing statement assigns to (empty for
    a callable postcondition).
    """

    def __init__(self, message: str, node: str = "", attr: str = "", key: str = "") -> None:
        super().__init__(message)
        self.node = node
        self.attr = attr
        self.key = key


# A precondition predicate receives the node and returns truthy/falsy.
Predicate = Callable[["TreeNode"], Any]
# A postcondition action receives the node; its return value is ignored.
PostAction = Callable[["TreeNode"], Any]


class NodeType(Enum):
    ACTION            = "action"
    CONDITION         = "condition"
    CONTROL           = "control"
    DECORATOR         = "decorator"
    SEQUENCE          = "sequence"
    FALLBACK          = "fallback"
    PARALLEL          = "parallel"
    REACTIVE_SEQUENCE = "reactive_sequence"
    REACTIVE_FALLBACK = "reactive_fallback"
    SUBTREE           = "subtree"


class PortDirection(Enum):
    INPUT  = "input"
    OUTPUT = "output"
    INOUT  = "inout"   # bidirectional — node both reads and writes


class ExecutionMode(Enum):
    """Execution contract mode declared in NodeContract."""
    SYNCHRONOUS  = "synchronous"
    ASYNCHRONOUS = "asynchronous"


# ── Port declarations ──────────────────────────────────────────────────────────

@dataclass
class PortDefinition:
    name:        str
    direction:   PortDirection
    description: str = ""
    default:     Any = None
    type_hint:   Optional[type] = None  # optional Python type annotation
    #: None (the default) keeps the classic rule: an input port without a
    #: default is required.  False marks it optional even without a default —
    #: for synonym pairs such as Sleep's msec/duration, where a seeded default
    #: would make "both given" undetectable.  See TreeNode.port_alternatives().
    required:    Optional[bool] = None

    def is_required(self) -> bool:
        if self.required is not None:
            return self.required and self.is_input()
        return self.is_input() and self.default is None

    def is_input(self) -> bool:
        return self.direction in (PortDirection.INPUT, PortDirection.INOUT)

    def is_output(self) -> bool:
        return self.direction in (PortDirection.OUTPUT, PortDirection.INOUT)


def InputPort(
    name: str,
    description: str = "",
    default: Any = None,
    type_hint: Optional[type] = None,
    required: Optional[bool] = None,
) -> PortDefinition:
    return PortDefinition(
        name=name, direction=PortDirection.INPUT,
        description=description, default=default, type_hint=type_hint,
        required=required,
    )


def OutputPort(
    name: str,
    description: str = "",
    type_hint: Optional[type] = None,
) -> PortDefinition:
    return PortDefinition(
        name=name, direction=PortDirection.OUTPUT,
        description=description, type_hint=type_hint,
    )


def BidirectionalPort(
    name: str,
    description: str = "",
    type_hint: Optional[type] = None,
) -> PortDefinition:
    """Port that is both read and written by the node (INOUT)."""
    return PortDefinition(
        name=name, direction=PortDirection.INOUT,
        description=description, type_hint=type_hint,
    )


# ── NodeContract ──────────────────────────────────────────────────────────────

@dataclass
class NodeContract:
    """Declarative metadata describing how a node behaves.

    Used by the engine for validation, safe composition, and the
    explainability layer.  Override contract() in your node to populate.
    """
    node_id:              str = ""
    exec_mode:            ExecutionMode = ExecutionMode.SYNCHRONOUS
    expected_max_duration: Optional[float] = None  # seconds; None = unbounded
    possible_failures:    List[str] = field(default_factory=list)
    description:          str = ""


# ── NodeConfig ────────────────────────────────────────────────────────────────

@dataclass
class NodeConfig:
    """Everything a node needs to know at construction time."""
    blackboard:   Optional["Blackboard"] = None
    input_ports:  Dict[str, str] = field(default_factory=dict)   # port → bb_key
    output_ports: Dict[str, str] = field(default_factory=dict)   # port → bb_key
    params:       Dict[str, Any] = field(default_factory=dict)   # port → static value
    node_id:      int = 0          # numeric ID assigned by TreeBuilder/XMLParser
    preconditions: Dict[PreCond, Predicate] = field(default_factory=dict)
    postconditions: Dict[PostCond, PostAction] = field(default_factory=dict)


# ── TreeNode ──────────────────────────────────────────────────────────────────

class TreeNode(ABC):
    """Base class for all BT nodes."""

    node_type: NodeType = NodeType.ACTION

    def __init__(self, name: str, config: Optional[NodeConfig] = None) -> None:
        self.name  = name
        self.uid:  NodeID = uuid.uuid4().hex  # 128-bit hex; full entropy avoids collisions in large trees
        self._config:   NodeConfig   = config or NodeConfig()
        self._status:   NodeStatus   = NodeStatus.IDLE
        self._tracer:   Optional["ExecutionTracer"] = None
        self._inspector: Optional["Inspector"]      = None

        # ── Timing metrics (matches C++ Node::tickCount / lastTickDuration) ──
        self._tick_count:         int   = 0
        self._last_tick_duration: float = 0.0   # seconds
        self._last_tick_time:     float = 0.0   # time.monotonic() timestamp
        self._feedback_message:   str   = ""

    # ── Public execution interface ────────────────────────────────────────────

    def execute_tick(self) -> NodeStatus:
        """Primary tick entry point. Checks preconditions, records timing, delegates to tick().

        Preconditions (see set_precondition) are checked first; when one decides
        the result, tick() is not called at all.  Postconditions (see
        set_postcondition) run once the result is decided — including a result
        a precondition decided — and before it is returned to the parent.

        Raises TypeError if tick() did not return one of RUNNING / SUCCESS /
        FAILURE (control nodes and decorators may also return SKIPPED, to pass
        up a skipped child).  A missing return path yields None, and control
        nodes read that as "not RUNNING, not FAILURE" — i.e. they walk straight
        past the node and the tree reports SUCCESS. Failing at the offending
        node beats a wrong result three levels up: that silent path is what hid
        a first-tick bug in bteng-ros2's RosActionNode for a whole release.

        NodeStatus.IDLE is rejected for the same reason: it is a *resting*
        state, not a tick result, and every control node misreads it exactly
        like None (a Sequence advances, a Fallback advances, a Parallel never
        completes, a decorator propagates it upward).

        A leaf returning SKIPPED is rejected too: only a precondition skips a
        node.  A leaf that wants to opt out should be given ``_skipIf``.
        """
        t0 = time.monotonic()
        prev = self._status
        decided = self._check_preconditions() if self._config.preconditions else None
        if decided is not None:
            new_status = decided
        else:
            new_status = self.tick()
            if new_status not in self._allowed_results():
                raise TypeError(
                    f"{type(self).__name__}.tick() returned {new_status!r}, expected NodeStatus"
                )
        self._status = new_status
        if self._config.postconditions and new_status in _POST_ORDER:
            for cond in _POST_ORDER[new_status]:
                self._run_postcondition(cond)

        # Update per-node metrics
        self._last_tick_duration = time.monotonic() - t0
        self._last_tick_time     = t0
        self._tick_count        += 1

        if self._tracer is not None and prev != new_status:
            self._tracer.log_transition(self, prev, new_status)

        if self._inspector is not None:
            self._inspector.on_node_tick(
                self.uid, self.name, self.node_type,
                prev, new_status, self._last_tick_duration,
                t0,
                self._feedback_message,
            )
            if decided is not None:
                event = {
                    NodeStatus.SKIPPED: "skipped",
                    NodeStatus.SUCCESS: "succeeded",
                    NodeStatus.FAILURE: "failed",
                }[decided]
                self._inspector.add_explanation(
                    self.uid, self.name, event, self._feedback_message,
                )

        return new_status

    _TICK_RESULTS = (NodeStatus.RUNNING, NodeStatus.SUCCESS, NodeStatus.FAILURE)
    _COMPOSITE_RESULTS = _TICK_RESULTS + (NodeStatus.SKIPPED,)

    def _allowed_results(self) -> tuple:
        if isinstance(self, (ControlNode, DecoratorNode)):
            return self._COMPOSITE_RESULTS
        return self._TICK_RESULTS

    # ── Preconditions ────────────────────────────────────────────────────────

    def set_precondition(
        self, cond: PreCond, predicate: Union[str, Predicate, None],
    ) -> None:
        """Attach (or, with None, remove) a precondition.

        *predicate* is either an expression string, compiled now so a bad one
        fails here rather than on a tick (see bteng.core.expression), or a
        callable that receives this node and returns a truthy value::

            node.set_precondition(PreCond.SKIP_IF, "battery < 20")
            node.set_precondition(PreCond.WHILE, lambda n: n.blackboard.get("armed"))
        """
        if not isinstance(cond, PreCond):
            raise TypeError(f"expected a PreCond, got {cond!r}")
        if predicate is None:
            self._config.preconditions.pop(cond, None)
            return
        if isinstance(predicate, str):
            from bteng.core.expression import compile_expression
            predicate = compile_expression(predicate)
        elif not callable(predicate):
            raise TypeError(
                f"precondition must be an expression string or a callable, got {predicate!r}"
            )
        self._config.preconditions[cond] = predicate

    @property
    def preconditions(self) -> Dict[PreCond, Predicate]:
        """The attached preconditions (a copy)."""
        return dict(self._config.preconditions)

    def _check_preconditions(self) -> Optional[NodeStatus]:
        """Return the status a precondition decides, or None to tick normally.

        Order: FAILURE_IF, SUCCESS_IF, SKIP_IF (only when not RUNNING), then
        WHILE (every tick).  WHILE turning false on a RUNNING node halts it
        before reporting SKIPPED.
        """
        pre = self._config.preconditions
        running = self._status == NodeStatus.RUNNING
        if not running:
            for cond, result in (
                (PreCond.FAILURE_IF, NodeStatus.FAILURE),
                (PreCond.SUCCESS_IF, NodeStatus.SUCCESS),
                (PreCond.SKIP_IF,    NodeStatus.SKIPPED),
            ):
                fn = pre.get(cond)
                if fn is not None and self._eval_precondition(cond, fn):
                    self.set_feedback_message(f"{cond.value}: {_describe(fn)} was true")
                    return result
        fn = pre.get(PreCond.WHILE)
        if fn is not None and not self._eval_precondition(PreCond.WHILE, fn):
            if running:
                self.halt()
            self.set_feedback_message(f"{PreCond.WHILE.value}: {_describe(fn)} was false")
            return NodeStatus.SKIPPED
        return None

    def _eval_precondition(self, cond: PreCond, fn: Predicate) -> bool:
        try:
            return bool(fn(self))
        except Exception as exc:
            raise PreconditionError(
                f"{type(self).__name__} {self.name!r}: {cond.value}="
                f"{_describe(fn)!r} failed: {exc}"
            ) from exc

    # ── Postconditions ───────────────────────────────────────────────────────

    def set_postcondition(
        self, cond: PostCond, script: Union[str, PostAction, None],
    ) -> None:
        """Attach (or, with None, remove) a postcondition.

        *script* is either a script string, compiled now so a bad one fails
        here rather than on a tick (see bteng.core.expression.compile_script),
        or a callable that receives this node::

            node.set_postcondition(PostCond.ON_SUCCESS, "done := true; tries = 0")
            node.set_postcondition(PostCond.ON_HALTED, lambda n: log("halted"))

        A script string raises ExpressionError when it does not compile.  When
        it runs, a failing statement (``=`` on a missing key, ``'a' - 1``, ...)
        raises PostconditionError.
        """
        if not isinstance(cond, PostCond):
            raise TypeError(f"expected a PostCond, got {cond!r}")
        if script is None:
            self._config.postconditions.pop(cond, None)
            return
        if isinstance(script, str):
            from bteng.core.expression import compile_script
            script = compile_script(script)
        elif not callable(script):
            raise TypeError(
                f"postcondition must be a script string or a callable, got {script!r}"
            )
        self._config.postconditions[cond] = script

    @property
    def postconditions(self) -> Dict[PostCond, PostAction]:
        """The attached postconditions (a copy)."""
        return dict(self._config.postconditions)

    def _run_postcondition(self, cond: PostCond) -> None:
        fn = self._config.postconditions.get(cond)
        if fn is None:
            return
        try:
            fn(self)
        except Exception as exc:
            key = getattr(exc, "key", "") or ""
            where = f" (key {key!r})" if key else ""
            raise PostconditionError(
                f"{type(self).__name__} {self.name!r}: {cond.value}="
                f"{_describe(fn)!r} failed{where}: {exc}",
                node=self.name, attr=cond.value, key=key,
            ) from exc

    def _post_halt(self, was_running: bool) -> None:
        """Run ``_onHalted`` after a halt.  Call last from every halt() override.

        Only fires when the node *was* RUNNING (pass the status from before the
        halt), and after the node's children have been halted — the same order
        as BehaviorTree.CPP's haltNode().
        """
        if was_running and PostCond.ON_HALTED in self._config.postconditions:
            self._run_postcondition(PostCond.ON_HALTED)

    @abstractmethod
    def tick(self) -> NodeStatus:
        """Core node logic. Control nodes call child.execute_tick() from here."""

    def halt(self) -> None:
        """Stop this node. Resets status to IDLE."""
        was_running = self._status == NodeStatus.RUNNING
        if was_running:
            self._on_halt()
            self._notify_halt()
        self._status = NodeStatus.IDLE
        self._post_halt(was_running)

    def _notify_halt(self, reason: str = "halted") -> None:
        """Tell the inspector this node stopped running outside of a tick.

        A halt is not a tick, so on_node_tick() never fires for it: without
        this, a node halted by a Timeout or a reactive sibling stays in
        Inspector.running_nodes()/active_path() forever and live views show a
        stale active node.  Call from every halt() override, only when the node
        was actually RUNNING.  An override must also end with
        ``self._post_halt(was_running)`` so ``_onHalted`` fires.
        """
        if self._inspector is not None:
            self._inspector.on_node_halt(self.uid, self.name, reason)

    def reset_node(self) -> None:
        """Unconditionally reset this node and all descendants to IDLE.

        Unlike halt(), this does not check current status.  Used to restart
        a whole subtree from scratch (e.g., after replay reset).
        """
        self._on_halt()
        self._on_reset()
        self._status            = NodeStatus.IDLE
        self._feedback_message  = ""
        for child in self.get_children():
            child.reset_node()

    # ── Overridable hooks ────────────────────────────────────────────────────

    def _on_halt(self) -> None:
        """Called when a RUNNING node is halted. Override for cleanup."""

    def _on_reset(self) -> None:
        """Called by reset_node() after _on_halt(). Restore to initial state."""

    # ── One-time lifecycle hooks ──────────────────────────────────────────────

    def setup(self) -> None:
        """One-time resource initialisation. Called once before the first tick.

        Override to open sockets, subscribe to ROS topics, allocate thread
        pools, etc.  Guaranteed to run after all injections (inspector,
        tracer, blackboard) are in place.  Pair with shutdown().
        """

    def shutdown(self) -> None:
        """Release resources acquired in setup(). Called when executor stops."""

    # ── Interface contract ────────────────────────────────────────────────────

    def contract(self) -> NodeContract:
        """Return the declarative metadata for this node type.

        Override in concrete nodes to describe execution mode, expected
        duration, and possible failure reasons.
        """
        return NodeContract(node_id=type(self).__name__)

    # ── Tree traversal ────────────────────────────────────────────────────────

    def get_children(self) -> List["TreeNode"]:
        return []

    def tip(self) -> Optional["TreeNode"]:
        """Return the deepest RUNNING node, or None if nothing is RUNNING.

        Walks the active branch to its leaf.  Useful for answering
        "what is this tree doing right now?" without a full traversal.
        Once the tree has settled on SUCCESS or FAILURE there is no active
        branch left, so tip() is None — it is not a "last node that ran"
        accessor.
        """
        return None

    # ── Blackboard port access ────────────────────────────────────────────────

    def get_input(self, port_name: str, default: Any = None) -> Any:
        """Read a value from an input port.

        Resolution order:
          1. Blackboard key reference ({key} syntax via input_ports mapping)
          2. Static literal value (params dict)
          3. default
        """
        bb_key = self._config.input_ports.get(port_name)
        if bb_key is not None and self._config.blackboard is not None:
            return self._config.blackboard.get(bb_key, default)
        return self._config.params.get(port_name, default)

    def set_output(self, port_name: str, value: Any) -> bool:
        """Write a value to an output port. Returns False if no mapping exists."""
        bb_key = self._config.output_ports.get(port_name)
        if bb_key is not None and self._config.blackboard is not None:
            self._config.blackboard.set(bb_key, value, writer=self.uid)
            return True
        return False

    # ── Failure explainability ────────────────────────────────────────────────

    def set_feedback_message(self, message: str) -> None:
        """Set a human-readable status message visible in logs and inspector.

        Call from tick() for any status — RUNNING, SUCCESS, or FAILURE — to
        explain what the node is currently doing or why it succeeded/failed.
        """
        self._feedback_message = message

    def set_failure_reason(self, reason: str) -> None:
        """Alias for set_feedback_message(). Kept for backward compatibility."""
        self._feedback_message = reason

    @property
    def feedback_message(self) -> str:
        return self._feedback_message

    @property
    def failure_reason(self) -> str:
        """Alias for feedback_message. Kept for backward compatibility."""
        return self._feedback_message

    # ── Port declarations (class-level) ──────────────────────────────────────

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        """Declare what ports this node reads/writes.

        Used by NodeFactory manifests, XML validators, and IDE tooling.
        """
        return []

    @classmethod
    def port_alternatives(cls) -> List[tuple]:
        """Groups of input ports of which exactly one must be given.

        For synonyms such as SetBlackboard's ``output_key`` / ``key``: declare
        both with ``required=False`` and return ``[("output_key", "key")]``.
        validate_node() then reports neither-given and both-given.
        """
        return []

    # ── Properties ───────────────────────────────────────────────────────────

    @property
    def status(self) -> NodeStatus:
        return self._status

    @property
    def is_running(self) -> bool:
        return self._status == NodeStatus.RUNNING

    @property
    def config(self) -> NodeConfig:
        return self._config

    @property
    def blackboard(self) -> Optional["Blackboard"]:
        return self._config.blackboard

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def last_tick_duration(self) -> float:
        """Wall-clock duration of the most recent execute_tick() call (seconds)."""
        return self._last_tick_duration

    @property
    def last_tick_time(self) -> float:
        """time.monotonic() timestamp of the most recent execute_tick() call."""
        return self._last_tick_time

    # ── __repr__ ─────────────────────────────────────────────────────────────

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r}, status={self._status.value})"


# Which postconditions run for a tick result, in order.
_POST_ORDER = {
    NodeStatus.SUCCESS: (PostCond.ON_SUCCESS, PostCond.POST),
    NodeStatus.FAILURE: (PostCond.ON_FAILURE, PostCond.POST),
}


def _describe(fn: Predicate) -> str:
    """Human-readable form of a predicate: its source text, else its name."""
    source = getattr(fn, "source", None)
    if isinstance(source, str):
        return source
    return getattr(fn, "__name__", repr(fn))


def halt_all(nodes) -> None:
    """Halt every node in *nodes*, even if one of them raises; then re-raise.

    Halting is cleanup.  An ``_onHalted`` script that fails on one child must
    not leave its siblings RUNNING, so every node is halted first and the
    first error is raised afterwards — reported, never swallowed.
    """
    first: Optional[BaseException] = None
    for node in nodes:
        try:
            node.halt()
        except Exception as exc:  # noqa: BLE001 - re-raised below
            if first is None:
                first = exc
    if first is not None:
        raise first


def _finish_halt(node: "TreeNode", was_running: bool, error: Optional[BaseException]) -> None:
    """Reset *node* to IDLE and run its ``_onHalted``, even after a child's halt failed."""
    node._status = NodeStatus.IDLE
    try:
        node._post_halt(was_running)
    except Exception as exc:  # noqa: BLE001 - re-raised below
        error = error or exc
    if error is not None:
        raise error


# ── Intermediate base classes ─────────────────────────────────────────────────

class ControlNode(TreeNode):
    """Node with multiple children."""

    node_type = NodeType.CONTROL

    def __init__(
        self,
        name: str,
        children: List[TreeNode],
        config: Optional[NodeConfig] = None,
    ) -> None:
        super().__init__(name, config)
        self._children: List[TreeNode] = list(children)

    def halt(self) -> None:
        was_running = self._status == NodeStatus.RUNNING
        if was_running:
            self._on_halt()
            self._notify_halt()
        error: Optional[BaseException] = None
        try:
            self._halt_children()
        except Exception as exc:  # noqa: BLE001 - re-raised by _finish_halt
            error = exc
        _finish_halt(self, was_running, error)

    def _halt_children(self) -> None:
        halt_all(self._children)

    def get_children(self) -> List[TreeNode]:
        return self._children

    def _all_children_skipped(self) -> bool:
        """True when there is at least one child and every child is SKIPPED.

        Read from the children's own statuses, so it covers children ticked in
        earlier ticks of the same activation too.  A control node that would
        otherwise report its "ran out of children" result returns SKIPPED
        instead when this holds.
        """
        return bool(self._children) and all(
            c.status is NodeStatus.SKIPPED for c in self._children
        )

    def tip(self) -> Optional[TreeNode]:
        """Return the deepest RUNNING node in this subtree, else None.

        Only RUNNING nodes are reported; after the branch settles on SUCCESS or
        FAILURE this returns None.  For a Parallel (which can have several
        RUNNING branches at once) only the first RUNNING child's tip is
        reported — use Inspector.running_nodes() to see all of them.
        """
        for child in self._children:
            t = child.tip()
            if t is not None:
                return t
        return self if self._status == NodeStatus.RUNNING else None


class DecoratorNode(TreeNode):
    """Node with exactly one child."""

    node_type = NodeType.DECORATOR

    def __init__(
        self,
        name: str,
        child: TreeNode,
        config: Optional[NodeConfig] = None,
    ) -> None:
        super().__init__(name, config)
        self._child: TreeNode = child

    def halt(self) -> None:
        was_running = self._status == NodeStatus.RUNNING
        if was_running:
            self._on_halt()
            self._notify_halt()
        error: Optional[BaseException] = None
        try:
            self._child.halt()
        except Exception as exc:  # noqa: BLE001 - re-raised by _finish_halt
            error = exc
        _finish_halt(self, was_running, error)

    def get_children(self) -> List[TreeNode]:
        """Return the single child, freshly wrapped.

        Built on every call on purpose: TreeBuilder and Tree's runtime
        modifications both reassign ``_child`` after construction, and a cached
        list silently kept the *old* child — hiding the whole real subtree from
        validate_tree, setup()/shutdown(), tracer/inspector injection,
        find_node*, visit(), reset_node() and ascii_tree() while the decorator
        happily ticked the new one.  The list is a copy; mutating it does not
        change the tree.
        """
        return [self._child]

    def tip(self) -> Optional[TreeNode]:
        """Return the deepest RUNNING node in this subtree, else None.

        Only RUNNING nodes are reported; after the branch settles on SUCCESS or
        FAILURE this returns None.
        """
        t = self._child.tip()
        if t is not None:
            return t
        return self if self._status == NodeStatus.RUNNING else None


class LeafNode(TreeNode):
    """Node with no children (actions, conditions)."""

    def get_children(self) -> List[TreeNode]:
        return []

    def tip(self) -> Optional[TreeNode]:
        """Return self while RUNNING, else None (a settled leaf has no tip)."""
        return self if self._status == NodeStatus.RUNNING else None
