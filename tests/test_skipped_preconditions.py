"""NodeStatus.SKIPPED and the four preconditions.

Covers the shared cases in docs/design/skipped-status.md §6 (the Rust engine
implements the same list) plus propagation through every built-in node.
"""

from __future__ import annotations

import pytest

from bteng import (
    Blackboard, ExpressionError, FallbackNode, ForceFailure, ForceSuccess,
    Inspector, Inverter, NodeStatus, ParallelNode, ParallelPolicy, PreCond,
    PreconditionError, RateController, ReactiveFallbackNode, ReactiveSequenceNode,
    Retry, SequenceNode, SubTree, Timeout, TreeBuilder, compile_expression,
)
from bteng.core.node import NodeConfig
from bteng.factory.factory import NodeFactory
from bteng.introspection.renderer import ascii_tree
from bteng.nodes.leaf.action import ActionNode
from bteng.xml_parser.parser import XMLTreeParser

S, F, R, K = NodeStatus.SUCCESS, NodeStatus.FAILURE, NodeStatus.RUNNING, NodeStatus.SKIPPED


# ── Helpers ───────────────────────────────────────────────────────────────────

class Scripted(ActionNode):
    """Returns the scripted statuses in turn (the last one repeats); counts calls."""

    def __init__(self, name="Scripted", config=None, script=(S,)):
        super().__init__(name, config)
        self.script = list(script)
        self.ticks = 0
        self.halts = 0

    def tick(self):
        status = self.script[min(self.ticks, len(self.script) - 1)]
        self.ticks += 1
        return status

    def _on_halt(self):
        self.halts += 1


def leaf(script=(S,), name="leaf", bb=None, **pre):
    """A Scripted leaf with preconditions given as PreCond-name=predicate kwargs."""
    node = Scripted(name, NodeConfig(blackboard=bb), script)
    for key, predicate in pre.items():
        node.set_precondition(PreCond[key.upper()], predicate)
    return node


def skipped(name="skipped"):
    return leaf(name=name, skip_if=lambda n: True)


class XmlLeaf(ActionNode):
    """Registered for the XML cases: result taken from the 'result' param."""

    def tick(self):
        return {"S": S, "F": F, "R": R}[self.get_input("result", "S")]


@pytest.fixture
def parse():
    factory = NodeFactory()
    factory.register(XmlLeaf, "Leaf")

    def _parse(body: str, bb: Blackboard = None):
        xml = f'<root><BehaviorTree ID="t">{body}</BehaviorTree></root>'
        return XMLTreeParser(factory).parse_string(xml, blackboard=bb or Blackboard())
    return _parse


# ── 1. Propagation: every built-in node ──────────────────────────────────────

class TestControlPropagation:
    @pytest.mark.parametrize("cls", [
        SequenceNode, FallbackNode, ReactiveSequenceNode, ReactiveFallbackNode, ParallelNode,
    ])
    def test_all_children_skipped(self, cls):
        node = cls("n", children=[skipped("a"), skipped("b")])
        assert node.execute_tick() is K

    def test_sequence_passes_over_skipped(self):
        a, b = skipped("a"), leaf((S,), "b")
        assert SequenceNode("s", children=[a, b]).execute_tick() is S
        assert b.ticks == 1

    def test_sequence_skipped_then_failure(self):
        assert SequenceNode("s", children=[skipped(), leaf((F,))]).execute_tick() is F

    def test_fallback_passes_over_skipped(self):
        b = leaf((F,), "b")
        assert FallbackNode("f", children=[skipped(), b]).execute_tick() is F
        assert b.ticks == 1
        assert FallbackNode("f", children=[skipped(), leaf((S,))]).execute_tick() is S

    def test_sequence_skip_across_ticks(self):
        # child 0 skipped on tick 1, child 1 RUNNING then SKIPPED via _while.
        flag = {"go": True}
        b = leaf((R, R), "b", **{"while": lambda n: flag["go"]})
        seq = SequenceNode("s", children=[skipped(), b])
        assert seq.execute_tick() is R
        flag["go"] = False
        assert seq.execute_tick() is K
        assert b.halts == 1

    def test_empty_composites_unchanged(self):
        assert SequenceNode("s", children=[]).execute_tick() is S
        assert FallbackNode("f", children=[]).execute_tick() is F
        assert ParallelNode("p", children=[]).execute_tick() is S

    def test_reactive_sequence_running_child_skipped(self):
        flag = {"go": True}
        a = skipped("a")
        b = leaf((R,), "b", **{"while": lambda n: flag["go"]})
        bb = Blackboard()
        for c in (a, b):
            c._config.blackboard = bb
        rs = ReactiveSequenceNode("rs", children=[a, b])
        assert rs.execute_tick() is R
        assert rs.execute_tick() is R          # fast path
        flag["go"] = False
        assert rs.execute_tick() is K

    def test_reactive_fallback_skipped_then_success(self):
        rf = ReactiveFallbackNode("rf", children=[skipped(), leaf((S,))])
        assert rf.execute_tick() is S


