"""The BehaviorTree.CPP v4 standard nodes added in 0.4.0.

SequenceWithMemory, IfThenElse, WhileDoElse, Repeat, KeepRunningUntilFailure,
RunOnce, Delay and Sleep — semantics matched to BTEng Rust (which follows
BehaviorTree.CPP), plus default registration of the built-in leaves.
"""

from __future__ import annotations

from typing import List

import pytest

from bteng import (
    Delay, IfThenElse, KeepRunningUntilFailure, Repeat, RunOnce, SequenceWithMemory,
    Sleep, WhileDoElse,
)
from bteng.blackboard.blackboard import Blackboard
from bteng.core.node import NodeConfig, NodeStatus, PreCond
from bteng.factory.factory import NodeFactory
from bteng.nodes.leaf.action import ActionNode
from bteng.xml_parser.parser import XMLTreeParser

S, F, R, K = NodeStatus.SUCCESS, NodeStatus.FAILURE, NodeStatus.RUNNING, NodeStatus.SKIPPED


class Script(ActionNode):
    """Returns the scripted statuses in order (the last one repeats); counts ticks."""

    def __init__(self, name: str = "script", statuses: List[NodeStatus] = (S,), config=None):
        super().__init__(name, config)
        self.statuses = list(statuses)
        self.ticks = 0
        self.halts = 0

    def tick(self) -> NodeStatus:
        status = self.statuses[min(self.ticks, len(self.statuses) - 1)]
        self.ticks += 1
        return status

    def _on_halt(self) -> None:
        self.halts += 1


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t


def skipped(name: str = "skipped") -> Script:
    node = Script(name)
    node.set_precondition(PreCond.SKIP_IF, lambda n: True)
    return node


def doc(body: str) -> str:
    return f'<root BTEng_format="1.0"><BehaviorTree ID="m">{body}</BehaviorTree></root>'


@pytest.fixture
def factory() -> NodeFactory:
    f = NodeFactory()
    f.register(Script, "Script")
    return f


def parse(factory, body, blackboard=None):
    return XMLTreeParser(factory=factory).parse_string(doc(body), blackboard=blackboard)


# ── SequenceWithMemory ───────────────────────────────────────────────────────


class TestSequenceWithMemory:
    def test_a_failure_is_retried_without_rerunning_earlier_children(self):
        a, b = Script("a"), Script("b", [F, S])
        seq = SequenceWithMemory(children=[a, b])
        assert seq.execute_tick() == F
        assert seq.execute_tick() == S
        assert (a.ticks, b.ticks) == (1, 2), "a succeeded once and must not run again"

    def test_after_success_the_next_activation_starts_over(self):
        a, b = Script("a"), Script("b")
        seq = SequenceWithMemory(children=[a, b])
        assert seq.execute_tick() == S
        assert seq.execute_tick() == S
        assert (a.ticks, b.ticks) == (2, 2)

    def test_running_resumes_at_the_same_child(self):
        a, b = Script("a"), Script("b", [R, S])
        seq = SequenceWithMemory(children=[a, b])
        assert seq.execute_tick() == R
        assert seq.execute_tick() == S
        assert a.ticks == 1

    def test_halt_while_running_clears_the_memory(self):
        a, b = Script("a"), Script("b", [R])
        seq = SequenceWithMemory(children=[a, b])
        assert seq.execute_tick() == R
        seq.halt()
        seq.execute_tick()
        assert a.ticks == 2, "a fresh activation after a halt starts at the first child"

    def test_all_children_skipped_is_skipped(self):
        assert SequenceWithMemory(children=[skipped(), skipped()]).execute_tick() == K

    @pytest.mark.parametrize("tag", ["SequenceWithMemory", "SequenceStar"])
    def test_xml_names(self, factory, tag):
        root = parse(factory, f"<{tag}><Script/><Script/></{tag}>")
        assert isinstance(root, SequenceWithMemory)
        assert root.execute_tick() == S


# ── IfThenElse / WhileDoElse ─────────────────────────────────────────────────


