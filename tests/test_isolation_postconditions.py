"""Isolated subtrees (``_autoremap``) and postconditions (0.4.0, "priority 2").

The cases follow the shared spec both engines implement: a ``<SubTree>``
without a truthy ``_autoremap`` is isolated; ``_onSuccess`` / ``_onFailure`` /
``_post`` / ``_onHalted`` run assignment scripts.
"""

from __future__ import annotations

import pytest

from bteng import (
    Blackboard, ExpressionError, NodeStatus, PostCond, PostconditionError,
    PreconditionError, Timeout, TreeBuilder, compile_script,
)
from bteng.core.node import NodeConfig
from bteng.factory.factory import NodeFactory
from bteng.nodes.leaf.action import ActionNode
from bteng.nodes.leaf.condition import ConditionNode
from bteng.xml_parser.parser import XMLTreeParser

S, F, R, K = NodeStatus.SUCCESS, NodeStatus.FAILURE, NodeStatus.RUNNING, NodeStatus.SKIPPED


# ── Helpers ───────────────────────────────────────────────────────────────────

class Leaf(ActionNode):
    """Status from the ``result`` param: a string such as "S", "F", "R" or "RRS"
    (one letter per tick, the last repeats)."""

    def __init__(self, name="Leaf", config=None):
        super().__init__(name, config)
        self.ticks = 0

    def tick(self):
        seq = self.get_input("result", "S")
        letter = seq[min(self.ticks, len(seq) - 1)]
        self.ticks += 1
        return {"S": S, "F": F, "R": R}[letter]


class Probe(ActionNode):
    """Records what its blackboard says about ``key`` when ticked."""

    seen: list = []

    def tick(self):
        key = self.get_input("key")
        bb = self.blackboard
        Probe.seen.append((key, bb.has(key), bb.get(key)))
        return S


class Flag(ConditionNode):
    """SUCCESS while the blackboard key in ``key`` is truthy."""

    def tick(self):
        return S if self.blackboard.get(self.get_input("key")) else F


@pytest.fixture(autouse=True)
def _clear_probe():
    Probe.seen = []
    yield
    Probe.seen = []


@pytest.fixture
def factory():
    f = NodeFactory()
    f.register(Leaf, "Leaf")
    f.register(Probe, "Probe")
    f.register(Flag, "Flag")
    return f


def load(factory, main: str, bb: Blackboard, **trees: str):
    """Parse a document whose main tree is *main* and whose other trees are kwargs."""
    extra = "".join(f'<BehaviorTree ID="{tid}">{body}</BehaviorTree>' for tid, body in trees.items())
    xml = (f'<root BTEng_format="1.0" main_tree_to_execute="main">'
           f'<BehaviorTree ID="main">{main}</BehaviorTree>{extra}</root>')
    return XMLTreeParser(factory).parse_string(xml, blackboard=bb)


def one(factory, body: str, bb: Blackboard = None):
    return load(factory, body, bb if bb is not None else Blackboard())


# ── 1. Isolation ──────────────────────────────────────────────────────────────