class TestParallel:
    def test_skipped_removed_from_count(self):
        # default threshold = all active children
        p = ParallelNode("p", children=[skipped(), leaf((S,)), leaf((S,))])
        assert p.execute_tick() is S

    def test_explicit_threshold_clamped_to_active(self):
        p = ParallelNode("p", children=[skipped(), skipped("b"), leaf((S,))],
                         success_threshold=2)
        assert p.execute_tick() is S

    def test_failure_with_skipped(self):
        p = ParallelNode("p", children=[skipped(), leaf((F,)), leaf((R,))])
        assert p.execute_tick() is F

    def test_require_all_complete(self):
        p = ParallelNode("p", children=[skipped(), leaf((R, S)), leaf((S,))],
                         policy=ParallelPolicy.REQUIRE_ALL_COMPLETE)
        assert p.execute_tick() is R
        assert p.execute_tick() is S

    def test_skipped_child_rejoins(self):
        flag = {"skip": True}
        a = leaf((R, S), "a", skip_if=lambda n: flag["skip"])
        b = leaf((R, R, S), "b")
        p = ParallelNode("p", children=[a, b])
        assert p.execute_tick() is R
        assert a.ticks == 0
        flag["skip"] = False
        assert p.execute_tick() is R        # a now RUNNING, b RUNNING
        assert p.execute_tick() is S        # a SUCCESS, b SUCCESS

    def test_skipped_children_reset_after_finish(self):
        a = skipped("a")
        p = ParallelNode("p", children=[a, leaf((S,))])
        assert p.execute_tick() is S
        assert a.status is NodeStatus.IDLE


class TestDecoratorPropagation:
    @pytest.mark.parametrize("make", [
        lambda c: Inverter("d", c),
        lambda c: ForceSuccess("d", c),
        lambda c: ForceFailure("d", c),
        lambda c: Retry("d", c, max_attempts=3),
        lambda c: Timeout("d", c, duration=10.0),
        lambda c: RateController("d", c, hz=1000.0),
        lambda c: SubTree("d", c),
    ])
    def test_pass_through(self, make):
        assert make(skipped()).execute_tick() is K

    def test_force_still_forces_completed(self):
        assert ForceSuccess("d", leaf((F,))).execute_tick() is S
        assert ForceFailure("d", leaf((S,))).execute_tick() is F

    def test_retry_skip_is_not_an_attempt(self):
        flag = {"skip": False}
        child = leaf((F,), skip_if=lambda n: flag["skip"])
        r = Retry("r", child, max_attempts=2)
        assert r.execute_tick() is R      # attempt 1 failed
        flag["skip"] = True
        assert r.execute_tick() is K
        flag["skip"] = False
        assert r.execute_tick() is R      # counter was reset: attempt 1 again
        assert r.execute_tick() is F


# ── 2–4. Precondition semantics ──────────────────────────────────────────────