class TestIfThenElse:
    @pytest.mark.parametrize("cond, ran", [(S, "then"), (F, "else")])
    def test_condition_chooses_the_branch(self, cond, ran):
        c, then, els = Script("c", [cond]), Script("then", [S]), Script("else", [F])
        node = IfThenElse(children=[c, then, els])
        assert node.execute_tick() == (S if ran == "then" else F)
        assert (then.ticks, els.ticks) == ((1, 0) if ran == "then" else (0, 1))

    def test_failed_condition_without_else_fails(self):
        then = Script("then")
        assert IfThenElse(children=[Script("c", [F]), then]).execute_tick() == F
        assert then.ticks == 0

    def test_the_choice_sticks_while_the_branch_runs(self):
        c, then, els = Script("c", [S, F]), Script("then", [R, R, S]), Script("else")
        node = IfThenElse(children=[c, then, els])
        assert [node.execute_tick() for _ in range(3)] == [R, R, S]
        assert c.ticks == 1, "the condition is not re-checked once a branch was chosen"
        assert els.ticks == 0

    def test_running_condition_runs_no_branch(self):
        then = Script("then")
        assert IfThenElse(children=[Script("c", [R]), then]).execute_tick() == R
        assert then.ticks == 0

    def test_skipped_condition_is_skipped(self):
        then = Script("then")
        assert IfThenElse(children=[skipped(), then]).execute_tick() == K
        assert then.ticks == 0

    @pytest.mark.parametrize("tag", ["IfThenElse", "WhileDoElse"])
    @pytest.mark.parametrize("n", [1, 4])
    def test_xml_child_count_is_checked_at_load(self, factory, tag, n):
        with pytest.raises(ValueError, match="2 or 3 children"):
            parse(factory, f"<{tag}>{'<Script/>' * n}</{tag}>")


class TestWhileDoElse:
    def test_condition_is_rechecked_and_a_flip_halts_the_running_branch(self):
        c = Script("c", [S, S, F])
        then, els = Script("then", [R]), Script("else", [R])
        node = WhileDoElse(children=[c, then, els])
        assert [node.execute_tick() for _ in range(3)] == [R, R, R]
        assert c.ticks == 3
        assert then.ticks == 2 and then.halts == 1, "then was halted when c flipped"
        assert els.ticks == 1

    def test_failed_condition_without_else_halts_then_and_fails(self):
        then = Script("then", [R])
        node = WhileDoElse(children=[Script("c", [S, F]), then])
        assert node.execute_tick() == R
        assert node.execute_tick() == F
        assert then.halts == 1

    def test_branch_result_settles_the_node(self):
        node = WhileDoElse(children=[Script("c", [S]), Script("then", [S])])
        assert node.execute_tick() == S


# ── Repeat ───────────────────────────────────────────────────────────────────


class TestRepeat:
    def test_one_cycle_per_tick_until_num_cycles(self):
        child = Script()
        node = Repeat(child=child, num_cycles=3)
        assert [node.execute_tick() for _ in range(3)] == [R, R, S]
        assert child.ticks == 3

    def test_failure_ends_it(self):
        assert Repeat(child=Script(statuses=[F]), num_cycles=3).execute_tick() == F

    def test_zero_cycles_succeeds_without_running_the_child(self):
        child = Script()
        assert Repeat(child=child, num_cycles=0).execute_tick() == S
        assert child.ticks == 0

    def test_negative_repeats_until_the_child_fails(self):
        node = Repeat(child=Script(statuses=[S, S, S, S, F]), num_cycles=-1)
        assert [node.execute_tick() for _ in range(5)] == [R, R, R, R, F]

    def test_skipped_child_is_skipped(self):
        assert Repeat(child=skipped(), num_cycles=2).execute_tick() == K

    def test_count_restarts_on_a_new_activation(self):
        child = Script()
        node = Repeat(child=child, num_cycles=2)
        assert [node.execute_tick() for _ in range(4)] == [R, S, R, S]

    def test_xml_literal_and_blackboard(self, factory):
        assert isinstance(parse(factory, '<Repeat num_cycles="2"><Script/></Repeat>'), Repeat)
        bb = Blackboard.create()
        bb.set("laps", 2)
        root = parse(factory, '<Repeat num_cycles="{laps}"><Script/></Repeat>', blackboard=bb)
        assert [root.execute_tick() for _ in range(2)] == [R, S]

    def test_xml_bad_literal_fails_the_load(self, factory):
        with pytest.raises(ValueError, match="expected an integer"):
            parse(factory, '<Repeat num_cycles="many"><Script/></Repeat>')


# ── KeepRunningUntilFailure ──────────────────────────────────────────────────


class TestKeepRunningUntilFailure:
    def test_runs_until_the_child_fails(self):
        node = KeepRunningUntilFailure(child=Script(statuses=[S, R, S, F]))
        assert [node.execute_tick() for _ in range(4)] == [R, R, R, F]

    def test_skipped_passes_through(self):
        assert KeepRunningUntilFailure(child=skipped()).execute_tick() == K