class TestIsolation:
    @pytest.mark.parametrize("attr", ["", ' _autoremap="false"'])
    def test_parent_keys_are_not_visible(self, factory, attr):
        bb = Blackboard()
        bb.set("secret", 42)
        root = load(factory, f'<SubTree ID="sub"{attr}/>', bb, sub='<Probe key="secret"/>')
        assert root.execute_tick() is S
        assert Probe.seen == [("secret", False, None)]

    def test_precondition_inside_subtree_cannot_read_parent(self, factory):
        bb = Blackboard()
        bb.set("secret", 42)
        root = load(factory, '<SubTree ID="sub"/>', bb, sub='<Leaf _skipIf="secret == 42"/>')
        with pytest.raises(PreconditionError, match="secret"):
            root.execute_tick()

    @pytest.mark.parametrize("attr", ["", ' _autoremap="false"'])
    def test_writes_do_not_reach_the_parent(self, factory, attr):
        bb = Blackboard()
        bb.set("shared", "parent")
        root = load(
            factory, f'<SubTree ID="sub"{attr}/>', bb,
            sub='<Sequence><Leaf _onSuccess="written := 1; shared := \'child\'"/>'
                '<SetBlackboard output_key="also" value="x"/></Sequence>',
        )
        assert root.execute_tick() is S
        assert not bb.has("written")
        assert not bb.has("also")
        assert bb.get("shared") == "parent"
        inner = root.get_children()[0].blackboard
        assert inner.get("written") == 1 and inner.get("shared") == "child"

    def test_remap_reads_and_writes_the_parent_key(self, factory):
        bb = Blackboard()
        bb.set("target", "A")
        root = load(
            factory, '<SubTree ID="sub" station="{target}"/>', bb,
            sub='<Leaf _failureIf="station != \'A\'" _onSuccess="station := \'B\'"/>',
        )
        assert root.execute_tick() is S
        assert bb.get("target") == "B"
        assert not bb.has("station")

    def test_literal_sets_the_key_inside_the_subtree(self, factory):
        bb = Blackboard()
        root = load(factory, '<SubTree ID="sub" speed="2.0"/>', bb, sub='<Probe key="speed"/>')
        root.execute_tick()
        assert Probe.seen == [("speed", True, "2.0")]
        assert not bb.has("speed")

    @pytest.mark.parametrize("attr", ["", ' _autoremap="true"'])
    def test_literal_stays_local_with_or_without_autoremap(self, factory, attr):
        bb = Blackboard()
        bb.set("speed", "parent")
        root = load(factory, f'<SubTree ID="sub" speed="2.0"{attr}/>', bb,
                    sub='<Leaf _onSuccess="speed := speed + \'!\'"/>')
        root.execute_tick()
        assert bb.get("speed") == "parent"
        assert root.get_children()[0].blackboard.get("speed") == "2.0!"

    def test_two_instances_do_not_share_private_keys(self, factory):
        bb = Blackboard()
        root = load(
            factory,
            '<Sequence><SubTree ID="sub" name="one"/><SubTree ID="sub" name="two"/></Sequence>',
            bb, sub='<Probe key="n" _post="n := 1"/>',
        )
        assert root.execute_tick() is S
        assert Probe.seen == [("n", False, None), ("n", False, None)]
        assert not bb.has("n")

    def test_two_autoremap_instances_do_share_keys(self, factory):
        bb = Blackboard()
        root = load(
            factory,
            '<Sequence><SubTree ID="sub" _autoremap="true"/>'
            '<SubTree ID="sub" _autoremap="true"/></Sequence>',
            bb, sub='<Probe key="n" _post="n := 1"/>',
        )
        assert root.execute_tick() is S
        assert Probe.seen == [("n", False, None), ("n", True, 1)]
        assert bb.get("n") == 1

    def test_conditions_on_the_subtree_element_use_the_callers_scope(self, factory):
        bb = Blackboard()
        bb.set("go", True)
        root = load(
            factory, '<SubTree ID="sub" _failureIf="!go" _onSuccess="done := true"/>', bb,
            sub='<Leaf _onSuccess="inner_done := true"/>',
        )
        assert root.execute_tick() is S
        assert bb.get("done") is True          # element's script: caller scope
        assert not bb.has("inner_done")        # inner script: private scope
        bb.set("go", False)
        assert root.execute_tick() is F        # element's precondition read the caller

    def test_subtree_element_success_if_runs_its_postconditions(self, factory):
        bb = Blackboard()
        bb.set("cached", True)
        root = load(factory, '<SubTree ID="sub" _successIf="cached" _post="hits := 1"/>', bb,
                    sub='<Leaf result="F"/>')
        assert root.execute_tick() is S
        assert bb.get("hits") == 1

    def test_nested_autoremap_inside_isolated_stops_at_the_isolated_scope(self, factory):
        bb = Blackboard()
        root = load(
            factory, '<SubTree ID="outer"/>', bb,
            outer='<SubTree ID="inner" _autoremap="true"/>',
            inner='<Leaf _onSuccess="deep := 1"/>',
        )
        assert root.execute_tick() is S
        assert not bb.has("deep")
        outer_scope = root.get_children()[0].blackboard
        assert outer_scope.get("deep") == 1

    def test_nested_autoremap_reaches_the_root(self, factory):
        bb = Blackboard()
        root = load(
            factory, '<SubTree ID="outer" _autoremap="true"/>', bb,
            outer='<SubTree ID="inner" _autoremap="true"/>',
            inner='<Leaf _onSuccess="deep := 1"/>',
        )
        assert root.execute_tick() is S
        assert bb.get("deep") == 1

    def test_registry_trees_still_inherit_the_supplied_blackboard(self, factory):
        # parse_*_to_registry scopes are not <SubTree>s and keep the old rule.
        bb = Blackboard()
        bb.set("seed", 3)
        xml = ('<root BTEng_format="1.0"><BehaviorTree ID="t"><Probe key="seed"/>'
               '</BehaviorTree></root>')
        registry = XMLTreeParser(factory).parse_string_to_registry(xml, blackboard=bb)
        registry.get("t").root.execute_tick()
        assert Probe.seen == [("seed", True, 3)]