class TestPreconditions:
    def test_order_failure_beats_success_beats_skip(self):
        t = lambda n: True  # noqa: E731
        assert leaf(failure_if=t, success_if=t, skip_if=t).execute_tick() is F
        assert leaf(success_if=t, skip_if=t).execute_tick() is S
        assert leaf(skip_if=t).execute_tick() is K

    def test_tick_not_called_when_decided(self):
        n = leaf(skip_if=lambda n: True)
        n.execute_tick()
        assert n.ticks == 0
        assert "_skipIf" in n.feedback_message

    def test_false_preconditions_tick_normally(self):
        f = lambda n: False  # noqa: E731
        n = leaf((F,), failure_if=f, success_if=f, skip_if=f)
        assert n.execute_tick() is F and n.ticks == 1

    def test_skip_if_not_rechecked_while_running(self):
        flag = {"skip": False}
        n = leaf((R, R, S), skip_if=lambda n: flag["skip"])
        assert n.execute_tick() is R
        flag["skip"] = True
        assert n.execute_tick() is R
        assert n.execute_tick() is S
        assert n.execute_tick() is K       # not RUNNING any more → checked

    def test_while_false_when_idle(self):
        n = leaf(**{"while": lambda n: False})
        assert n.execute_tick() is K and n.ticks == 0

    def test_while_false_while_running_halts_once(self):
        flag = {"go": True}
        n = leaf((R,), **{"while": lambda n: flag["go"]})
        insp = Inspector()
        n._inspector = insp
        assert n.execute_tick() is R
        assert n.uid in insp.running_nodes()
        flag["go"] = False
        assert n.execute_tick() is K
        assert n.halts == 1
        assert n.uid not in insp.running_nodes()
        assert "_while" in n.feedback_message

    def test_leaf_returning_skipped_is_rejected(self):
        with pytest.raises(TypeError):
            leaf((K,)).execute_tick()

    def test_set_precondition_none_removes(self):
        n = leaf(skip_if=lambda n: True)
        n.set_precondition(PreCond.SKIP_IF, None)
        assert n.execute_tick() is S

    def test_set_precondition_rejects_garbage(self):
        with pytest.raises(TypeError):
            leaf().set_precondition(PreCond.SKIP_IF, 42)
        with pytest.raises(TypeError):
            leaf().set_precondition("_skipIf", "true")

    def test_inspector_stats_and_explanation(self):
        insp = Inspector()
        n = skipped()
        n._inspector = insp
        n.execute_tick()
        assert insp.stats_for(n.uid).skipped_count == 1
        assert [e.event for e in insp.explanations()] == ["skipped"]

    def test_renderer_symbol(self):
        n = skipped()
        n.execute_tick()
        assert "⤼ [SKIPPED]" in ascii_tree(n)


# ── 5–8. Expressions ─────────────────────────────────────────────────────────

class TestExpressions:
    @pytest.mark.parametrize("text, expected", [
        ("battery < 20", True),
        ("battery < 20 && state == 'DOCKED'", False),
        ("battery < 20 and state == 'DOCKED'", False),
        ("battery < 20 || state == 'DOCKED'", True),
        ("battery < 20 or state == 'DOCKED'", True),
        ("!armed", True),
        ("not armed", True),
        ("battery != 20", True),
        ("(battery + 5) % 2 == 0", True),
        ("0 < battery <= 15", True),
        ("-battery < 0", True),
        ("state == 'a && !b'", False),
        ("true && !false", True),
        ("True and not False", True),
    ])
    def test_language(self, text, expected):
        bb = Blackboard()
        bb.set("battery", 15)
        bb.set("state", "MOVING")
        bb.set("armed", False)
        assert compile_expression(text).evaluate(bb) is expected

    def test_btcpp_and_python_spelling_agree(self):
        bb = Blackboard()
        for a in (True, False):
            for b in (True, False):
                bb.set("a", a)
                bb.set("b", b)
                assert (compile_expression("a && !b || b").evaluate(bb)
                        == compile_expression("a and not b or b").evaluate(bb))

    @pytest.mark.parametrize("text", [
        "len(x) > 0", "x.y", "x[0]", "lambda: 1", "[x for x in y]",
        "x := 1", "__import__('os')", "b'x'", "x if y else z", "", "battery <",
    ])
    def test_forbidden_rejected_at_compile(self, text):
        with pytest.raises(ExpressionError):
            compile_expression(text)

    def test_missing_key_raises_naming_key_and_node(self):
        n = leaf(name="Dock", bb=Blackboard(), skip_if="baterry < 20")
        with pytest.raises(PreconditionError, match=r"Dock.*_skipIf.*baterry"):
            n.execute_tick()

    def test_keys(self):
        assert compile_expression("a < b && c").keys == {"a", "b", "c"}


