"""XML tree parser for BTEng.

The format is BehaviorTree.CPP v4's, with a ``BTEng_format`` version on the
root and a few BTEng extras (``RateController``, ``<Node type>``)::

    <root BTEng_format="1.0" main_tree_to_execute="main_tree">
      <BehaviorTree ID="main_tree">
        <Sequence name="root">
          <Condition ID="IsReady"/>
          <Action ID="Move" target="{goal}"/>
          <Timeout duration="2500">              <!-- milliseconds -->
            <Action ID="Settle"/>
          </Timeout>
          <SubTree ID="pick" target="{goal}" _autoremap="true"/>
        </Sequence>
      </BehaviorTree>

      <BehaviorTree ID="pick">
        <Sequence name="pick_seq">
          <Action ID="Grasp" target="{target}"/>
        </Sequence>
      </BehaviorTree>

      <!-- Optional: explicit port declarations -->
      <TreeNodesModel>
        <Action ID="Move">
          <input_port name="target"/>
        </Action>
      </TreeNodesModel>
    </root>

The pre-1.0 dialect (``<BTEng>`` root, ``<Tree>``, ``<Retry>``,
``Timeout duration`` in seconds) is rejected with an error that says what to
change, rather than guessed at: the same ``duration="2.5"`` means seconds in
the old dialect and milliseconds in this one.

Port remapping:
  - ``attr="{key}"``  → blackboard lookup / write of *key*
  - ``attr="value"``  → static parameter

Preconditions and postconditions (any element, BehaviorTree.CPP spelling):
  - ``_failureIf="expr"``, ``_successIf="expr"``, ``_skipIf="expr"``,
    ``_while="expr"`` — see ``bteng.core.expression`` for the language.
  - ``_onSuccess="script"``, ``_onFailure="script"``, ``_post="script"``,
    ``_onHalted="script"`` — assignments such as ``done := true; n += 1``,
    compiled when the tree is loaded.
  - Every other attribute starting with ``_`` is reserved and rejected
    (``_autoremap`` is accepted on ``<SubTree>`` only).

SubTree scoping (BehaviorTree.CPP's rule): a ``<SubTree>`` without a truthy
``_autoremap`` is isolated — its unmapped keys are private to that instance.
``_autoremap="true"`` lets unmapped keys reach the parent, for reads and
writes.  ``attr="{key}"`` on the element connects one key to the parent in
either mode; ``attr="literal"`` sets that key inside the subtree.

Whether ``attr="{key}"`` becomes an *input* or an *output* port is resolved in
this order:

  1. a ``<TreeNodesModel>`` block in the document being parsed
     (``input_port`` / ``output_port`` / ``inout_port``),
  2. a port model seeded on the parser instance before parsing
     (``parser._port_model``),
  3. the registered node's own ``provided_ports()`` declaration, via the
     factory manifest,
  4. input (the historical default for an undeclared attribute).

An ``inout``/``inout_port`` port is registered as *both* an input and an output.

Extensibility:
  - Any tag not recognised as a built-in control/decorator is looked up in
    the NodeFactory registry.  This means new node types need zero parser changes.
  - ``<Node type="Foo" .../>`` is an explicit generic form.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from bteng.blackboard.blackboard import Blackboard
from bteng.core.expression import ExpressionError, compile_expression, compile_script
from bteng.core.node import NodeConfig, PostCond, PreCond, TreeNode
from bteng.factory.factory import NodeFactory

_LOG = logging.getLogger(__name__)

# Document structure.
_ROOT_TAG = "root"
_TREE_TAG = "BehaviorTree"
_LEGACY_ROOT_TAG = "BTEng"
_LEGACY_TREE_TAG = "Tree"
#: ``BTEng_format`` values this parser reads.  Absent means a plain
#: BehaviorTree.CPP document, which is read the same way.
SUPPORTED_BTENG_FORMATS = ("1.0",)

_LEGACY_FORMAT_HELP = (
    "convert it to the current format: <BTEng ...> -> <root BTEng_format=\"1.0\" ...>, "
    "<Tree> -> <BehaviorTree>, <Retry> -> <RetryUntilSuccessful>, "
    "Parallel success_threshold/failure_threshold -> success_count/failure_count, "
    "and Timeout duration is now in MILLISECONDS (2.5 s -> duration=\"2500\")"
)

# Built-in tags.  Each maps to the attributes it accepts (besides ``name``,
# ``ID`` and the ``_`` preconditions).  Anything else is an error: an unknown
# attribute on a built-in used to become a param nobody read, which is how
# <Parallel success_count="1"> silently ran as "all children must succeed".
_CONTROL_TAGS: Dict[str, Tuple[str, ...]] = {
    "Sequence": (), "Fallback": (), "Selector": (),
    "SequenceWithMemory": (), "SequenceStar": (),
    "ReactiveSequence": (), "ReactiveFallback": (), "ReactiveSelector": (),
    "Parallel": ("success_count", "failure_count"),
    "IfThenElse": (), "WhileDoElse": (),
}
_DECORATOR_TAGS: Dict[str, Tuple[str, ...]] = {
    "Inverter": (), "ForceSuccess": (), "ForceFailure": (),
    "RetryUntilSuccessful": ("num_attempts",), "RetryNode": ("num_attempts",),
    "Repeat": ("num_cycles",),
    "KeepRunningUntilFailure": (),
    "RunOnce": ("then_skip",),
    "Timeout": ("duration", "msec"),
    "Delay": ("delay_msec",),
    "RateController": ("hz",),
}
# Control nodes with a fixed number of children: tag → (min, max).
_CONTROL_ARITY: Dict[str, Tuple[int, int]] = {"IfThenElse": (2, 3), "WhileDoElse": (2, 3)}
# XML tag → NodeFactory key, where the Python class name differs.
_FACTORY_KEYS = {"RetryUntilSuccessful": "Retry", "RetryNode": "Retry"}
# Old attribute names, so the error can name the replacement.
_RENAMED_ATTRS = {
    "success_threshold": "success_count",
    "failure_threshold": "failure_count",
    "max_attempts": "num_attempts",
}
_SUBTREE_TAG = "SubTree"
_GENERIC_TAG = "Node"

# Attributes that are XML meta (not node ports/params)
_META_ATTRS = {"name", "ID", "type"}

# Attributes starting with "_" are reserved for pre/postconditions and never
# become ports or params.
_PRECOND_ATTRS = {c.value: c for c in PreCond}
_POSTCOND_ATTRS = {c.value: c for c in PostCond}
_CONDITION_ATTRS = ", ".join([*_PRECOND_ATTRS, *_POSTCOND_ATTRS])
_AUTOREMAP_ATTR = "_autoremap"
# Metadata attributes editors write (Groot2, BTViz): accepted on any element and
# ignored, as BTEng Rust does.  _description is a human note; _uid is an editor id.
_METADATA_ATTRS = {"_description", "_uid"}
# Spellings of _autoremap that mean "true" — the same set BTEng Rust accepts.
# Anything else, including an empty value, means false (an isolated subtree).
_AUTOREMAP_TRUE = frozenset({"1", "true", "TRUE", "True", "yes", "on"})


def _is_reserved(attr: str) -> bool:
    return attr in _META_ATTRS or attr.startswith("_")

_BB_REF_RE = re.compile(r"^\{(\w+)\}$")
# Anything shaped like a blackboard reference, including malformed ones such as
# "{a b}" — used only to produce a helpful error on attributes that must be
# literal.
_BRACE_FORM_RE = re.compile(r"^\s*\{.*\}\s*$", re.DOTALL)

# Port direction tags accepted inside a <TreeNodesModel> node entry.  The bare
# spellings are accepted too, for port models seeded programmatically.
_INPUT_PORT_TAGS = {"input_port", "inout_port", "input", "inout"}
_OUTPUT_PORT_TAGS = {"output_port", "inout_port", "output", "inout"}


def _parse_attr(value: str) -> Tuple[str, bool]:
    """Returns (key_or_value, is_blackboard_ref)."""
    m = _BB_REF_RE.match(value)
    if m:
        return m.group(1), True
    return value, False


def _is_bb_ref(raw: str) -> bool:
    """True for a *well-formed* ``{key}``, which binds as a port.

    Deliberately the strict form: ``{a b}`` is not a key, so it falls through to
    the numeric conversion and is reported as "must be a literal number" rather
    than being bound as a port that could never resolve.
    """
    return bool(_BB_REF_RE.match(raw))


def _reject_bb_ref(tag: str, attr: str, raw: str) -> None:
    """Structural constructor arguments cannot be blackboard references.

    ``success_count``, ``num_attempts``, ``duration``/``msec`` and ``hz``
    are passed to the node constructor while the tree is being *built*, so there
    is nothing to resolve ``{key}`` against yet.  Say so instead of feeding
    "{key}" to int()/float().
    """
    if _BRACE_FORM_RE.match(raw):
        raise ValueError(
            f"<{tag} {attr}={raw!r}>: must be a literal number — this attribute "
            f"is a constructor argument resolved when the tree is built, so a "
            f"blackboard reference cannot be used here."
        )


def _int_attr(tag: str, attr: str, raw: str) -> int:
    """int(raw) with an error message that names the element and attribute."""
    _reject_bb_ref(tag, attr, raw)
    try:
        return int(raw.strip())
    except (TypeError, ValueError):
        raise ValueError(f"<{tag} {attr}={raw!r}>: expected an integer") from None


def _float_attr(tag: str, attr: str, raw: str) -> float:
    """float(raw) with an error message that names the element and attribute."""
    _reject_bb_ref(tag, attr, raw)
    try:
        return float(raw.strip())
    except (TypeError, ValueError):
        raise ValueError(f"<{tag} {attr}={raw!r}>: expected a number") from None


class XMLTreeParser:
    """Parse a BTEng XML file into a live TreeNode hierarchy.

    A parser instance is reusable: every ``parse_*`` call starts from a clean
    document state, so trees and port declarations from an earlier document can
    never leak into a later one.
    """

    def __init__(self, factory: Optional[NodeFactory] = None) -> None:
        self._factory = factory or NodeFactory.get_instance()
        # Caller-seeded port directions: node_id → {port: direction}.  Survives
        # across documents on purpose — it is configuration, not document state.
        self._port_model: Dict[str, Dict[str, str]] = {}
        # Port directions from the <TreeNodesModel> of the document being
        # parsed.  Reset per document; takes precedence over _port_model.
        self._doc_port_model: Dict[str, Dict[str, str]] = {}
        self._tree_roots: Dict[str, ET.Element] = {}
        self._building_stack: List[str] = []  # cycle detection for subtree references
        # (tree_id, exception) for trees that failed to build during the last
        # parse_*_to_registry() call.  Empty when everything built.
        self.registry_errors: List[Tuple[str, Exception]] = []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def parse_file(
        self,
        path: str,
        tree_id: Optional[str] = None,
        blackboard: Optional[Blackboard] = None,
    ) -> TreeNode:
        tree = ET.parse(path)
        return self._parse_root(tree.getroot(), tree_id=tree_id, blackboard=blackboard)

    def parse_string(
        self,
        xml_str: str,
        tree_id: Optional[str] = None,
        blackboard: Optional[Blackboard] = None,
    ) -> TreeNode:
        root_el = ET.fromstring(xml_str)
        return self._parse_root(root_el, tree_id=tree_id, blackboard=blackboard)

    def parse_file_to_registry(
        self,
        path: str,
        blackboard: Optional[Blackboard] = None,
    ) -> "Any":
        """Parse all trees from a file and return a populated TreeRegistry.

        Each ``<BehaviorTree ID="...">`` becomes a standalone Tree in the registry, with
        its own child scope of the supplied blackboard (or of a fresh one if
        omitted) named after the tree ID — so trees see the supplied
        blackboard's keys but their own writes stay in their own scope.

        A tree that fails to build does not abort the whole registry: it is
        logged as a warning and recorded in :attr:`registry_errors` as a
        ``(tree_id, exception)`` pair, and the remaining trees are registered.
        Check ``parser.registry_errors`` (or the log) rather than discovering
        the failure later as a ``None`` from ``registry.get(tree_id)``.
        """
        tree = ET.parse(path)
        return self._parse_all_to_registry(tree.getroot(), blackboard)

    def parse_string_to_registry(
        self,
        xml_str: str,
        blackboard: Optional[Blackboard] = None,
    ) -> "Any":
        """Parse all trees from an XML string and return a populated TreeRegistry.

        See :meth:`parse_file_to_registry` for blackboard scoping and for how
        per-tree failures are reported.
        """
        root_el = ET.fromstring(xml_str)
        return self._parse_all_to_registry(root_el, blackboard)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _reset_document_state(self) -> None:
        """Drop everything learned from a previously parsed document.

        Without this, reusing one parser for a second document returned the
        first document's tree and let a ``<SubTree ID="...">`` resolve against a
        tree from an unrelated file.  The caller-seeded ``_port_model`` is
        configuration rather than document state and is deliberately kept.
        """
        self._tree_roots.clear()
        self._doc_port_model.clear()
        self._building_stack.clear()
        self.registry_errors = []

    @staticmethod
    def _check_document(root_el: ET.Element) -> None:
        """Reject anything but a ``<root>`` document this parser can read."""
        tag = root_el.tag
        if tag == _LEGACY_ROOT_TAG:
            raise ValueError(f"<{tag}> is the old BTEng XML format; {_LEGACY_FORMAT_HELP}")
        if tag != _ROOT_TAG:
            raise ValueError(f"the root element must be <{_ROOT_TAG}>, found <{tag}>")
        fmt = root_el.get("BTEng_format")
        if fmt is not None and fmt not in SUPPORTED_BTENG_FORMATS:
            raise ValueError(
                f"<root BTEng_format={fmt!r}>: unsupported version "
                f"(this parser reads {', '.join(SUPPORTED_BTENG_FORMATS)})"
            )
        if root_el.get("format_version") is not None:
            raise ValueError(
                f"<root format_version=...> is the old BTEng XML format; {_LEGACY_FORMAT_HELP}"
            )
        if root_el.find(_LEGACY_TREE_TAG) is not None:
            raise ValueError(
                f"<{_LEGACY_TREE_TAG}> is the old BTEng XML format; {_LEGACY_FORMAT_HELP}"
            )

    def _load_document(self, root_el: ET.Element) -> None:
        """Reset per-document state, then index <TreeNodesModel> and <BehaviorTree>."""
        self._reset_document_state()
        self._check_document(root_el)

        model_el = root_el.find("TreeNodesModel")
        if model_el is not None:
            self._load_port_model(model_el)

        for tree_el in root_el.findall(_TREE_TAG):
            tid = tree_el.get("ID")
            if not tid:
                continue
            if tid in self._tree_roots:
                raise ValueError(
                    f"Duplicate <{_TREE_TAG} ID='{tid}'> in document: a tree ID must be "
                    f"unique. Rename one of the two definitions."
                )
            self._tree_roots[tid] = tree_el

    def _parse_all_to_registry(
        self,
        root_el: ET.Element,
        blackboard: Optional[Blackboard],
    ) -> "Any":
        from bteng.core.tree import Tree, TreeMetadata, TreeRegistry

        bb = blackboard or Blackboard.create()
        self._load_document(root_el)

        registry = TreeRegistry()
        failures: List[Tuple[str, Exception]] = []
        for tree_id, tree_el in self._tree_roots.items():
            try:
                children = [c for c in tree_el if not self._is_whitespace(c)]
                if len(children) != 1:
                    raise ValueError(
                        f"Tree '{tree_id}' must have exactly one root child node, "
                        f"found {len(children)}"
                    )
                child_bb = bb.create_child_scope(tree_id)
                root_node = self._build_node(children[0], child_bb)
                tree = Tree(TreeMetadata(id=tree_id), root_node, child_bb)
                registry.register_tree(tree)
            except Exception as exc:  # one bad tree must not kill the registry
                failures.append((tree_id, exc))
                _LOG.warning(
                    "Tree '%s' failed to build and was not registered: %s: %s",
                    tree_id, type(exc).__name__, exc,
                )

        self.registry_errors = failures
        return registry

    def _parse_root(
        self,
        root_el: ET.Element,
        tree_id: Optional[str],
        blackboard: Optional[Blackboard],
    ) -> TreeNode:
        bb = blackboard or Blackboard.create()

        # Reset per-document state, then index <TreeNodesModel> and <Tree>
        self._load_document(root_el)

        # Determine which tree to run
        if tree_id:
            target_id = tree_id
        else:
            main_attr = root_el.get("main_tree_to_execute")
            if main_attr:
                target_id = main_attr
            elif self._tree_roots:
                target_id = next(iter(self._tree_roots))
            else:
                raise ValueError(f"No <{_TREE_TAG}> found in XML")

        if target_id not in self._tree_roots:
            raise KeyError(f"Tree ID '{target_id}' not found in XML")

        tree_el = self._tree_roots[target_id]
        children = [c for c in tree_el if not self._is_whitespace(c)]
        if len(children) != 1:
            raise ValueError(f"Tree '{target_id}' must have exactly one root child node")

        return self._build_node(children[0], bb)

    def _load_port_model(self, model_el: ET.Element) -> None:
        for node_el in model_el:
            node_id = node_el.get("ID", "")
            ports: Dict[str, str] = {}
            for port_el in node_el:
                name = port_el.get("name", "")
                # "input_port", "output_port" or "inout_port"
                direction = str(port_el.tag)
                ports[name] = direction
            self._doc_port_model[node_id] = ports

    def _port_directions(self, node_type: str) -> Dict[str, str]:
        """Declared directions for *node_type*: document model over seeded model."""
        seeded = self._port_model.get(node_type)
        declared = self._doc_port_model.get(node_type)
        if not seeded:
            return declared or {}
        if not declared:
            return seeded
        return {**seeded, **declared}

    def _build_node(self, el: ET.Element, bb: Blackboard) -> TreeNode:
        node = self._build_node_body(el, bb)
        self._apply_preconditions(node, el)
        return node

    @staticmethod
    def _apply_preconditions(node: TreeNode, el: ET.Element) -> None:
        """Compile the ``_`` pre- and postcondition attributes onto *node*.

        Preconditions (``_failureIf``/``_successIf``/``_skipIf``/``_while``)
        are expressions; postconditions (``_onSuccess``/``_onFailure``/
        ``_post``/``_onHalted``) are scripts.  Both are compiled here, at build
        time, so a malformed one or an unknown ``_`` attribute fails the load
        with the element and attribute named, not a later tick.
        """
        for attr, val in el.attrib.items():
            if not attr.startswith("_"):
                continue
            if attr == _AUTOREMAP_ATTR and el.tag == _SUBTREE_TAG:
                continue  # read by _build_subtree
            if attr in _METADATA_ATTRS:
                continue
            where = f"<{el.tag}" + (f" name={el.get('name')!r}" if el.get("name") else "")
            pre = _PRECOND_ATTRS.get(attr)
            post = _POSTCOND_ATTRS.get(attr)
            if pre is None and post is None:
                raise ValueError(
                    f"{where} {attr}=...>: unknown attribute; names starting with "
                    f"'_' are reserved (supported: {_CONDITION_ATTRS})"
                )
            try:
                if pre is not None:
                    node.set_precondition(pre, compile_expression(val))
                else:
                    node.set_postcondition(post, compile_script(val))  # type: ignore[arg-type]
            except ExpressionError as exc:
                raise ValueError(f"{where} {attr}={val!r}>: {exc}") from None

    def _build_node_body(self, el: ET.Element, bb: Blackboard) -> TreeNode:
        tag = el.tag
        node_name = el.get("name", tag)
        node_id = el.get("ID", tag)

        # The factory registers the Retry class under "Retry", so without this
        # the leaf lookup below would quietly accept the old tag.
        if tag == "Retry":
            raise ValueError(
                "<Retry> is the old BTEng name; use <RetryUntilSuccessful num_attempts=...>"
            )

        # ------ SubTree ------------------------------------------------
        if tag == _SUBTREE_TAG:
            return self._build_subtree(el, bb)

        # ------ Generic <Node type="..."> ------------------------------
        if tag == _GENERIC_TAG:
            node_type = el.get("type")
            if not node_type:
                raise ValueError("<Node> element missing 'type' attribute")
            return self._build_generic(node_type, node_name, el, bb)

        # ------ Control nodes -----------------------------------------
        if tag in _CONTROL_TAGS:
            self._check_builtin_attrs(el, _CONTROL_TAGS[tag])
            child_els = [c for c in el if not self._is_whitespace(c)]
            arity = _CONTROL_ARITY.get(tag)
            if arity is not None and not arity[0] <= len(child_els) <= arity[1]:
                raise ValueError(
                    f"<{tag}> needs {arity[0]} or {arity[1]} children "
                    f"(condition, then[, else]), found {len(child_els)}"
                )
            children = [self._build_node(c, bb) for c in child_els]
            config = self._make_config(node_id, el, bb, output_ports={})
            kwargs = self._control_kwargs(tag, el)
            return self._factory.create_control(tag, node_name, children, config, **kwargs)

        # ------ Decorator nodes ----------------------------------------
        if tag in _DECORATOR_TAGS:
            self._check_builtin_attrs(el, _DECORATOR_TAGS[tag])
            child_els = [c for c in el if not self._is_whitespace(c)]
            if len(child_els) != 1:
                raise ValueError(f"Decorator '{tag}' must have exactly one child")
            child = self._build_node(child_els[0], bb)
            config = self._make_config(node_id, el, bb)
            kwargs = self._decorator_kwargs(tag, el)
            return self._factory.create_decorator(
                _FACTORY_KEYS.get(tag, tag), node_name, child, config, **kwargs
            )

        # ------ Leaf nodes (Action, Condition, or custom registered) ---
        if self._factory.is_registered(node_id):
            return self._build_generic(node_id, node_name, el, bb)

        # ------ Unknown — try factory with tag name --------------------
        if self._factory.is_registered(tag):
            return self._build_generic(tag, node_name, el, bb)

        raise ValueError(
            f"Unknown node tag <{tag} ID={node_id!r}>. "
            "Register the node type via NodeFactory or use <Node type='...'/>."
        )

    @staticmethod
    def _check_builtin_attrs(el: ET.Element, allowed: Tuple[str, ...]) -> None:
        """Fail the load on an attribute a built-in node does not have."""
        for attr in el.attrib:
            if _is_reserved(attr) or attr in allowed:
                continue
            new = _RENAMED_ATTRS.get(attr)
            if new is not None and new in allowed:
                raise ValueError(f"<{el.tag} {attr}=...>: renamed to {new!r}")
            accepts = ", ".join(allowed) if allowed else "no attributes besides name"
            raise ValueError(f"<{el.tag} {attr}=...>: unknown attribute ({el.tag} accepts {accepts})")

    def _build_subtree(self, el: ET.Element, parent_bb: Blackboard) -> TreeNode:
        subtree_id = el.get("ID")
        if not subtree_id:
            raise ValueError("<SubTree> missing 'ID' attribute")
        if subtree_id not in self._tree_roots:
            raise KeyError(f"SubTree ID '{subtree_id}' not defined")
        if subtree_id in self._building_stack:
            cycle = " → ".join(self._building_stack) + f" → {subtree_id}"
            raise ValueError(f"Cyclic subtree reference detected: {cycle}")

        # BehaviorTree.CPP's rule: without a truthy _autoremap the subtree is
        # isolated (unmapped keys are private to this instance); with it,
        # unmapped keys fall through to the parent for reads and writes.
        autoremap = el.get(_AUTOREMAP_ATTR) in _AUTOREMAP_TRUE

        # Build port remapping: attr="{key}" → remap local attr → parent key
        remapping: Dict[str, str] = {}
        static_vals: Dict[str, Any] = {}
        for attr, val in el.attrib.items():
            if _is_reserved(attr):
                continue
            bb_key, is_ref = _parse_attr(val)
            if is_ref:
                remapping[attr] = bb_key
            else:
                static_vals[attr] = val

        child_bb = Blackboard.create_subtree(
            parent_bb, remapping, autoremap=autoremap, scope_name=subtree_id,
        )
        # A literal always sets the key inside the subtree, even with
        # _autoremap (where a plain set() would land in the parent).
        for k, v in static_vals.items():
            child_bb.set_local(k, v)

        tree_el = self._tree_roots[subtree_id]
        children = [c for c in tree_el if not self._is_whitespace(c)]
        if len(children) != 1:
            raise ValueError(f"SubTree '{subtree_id}' must have exactly one root child")

        self._building_stack.append(subtree_id)
        try:
            subtree_root = self._build_node(children[0], child_bb)
        finally:
            self._building_stack.pop()

        name = el.get("name", subtree_id)
        from bteng.nodes.subtree import SubTree

        # The SubTree node itself lives in the *parent* scope: pre- and
        # postconditions written on the <SubTree> element use the caller's
        # blackboard.
        return SubTree(name=name, child=subtree_root,
                       config=NodeConfig(blackboard=parent_bb))

    def _build_generic(
        self, node_type: str, name: str, el: ET.Element, bb: Blackboard
    ) -> TreeNode:
        port_meta = self._port_directions(node_type)
        input_ports: Dict[str, str] = {}
        output_ports: Dict[str, str] = {}
        params: Dict[str, Any] = {}

        # Seed params from declared InputPort defaults so XML attributes override
        manifest = self._factory.manifest(node_type)
        declared: Dict[str, Any] = {}
        if manifest:
            for port in manifest.ports:
                declared[port.name] = port
                if port.is_input() and port.default is not None:
                    params[port.name] = port.default

        for attr, val in el.attrib.items():
            if _is_reserved(attr):
                continue
            bb_key, is_ref = _parse_attr(val)
            if is_ref:
                is_input, is_output = self._resolve_direction(attr, port_meta, declared)
                if is_input:
                    input_ports[attr] = bb_key
                if is_output:
                    output_ports[attr] = bb_key
            else:
                params[attr] = val

        config = NodeConfig(
            blackboard=bb,
            input_ports=input_ports,
            output_ports=output_ports,
            params=params,
        )
        return self._factory.create_leaf(node_type, name, config)

    @staticmethod
    def _resolve_direction(
        attr: str,
        port_meta: Dict[str, str],
        declared: Dict[str, Any],
    ) -> Tuple[bool, bool]:
        """Decide whether ``attr="{key}"`` is an input, an output, or both.

        An explicit ``<TreeNodesModel>`` (or a caller-seeded port model) wins.
        Otherwise the node's own ``provided_ports()`` declaration decides, via
        the factory manifest — without this, ``OutputPort("result")`` written as
        ``result="{reading}"`` was filed as an input and every ``set_output()``
        silently returned False.  An undeclared attribute stays an input, which
        is what the parser has always assumed.
        """
        direction = port_meta.get(attr)
        if direction is not None:
            is_output = direction in _OUTPUT_PORT_TAGS
            # An unrecognised direction tag keeps the historical default (input)
            # rather than silently dropping the port from both maps.
            is_input = direction in _INPUT_PORT_TAGS or not is_output
            return is_input, is_output

        port = declared.get(attr)
        if port is not None:
            return bool(port.is_input()), bool(port.is_output())

        return True, False

    def _make_config(
        self,
        node_id: str,
        el: ET.Element,
        bb: Blackboard,
        output_ports: Optional[Dict[str, str]] = None,
    ) -> NodeConfig:
        params: Dict[str, Any] = {}
        input_ports: Dict[str, str] = {}
        for attr, val in el.attrib.items():
            if _is_reserved(attr):
                continue
            key, is_ref = _parse_attr(val)
            if is_ref:
                # Control and decorator nodes declare ports too (Retry's
                # num_attempts, Timeout's duration, RateController's hz,
                # Parallel's success_count), and they read them every tick.
                # Binding the ref here is what lets a retry count or a timeout
                # come from the blackboard instead of being frozen at build time.
                input_ports[attr] = key
            else:
                params[attr] = val
        return NodeConfig(
            blackboard=bb,
            input_ports=input_ports,
            params=params,
            output_ports=output_ports or {},
        )

    @staticmethod
    def _control_kwargs(tag: str, el: ET.Element) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {}
        if tag == "Parallel":
            # XML uses BehaviorTree.CPP's names; the Python constructor keeps
            # its own (success_threshold / failure_threshold).
            st = el.get("success_count")
            ft = el.get("failure_count")
            if st is not None and not _is_bb_ref(st):
                kwargs["success_threshold"] = _int_attr(tag, "success_count", st)
            if ft is not None and not _is_bb_ref(ft):
                kwargs["failure_threshold"] = _int_attr(tag, "failure_count", ft)
        return kwargs

    @staticmethod
    def _decorator_kwargs(tag: str, el: ET.Element) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {}
        if tag in ("RetryUntilSuccessful", "RetryNode"):
            raw = el.get("num_attempts")
            if raw is not None and not _is_bb_ref(raw):
                kwargs["max_attempts"] = _int_attr(tag, "num_attempts", raw)
        elif tag == "Repeat":
            raw = el.get("num_cycles")
            if raw is not None and not _is_bb_ref(raw):
                kwargs["num_cycles"] = _int_attr(tag, "num_cycles", raw)
        elif tag == "RunOnce":
            raw = el.get("then_skip")
            if raw is not None and not _is_bb_ref(raw):
                from bteng.nodes.decorators._ports import as_bool
                try:
                    kwargs["then_skip"] = as_bool(raw)
                except ValueError:
                    raise ValueError(f"<{tag} then_skip={raw!r}>: expected true or false") from None
        elif tag == "Delay":
            raw = el.get("delay_msec")
            if raw is not None and not _is_bb_ref(raw):
                ms = _float_attr(tag, "delay_msec", raw)
                if ms < 0:
                    raise ValueError(f"<{tag} delay_msec={raw!r}>: must not be negative")
                kwargs["delay"] = ms / 1000.0
        elif tag == "Timeout":
            # Both spellings are milliseconds: ``duration`` is BTEng's,
            # ``msec`` is BehaviorTree.CPP's.  The Python constructor takes
            # seconds, so convert here; the node reads the port in ms too.
            given = [a for a in ("duration", "msec") if el.get(a) is not None]
            if len(given) == 2:
                raise ValueError(
                    f"<{tag}>: give either duration or msec (both are milliseconds), not both"
                )
            if given:
                attr = given[0]
                raw = el.get(attr)
                if not _is_bb_ref(raw):
                    ms = _float_attr(tag, attr, raw)
                    if ms < 0:
                        raise ValueError(f"<{tag} {attr}={raw!r}>: must not be negative")
                    kwargs["duration"] = ms / 1000.0
        elif tag == "RateController":
            raw = el.get("hz")
            if raw is not None and not _is_bb_ref(raw):
                hz = _float_attr(tag, "hz", raw)
                # RateController computes 1.0 / hz in its constructor: a
                # non-positive rate is a ZeroDivisionError or a negative period
                # several layers away from the XML that caused it.
                if not hz > 0:
                    raise ValueError(
                        f"<{tag} hz={raw!r}>: expected a positive number of "
                        f"ticks per second"
                    )
                kwargs["hz"] = hz
        return kwargs

    @staticmethod
    def _is_whitespace(el: ET.Element) -> bool:
        return el.tag is ET.Comment  # type: ignore[comparison-overlap]