# ── RunOnce ──────────────────────────────────────────────────────────────────


class TestRunOnce:
    def test_runs_once_then_skips(self):
        child = Script()
        node = RunOnce(child=child)
        assert [node.execute_tick() for _ in range(3)] == [S, K, K]
        assert child.ticks == 1

    def test_then_skip_false_replays_the_first_result(self):
        node = RunOnce(child=Script(statuses=[F]), then_skip=False)
        assert [node.execute_tick() for _ in range(3)] == [F, F, F]

    def test_running_is_not_done_yet(self):
        node = RunOnce(child=Script(statuses=[R, S]))
        assert [node.execute_tick() for _ in range(3)] == [R, S, K]

    def test_a_halt_does_not_rearm_it_but_reset_node_does(self):
        child = Script()
        node = RunOnce(child=child)
        node.execute_tick()
        node.halt()
        assert node.execute_tick() == K
        node.reset_node()
        assert node.execute_tick() == S
        assert child.ticks == 2

    def test_xml(self, factory):
        root = parse(factory, '<RunOnce then_skip="false"><Script/></RunOnce>')
        assert [root.execute_tick() for _ in range(2)] == [S, S]

    def test_xml_bad_bool_fails_the_load(self, factory):
        with pytest.raises(ValueError, match="true or false"):
            parse(factory, '<RunOnce then_skip="maybe"><Script/></RunOnce>')


# ── Delay ────────────────────────────────────────────────────────────────────


class TestDelay:
    def test_waits_then_ticks_the_child(self):
        clock, child = Clock(), Script()
        node = Delay(child=child, delay=0.1, clock=clock)
        assert node.execute_tick() == R
        clock.t = 0.05
        assert node.execute_tick() == R
        assert child.ticks == 0
        clock.t = 0.1
        assert node.execute_tick() == S
        assert child.ticks == 1

    def test_rearms_after_the_child_settles(self):
        clock = Clock()
        node = Delay(child=Script(), delay=0.1, clock=clock)
        node.execute_tick()
        clock.t = 0.1
        assert node.execute_tick() == S
        assert node.execute_tick() == R, "a new activation waits again"

    def test_xml_delay_msec_is_milliseconds(self, factory):
        root = parse(factory, '<Delay delay_msec="100"><Script/></Delay>')
        clock = Clock()
        root._clock = clock
        assert root.execute_tick() == R
        clock.t = 0.099
        assert root.execute_tick() == R
        clock.t = 0.1
        assert root.execute_tick() == S

    def test_xml_negative_fails_the_load(self, factory):
        with pytest.raises(ValueError, match="negative"):
            parse(factory, '<Delay delay_msec="-1"><Script/></Delay>')


# ── Sleep ────────────────────────────────────────────────────────────────────


class TestSleep:
    @pytest.mark.parametrize("attr", ["msec", "duration"])
    def test_running_for_milliseconds_then_success(self, factory, attr):
        root = parse(factory, f'<Sleep {attr}="100"/>')
        clock = Clock()
        root._clock = clock
        assert root.execute_tick() == R
        clock.t = 0.099
        assert root.execute_tick() == R
        clock.t = 0.1
        assert root.execute_tick() == S
        clock.t = 0.2
        assert root.execute_tick() == R, "re-armed for the next activation"

    def test_blackboard_value_is_milliseconds(self, factory):
        bb = Blackboard.create()
        bb.set("wait_ms", 50)
        root = parse(factory, '<Sleep msec="{wait_ms}"/>', blackboard=bb)
        clock = Clock()
        root._clock = clock
        assert root.execute_tick() == R
        clock.t = 0.05
        assert root.execute_tick() == S

    def test_zero_or_absent_succeeds_at_once(self, factory):
        assert parse(factory, '<Sleep msec="0"/>').execute_tick() == S
        assert parse(factory, "<Sleep/>").execute_tick() == S

    def test_both_names_fail_the_load(self, factory):
        with pytest.raises(ValueError, match="either msec or duration"):
            parse(factory, '<Sleep msec="1" duration="1"/>')

    @pytest.mark.parametrize("value", ["-5", "soon"])
    def test_bad_literal_fails_the_load(self, factory, value):
        with pytest.raises(ValueError, match="non-negative number of milliseconds"):
            parse(factory, f'<Sleep msec="{value}"/>')

    def test_halt_rearms(self):
        clock = Clock()
        node = Sleep(config=NodeConfig(params={"msec": 100}), clock=clock)
        assert node.execute_tick() == R
        node.halt()
        clock.t = 0.1
        assert node.execute_tick() == R, "a halted sleep starts its wait again"