# ── XML ──────────────────────────────────────────────────────────────────────

class TestXml:
    def test_skip_if(self, parse):
        bb = Blackboard()
        bb.set("battery", 10)
        root = parse('<Sequence><Leaf _skipIf="battery &lt; 20" result="F"/>'
                     '<Leaf result="S"/></Sequence>', bb)
        assert root.execute_tick() is S

    def test_all_skipped_tree(self, parse):
        root = parse('<Sequence><Leaf _skipIf="true"/><Leaf _skipIf="true"/></Sequence>')
        assert root.execute_tick() is K

    def test_success_and_failure_if(self, parse):
        assert parse('<Leaf _successIf="true" result="F"/>').execute_tick() is S
        assert parse('<Leaf _failureIf="true" result="S"/>').execute_tick() is F

    def test_while_on_control_node(self, parse):
        bb = Blackboard()
        bb.set("go", False)
        assert parse('<Sequence _while="go"><Leaf/></Sequence>', bb).execute_tick() is K

    def test_precondition_attrs_are_not_params(self, parse):
        root = parse('<Leaf _skipIf="false" result="S"/>')
        assert "_skipIf" not in root.config.params
        assert root.execute_tick() is S

    def test_subtree_precondition_reads_parent_scope(self):
        factory = NodeFactory()
        factory.register(XmlLeaf, "Leaf")
        xml = """<root>
          <BehaviorTree ID="main"><SubTree ID="sub" _skipIf="skip"/></BehaviorTree>
          <BehaviorTree ID="sub"><Leaf/></BehaviorTree>
        </root>"""
        bb = Blackboard()
        bb.set("skip", True)
        root = XMLTreeParser(factory).parse_string(xml, tree_id="main", blackboard=bb)
        assert root.execute_tick() is K

    def test_unknown_underscore_attr_rejected(self, parse):
        with pytest.raises(ValueError, match="reserved"):
            parse('<Leaf _skipif="true"/>')

    def test_postcondition_accepted(self, parse):
        # Postconditions are supported since 0.4.0 (test_isolation_postconditions.py).
        assert parse('<Leaf _onSuccess="x := 1"/>') is not None

    def test_unknown_underscore_attribute_still_rejected(self, parse):
        with pytest.raises(ValueError, match="reserved"):
            parse('<Leaf _onTick="x := 1"/>')

    def test_bad_expression_rejected_at_load(self, parse):
        with pytest.raises(ValueError, match="_skipIf"):
            parse('<Leaf _skipIf="foo()"/>')


# ── TreeBuilder ──────────────────────────────────────────────────────────────

class TestTreeBuilder:
    def test_builder_preconditions(self):
        bb = Blackboard()
        bb.set("battery", 5)
        tree = (TreeBuilder(blackboard=bb)
                .sequence("root")
                    .action("charge", lambda: S).skip_if("battery > 50")
                    .action("work", lambda: F).skip_if(lambda n: True)
                .end()
                .build())
        assert tree.root.execute_tick() is S

    def test_builder_requires_node(self):
        with pytest.raises(RuntimeError):
            TreeBuilder().skip_if("true")


# ── 9. No preconditions → unchanged ──────────────────────────────────────────

def test_tree_without_preconditions_never_skips():
    seq = SequenceNode("s", children=[leaf((S,)), FallbackNode("f", children=[leaf((F,)), leaf((S,))])])
    assert seq.execute_tick() is S
    for node in (seq, *seq.get_children()):
        assert node.preconditions == {}