class TestAutoremapSpellings:
    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "True", "yes", "on"])
    def test_truthy_falls_through_both_ways(self, factory, value):
        bb = Blackboard()
        bb.set("count", 1)
        root = load(factory, f'<SubTree ID="sub" _autoremap="{value}"/>', bb,
                    sub='<Leaf _onSuccess="count += 1; fresh := true"/>')
        assert root.execute_tick() is S
        assert bb.get("count") == 2
        assert bb.get("fresh") is True

    @pytest.mark.parametrize("value", ["false", "0", "no", "off", "", "Yes", " true", "tRuE"])
    def test_anything_else_is_isolated(self, factory, value):
        bb = Blackboard()
        bb.set("secret", 1)
        root = load(factory, f'<SubTree ID="sub" _autoremap="{value}"/>', bb,
                    sub='<Probe key="secret"/>')
        assert root.execute_tick() is S
        assert Probe.seen == [("secret", False, None)]


class TestBlackboardModes:
    def test_create_child_scope_is_unchanged(self):
        parent = Blackboard()
        parent.set("a", 1)
        child = parent.create_child_scope("c")
        assert child.mode == Blackboard.INHERIT
        assert child.get("a") == 1
        child.set("a", 2)                   # shadows; parent untouched
        assert parent.get("a") == 1

    def test_create_child_is_unchanged(self):
        parent = Blackboard()
        parent.set("a", 1)
        assert Blackboard.create_child(parent).get("a") == 1

    def test_isolated_scope(self):
        parent = Blackboard()
        parent.set("a", 1)
        parent.set("t", "x")
        child = Blackboard.create_subtree(parent, {"r": "t"})
        assert child.mode == Blackboard.ISOLATED
        assert not child.has("a") and child.get("a", "dflt") == "dflt"
        assert child.get("r") == "x"
        child.set("r", "y")
        child.set("b", 2)
        assert parent.get("t") == "y" and not parent.has("b")

    def test_autoremap_scope_writes_through_but_keeps_local_keys(self):
        parent = Blackboard()
        child = Blackboard.create_subtree(parent, autoremap=True)
        child.set_local("lit", 1)
        child.set("lit", 2)
        child.set("new", 3)
        assert not parent.has("lit") and child.get("lit") == 2
        assert parent.get("new") == 3 and child.keys() == ["lit"]
        assert child.entry("new").value == 3
        child.remove("new")
        assert not parent.has("new")

    def test_bad_mode_is_rejected(self):
        with pytest.raises(ValueError, match="mode"):
            Blackboard(mode="leaky")


# ── 2. Postconditions: when they run ──────────────────────────────────────────