# ── Default registration ─────────────────────────────────────────────────────


class TestBuiltinsAreRegistered:
    @pytest.mark.parametrize("tag, status", [
        ("AlwaysSuccess", S), ("AlwaysFailure", F), ("AlwaysRunning", R),
    ])
    def test_status_leaves_need_no_registration(self, tag, status):
        root = XMLTreeParser(factory=NodeFactory()).parse_string(doc(f"<{tag}/>"))
        assert root.execute_tick() == status

    @pytest.mark.parametrize("key_attr", ["output_key", "key"])
    def test_set_blackboard_accepts_the_btcpp_and_the_bteng_port(self, key_attr):
        bb = Blackboard.create()
        root = XMLTreeParser(factory=NodeFactory()).parse_string(
            doc(f'<Sequence><SetBlackboard {key_attr}="speed" value="0.5"/>'
                f'<CheckBlackboard key="speed"/></Sequence>'),
            blackboard=bb,
        )
        assert root.execute_tick() == S
        assert bb.get("speed") == "0.5"

    def test_retry_node_alias(self, factory):
        root = parse(factory, '<RetryNode num_attempts="2"><Script/></RetryNode>')
        assert root.execute_tick() == S

    def test_registering_the_same_class_again_stays_silent(self, caplog):
        from bteng.nodes.leaf.builtins import SetBlackboard

        f = NodeFactory()
        with caplog.at_level("WARNING"):
            f.register(SetBlackboard, "SetBlackboard")
        assert "overwritten" not in caplog.text


# ── Every standard node passes the executor's port validation ────────────────
# The tests above build trees straight from the parser, which skips
# Tree.validate(); a defaultless synonym port then looked required and
# TreeExecutor.set_tree() rejected <Sleep msec>, <SetBlackboard output_key>, ...


@pytest.mark.parametrize("body", [
    '<Sleep msec="5"/>', '<Sleep duration="5"/>', "<Sleep/>",
    '<SetBlackboard output_key="a" value="1"/>', '<SetBlackboard key="a" value="1"/>',
    '<Sequence><SetBlackboard key="a" value="1"/><CheckBlackboard key="a"/></Sequence>',
    "<AlwaysSuccess/>", "<AlwaysFailure/>",
    "<SequenceWithMemory><AlwaysSuccess/></SequenceWithMemory>",
    "<IfThenElse><AlwaysSuccess/><AlwaysSuccess/><AlwaysFailure/></IfThenElse>",
    "<WhileDoElse><AlwaysFailure/><AlwaysFailure/><AlwaysSuccess/></WhileDoElse>",
    '<Repeat num_cycles="2"><AlwaysSuccess/></Repeat>', "<Repeat><AlwaysSuccess/></Repeat>",
    "<KeepRunningUntilFailure><AlwaysFailure/></KeepRunningUntilFailure>",
    "<RunOnce><AlwaysSuccess/></RunOnce>", '<RunOnce then_skip="false"><AlwaysSuccess/></RunOnce>',
    '<Delay delay_msec="1"><AlwaysSuccess/></Delay>', "<Delay><AlwaysSuccess/></Delay>",
    '<Timeout msec="50"><AlwaysSuccess/></Timeout>', '<Timeout duration="50"><AlwaysSuccess/></Timeout>',
    '<RetryNode num_attempts="2"><AlwaysSuccess/></RetryNode>',
])
def test_runs_through_the_executor(body):
    from bteng import TreeExecutor
    from bteng.core.tree import Tree, TreeMetadata

    root = XMLTreeParser(factory=NodeFactory()).parse_string(doc(body), blackboard=Blackboard.create(f"exec_{abs(hash(body))}"))
    executor = TreeExecutor()
    executor.set_tree(Tree(TreeMetadata(id="m"), root))  # runs validate_tree
    assert executor.tick_until_result(max_ticks=200) in (S, F)


@pytest.mark.parametrize("params, given", [({"value": "1"}, "none"), ({"value": "1", "key": "a", "output_key": "a"}, "key")])
def test_set_blackboard_needs_exactly_one_key_port(params, given):
    from bteng.core.validation import validate_node
    from bteng.nodes.leaf.builtins import SetBlackboard

    errors = validate_node(SetBlackboard("s", NodeConfig(params=params)))
    assert len(errors) == 1 and "exactly one of output_key, key" in errors[0].message
    assert given in errors[0].message