class TestWhenPostconditionsRun:
    def test_on_success(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="S" _onSuccess="a := 1" _onFailure="b := 1"/>', bb)
        assert root.execute_tick() is S
        assert bb.get("a") == 1 and not bb.has("b")

    def test_on_failure(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="F" _onSuccess="a := 1" _onFailure="b := 1"/>', bb)
        assert root.execute_tick() is F
        assert bb.get("b") == 1 and not bb.has("a")

    @pytest.mark.parametrize("result", ["S", "F"])
    def test_post_runs_for_both(self, factory, result):
        bb = Blackboard()
        one(factory, f'<Leaf result="{result}" _post="p := 1"/>', bb).execute_tick()
        assert bb.get("p") == 1

    def test_on_success_runs_before_post(self, factory):
        bb = Blackboard()
        # _post is written first in the XML; order is still _onSuccess, _post.
        one(factory, '<Leaf result="S" _post="x := x * 10" _onSuccess="x := 1"/>', bb).execute_tick()
        assert bb.get("x") == 10

    def test_on_failure_runs_before_post(self, factory):
        bb = Blackboard()
        one(factory, '<Leaf result="F" _post="x += 1" _onFailure="x := 2"/>', bb).execute_tick()
        assert bb.get("x") == 3

    def test_success_if_runs_on_success_and_post(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="F" _successIf="true" _onSuccess="a := 1" '
                            '_onFailure="b := 1" _post="p := 1"/>', bb)
        assert root.execute_tick() is S
        assert bb.get("a") == 1 and bb.get("p") == 1 and not bb.has("b")
        assert root.ticks == 0

    def test_failure_if_runs_on_failure_and_post(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="S" _failureIf="true" _onSuccess="a := 1" '
                            '_onFailure="b := 1" _post="p := 1"/>', bb)
        assert root.execute_tick() is F
        assert bb.get("b") == 1 and bb.get("p") == 1 and not bb.has("a")

    def test_nothing_runs_on_running(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="RS" _onSuccess="a := 1" _onFailure="b := 1" '
                            '_post="p := 1" _onHalted="h := 1"/>', bb)
        assert root.execute_tick() is R
        assert bb.keys() == []
        assert root.execute_tick() is S
        assert bb.get("a") == 1 and bb.get("p") == 1 and not bb.has("h")

    def test_nothing_runs_on_skipped(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf _skipIf="true" _onSuccess="a := 1" _onFailure="b := 1" '
                            '_post="p := 1"/>', bb)
        assert root.execute_tick() is K
        assert bb.keys() == []

    def test_sibling_sees_the_write_in_the_same_tick(self, factory):
        bb = Blackboard()
        root = one(factory, '<Sequence><Leaf _onSuccess="x := 1"/>'
                            '<Leaf _failureIf="x != 1"/></Sequence>', bb)
        assert root.execute_tick() is S

    def test_on_control_node(self, factory):
        bb = Blackboard()
        one(factory, '<Sequence _onSuccess="seq := 1"><Leaf/></Sequence>', bb).execute_tick()
        assert bb.get("seq") == 1

    def test_runs_every_time(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf _onSuccess="n := 0" _post="n += 1"/>', bb)
        root.execute_tick()
        root.execute_tick()
        assert bb.get("n") == 1
        bb2 = Blackboard()
        bb2.set("n", 0)
        root = one(factory, '<Leaf _post="n += 1"/>', bb2)
        for _ in range(3):
            root.execute_tick()
        assert bb2.get("n") == 3


class TestOnHalted:
    def test_parent_halt(self, factory):
        bb = Blackboard()
        root = one(factory, '<Sequence><Leaf result="R" _onHalted="h := 1"/></Sequence>', bb)
        assert root.execute_tick() is R
        root.halt()
        assert bb.get("h") == 1

    def test_halting_a_finished_node_does_not_fire(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf result="S" _onHalted="h := 1"/>', bb)
        root.execute_tick()
        root.halt()
        assert not bb.has("h")

    def test_halting_an_idle_node_does_not_fire(self, factory):
        bb = Blackboard()
        one(factory, '<Leaf result="R" _onHalted="h := 1"/>', bb).halt()
        assert not bb.has("h")

    def test_timeout(self, factory):
        bb = Blackboard()

        class FakeClock:
            t = 0.0

            def monotonic(self):
                return self.t

        clock = FakeClock()
        child = Leaf("child", NodeConfig(blackboard=bb, params={"result": "R"}))
        child.set_postcondition(PostCond.ON_HALTED, "halted := true")
        node = Timeout("t", child, NodeConfig(blackboard=bb), duration=1.0, clock=clock)
        node.set_postcondition(PostCond.ON_FAILURE, "timed_out := halted")
        assert node.execute_tick() is R
        clock.t = 5.0
        assert node.execute_tick() is F
        assert bb.get("halted") is True
        assert bb.get("timed_out") is True     # child's _onHalted ran first

    def test_while_turning_false(self, factory):
        bb = Blackboard()
        bb.set("go", True)
        root = one(factory, '<Leaf result="R" _while="go" _onHalted="h := 1" _post="p := 1"/>', bb)
        assert root.execute_tick() is R
        bb.set("go", False)
        assert root.execute_tick() is K
        assert bb.get("h") == 1 and not bb.has("p")

    def test_reactive_sibling(self, factory):
        bb = Blackboard()
        bb.set("ok", True)
        root = one(factory, '<ReactiveSequence><Flag key="ok"/>'
                            '<Leaf result="R" _onHalted="h := 1"/></ReactiveSequence>', bb)
        assert root.execute_tick() is R
        bb.set("ok", False)
        assert root.execute_tick() is F
        assert bb.get("h") == 1

    @pytest.mark.parametrize("wrapper", [
        '<Sequence {a}>{c}</Sequence>',
        '<Fallback {a}>{c}</Fallback>',
        '<Parallel {a}>{c}</Parallel>',
        '<ReactiveSequence {a}>{c}</ReactiveSequence>',
        '<Inverter {a}>{c}</Inverter>',
        '<Timeout duration="100000" {a}>{c}</Timeout>',
        '<RetryUntilSuccessful num_attempts="3" {a}>{c}</RetryUntilSuccessful>',
    ])
    def test_every_node_kind_fires_after_its_children(self, factory, wrapper):
        bb = Blackboard()
        bb.set("log", "")
        body = wrapper.format(a='_onHalted="log := log + \'P\'"',
                              c='<Leaf result="R" _onHalted="log := log + \'C\'"/>')
        root = one(factory, f'<Sequence>{body}</Sequence>', bb)
        assert root.execute_tick() is R
        root.halt()
        assert bb.get("log") == "CP"

    def test_subtree_element(self, factory):
        bb = Blackboard()
        bb.set("log", "")
        root = load(factory, '<SubTree ID="sub" _onHalted="log := log + \'P\'"/>', bb,
                    sub='<Leaf result="R" _onHalted="inner := 1"/>')
        assert root.execute_tick() is R
        root.halt()
        assert bb.get("log") == "P"
        assert not bb.has("inner")           # inner scope is isolated
        assert root.get_children()[0].blackboard.get("inner") == 1


# ── 3. The script language ────────────────────────────────────────────────────

class TestScripts:
    def test_assign_creates_a_missing_key(self, factory):
        bb = Blackboard()
        one(factory, '<Leaf _onSuccess="fresh := 5"/>', bb).execute_tick()
        assert bb.get("fresh") == 5

    @pytest.mark.parametrize("op", ["=", "+=", "-=", "*=", "/="])
    def test_update_on_a_missing_key_is_a_tick_error(self, factory, op):
        root = one(factory, f'<Leaf name="dock" _onSuccess="missing {op} 1"/>')
        with pytest.raises(PostconditionError) as exc:
            root.execute_tick()
        err = exc.value
        assert (err.node, err.attr, err.key) == ("dock", "_onSuccess", "missing")
        for part in ("dock", "_onSuccess", "missing", ":="):
            assert part in str(err)

    def test_plain_assign_on_existing_key(self, factory):
        bb = Blackboard()
        bb.set("k", 1)
        one(factory, '<Leaf _onSuccess="k = \'two\'"/>', bb).execute_tick()
        assert bb.get("k") == "two"

    @pytest.mark.parametrize("script, expected", [
        ("n += 2", 12), ("n -= 2", 8), ("n *= 2", 20), ("n /= 4", 2.5),
        ("n += n * 2", 30), ("n := -n", -10),
    ])
    def test_compound_operators(self, factory, script, expected):
        bb = Blackboard()
        bb.set("n", 10)
        one(factory, f'<Leaf _onSuccess="{script}"/>', bb).execute_tick()
        assert bb.get("n") == expected

    def test_string_concatenation(self, factory):
        bb = Blackboard()
        bb.set("s", "ab")
        one(factory, '<Leaf _onSuccess="s += \'c\'"/>', bb).execute_tick()
        assert bb.get("s") == "abc"

    @pytest.mark.parametrize("script, key", [
        ("s -= 1", "s"), ("x := s - 1", "x"), ("x := 1 / zero", "x"), ("x := nope + 1", "x"),
    ])
    def test_failing_operation_is_a_tick_error(self, factory, script, key):
        bb = Blackboard()
        bb.set("s", "a")
        bb.set("zero", 0)
        root = one(factory, f'<Leaf name="calc" _post="{script}"/>', bb)
        with pytest.raises(PostconditionError) as exc:
            root.execute_tick()
        assert (exc.value.node, exc.value.attr, exc.value.key) == ("calc", "_post", key)

    def test_multiple_statements_run_left_to_right(self, factory):
        bb = Blackboard()
        one(factory, '<Leaf _onSuccess="a := 1; b := a + 1; a = b * 3;"/>', bb).execute_tick()
        assert bb.get("a") == 6 and bb.get("b") == 2

    def test_whitespace_and_strings(self, factory):
        bb = Blackboard()
        one(factory, '<Leaf _onSuccess="  state:=\'A;B\' ;tries:=0  "/>', bb).execute_tick()
        assert bb.get("state") == "A;B" and bb.get("tries") == 0

    def test_full_expression_language_on_the_right(self, factory):
        bb = Blackboard()
        bb.set("battery", 10)
        one(factory, '<Leaf _onSuccess="low := battery &lt; 20 &amp;&amp; !false; '
                     'ok := (battery + 2) % 5 == 2 or false"/>', bb).execute_tick()
        assert bb.get("low") is True and bb.get("ok") is True

    def test_failure_stops_later_statements(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf _onSuccess="a := 1; b = 2; c := 3"/>', bb)
        with pytest.raises(PostconditionError):
            root.execute_tick()
        assert bb.get("a") == 1 and not bb.has("c")

    def test_writer_is_the_node(self, factory):
        bb = Blackboard()
        root = one(factory, '<Leaf _onSuccess="a := 1"/>', bb)
        root.execute_tick()
        assert bb.entry("a").last_writer == root.uid


class TestLoadTimeErrors:
    @pytest.mark.parametrize("script", [
        "done",                 # bare expression
        "x == 1",               # comparison, not assignment
        "a.b := 1",             # attribute target
        "a[0] = 1",             # subscript target
        "f(x) := 1",            # call target
        "x := f(1)",            # call on the right
        "x := y.z",             # attribute on the right
        "x := [1]",             # list literal
        "x :=",                 # nothing on the right
        "true := 1",            # constant target
        "1x := 1",              # not a name
        "a := 1;; b := 2",      # empty statement
        ";",                    # only a separator
        "",                     # empty
        "   ",                  # blank
        "x := (",               # syntax error
        "x := y := 1",          # chained
    ])
    @pytest.mark.parametrize("attr", ["_onSuccess", "_onFailure", "_post", "_onHalted"])
    def test_bad_script_fails_the_load(self, factory, attr, script):
        with pytest.raises(ValueError) as exc:
            one(factory, f'<Leaf name="arm" {attr}="{script}"/>')
        assert attr in str(exc.value) and "arm" in str(exc.value)

    def test_bad_script_on_a_subtree_element(self, factory):
        with pytest.raises(ValueError, match="_post"):
            load(factory, '<SubTree ID="sub" _post="oops"/>', Blackboard(), sub='<Leaf/>')

    def test_compile_script_directly(self):
        assert compile_script("a := 1; b += a").targets == ("a", "b")
        with pytest.raises(ExpressionError):
            compile_script("a")


# ── 4. Python API ─────────────────────────────────────────────────────────────

class TestApi:
    def test_set_postcondition_validates(self):
        node = Leaf("n", NodeConfig(blackboard=Blackboard()))
        with pytest.raises(TypeError):
            node.set_postcondition("_onSuccess", "a := 1")  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            node.set_postcondition(PostCond.POST, 42)       # type: ignore[arg-type]
        with pytest.raises(ExpressionError):
            node.set_postcondition(PostCond.POST, "a")

    def test_none_removes(self):
        bb = Blackboard()
        node = Leaf("n", NodeConfig(blackboard=bb))
        node.set_postcondition(PostCond.POST, "a := 1")
        node.set_postcondition(PostCond.POST, None)
        assert node.postconditions == {}
        node.execute_tick()
        assert not bb.has("a")

    def test_callable_postcondition(self):
        calls = []
        node = Leaf("n", NodeConfig(blackboard=Blackboard()))
        node.set_postcondition(PostCond.ON_SUCCESS, lambda n: calls.append(n.name))
        node.execute_tick()
        assert calls == ["n"]

    def test_failing_callable_is_wrapped(self):
        node = Leaf("n", NodeConfig(blackboard=Blackboard()))
        node.set_postcondition(PostCond.POST, lambda n: 1 / 0)
        with pytest.raises(PostconditionError, match="_post") as exc:
            node.execute_tick()
        assert exc.value.key == ""


class TestTreeBuilder:
    def test_builder_methods(self):
        bb = Blackboard()
        bb.set("log", "")
        tree = (TreeBuilder(blackboard=bb)
                .sequence("root")
                    .action("ok", lambda: True).on_success("a := 1").post("log := log + 'p'")
                    .action("bad", lambda: False).on_failure("b := 1").post("log := log + 'q'")
                .end()
                .build())
        assert tree.root.execute_tick() is F
        assert bb.get("a") == 1 and bb.get("b") == 1 and bb.get("log") == "pq"

    def test_builder_on_halted(self):
        bb = Blackboard()
        tree = (TreeBuilder(blackboard=bb)
                .sequence("root")
                    .action("busy", lambda: NodeStatus.RUNNING).on_halted("h := 1")
                .end()
                .build())
        assert tree.root.execute_tick() is R
        tree.root.halt()
        assert bb.get("h") == 1

    def test_builder_on_a_scope_opener(self):
        bb = Blackboard()
        tree = (TreeBuilder(blackboard=bb)
                .sequence("root").on_success("done := true")
                    .action("ok", lambda: True)
                .end()
                .build())
        tree.root.execute_tick()
        assert bb.get("done") is True

    def test_builder_bad_script_fails_immediately(self):
        with pytest.raises(ExpressionError):
            TreeBuilder(blackboard=Blackboard()).action("x", lambda: True).on_success("x")

    def test_builder_needs_a_node(self):
        with pytest.raises(RuntimeError, match="_onSuccess"):
            TreeBuilder().on_success("a := 1")

    def test_builder_names_do_not_shadow_anything(self):
        for name in ("on_success", "on_failure", "post", "on_halted"):
            assert callable(getattr(TreeBuilder, name))


class TestHaltSurvivesAFailingOnHalted:
    """A failing _onHalted must not leave siblings RUNNING; the error is still raised."""

    def _running(self, name):
        from bteng.core.node import NodeStatus as NS
        from bteng.nodes.leaf.action import ActionNode

        class Busy(ActionNode):
            def tick(self):
                return NS.RUNNING

        return Busy(name)

    def test_every_child_is_halted_then_the_error_propagates(self):
        from bteng.core.node import NodeStatus as NS, PostCond, PostconditionError
        from bteng.nodes.control.parallel import ParallelNode

        bad, good = self._running("bad"), self._running("good")
        bad.set_postcondition(PostCond.ON_HALTED, "missing = 1")
        parent = ParallelNode("p", children=[bad, good])
        assert parent.execute_tick() == NS.RUNNING
        with pytest.raises(PostconditionError):
            parent.halt()
        assert bad.status == NS.IDLE
        assert good.status == NS.IDLE, "the sibling after the failing child was halted"
        assert parent.status == NS.IDLE

    def test_decorator_resets_itself_even_if_its_child_raises(self):
        from bteng.core.node import NodeStatus as NS, PostCond, PostconditionError
        from bteng.nodes.decorators.inverter import Inverter

        bad = self._running("bad")
        bad.set_postcondition(PostCond.ON_HALTED, "missing = 1")
        deco = Inverter("i", child=bad)
        deco.execute_tick()
        with pytest.raises(PostconditionError):
            deco.halt()
        assert deco.status == NS.IDLE and bad.status == NS.IDLE


def test_tree_builder_rate_controller():
    from bteng import NodeStatus as NS, TreeBuilder
    from bteng.nodes.decorators.rate_controller import RateController

    tree = (TreeBuilder().rate_controller(hz=10.0, name="rc")
            .action("a", lambda: NS.SUCCESS).end().build())
    assert isinstance(tree.root, RateController)
    with pytest.raises(ValueError, match="positive"):
        TreeBuilder().rate_controller(hz=0)
