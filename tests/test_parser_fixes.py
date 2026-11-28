"""Regression tests for XMLTreeParser fixes.

Covers:
  - F1  Output/inout ports declared in Python (provided_ports) are honoured by
        the parser even without a hand-written <TreeNodesModel>.
  - F8  Parser instance state (tree index + document port model) no longer leaks
        between documents; a duplicate <BehaviorTree ID> is an error.
  - F7  parse_*_to_registry() no longer swallows per-tree build failures.
  - F12 Numeric XML attributes are validated with an error naming the element,
        the attribute and the offending value.
"""
from __future__ import annotations

import logging
from typing import List

import pytest

from bteng.blackboard.blackboard import Blackboard
from bteng.core.node import (
    BidirectionalPort, InputPort, NodeStatus, OutputPort, PortDefinition,
)
from bteng.factory.factory import NodeFactory
from bteng.nodes.leaf.action import ActionNode
from bteng.xml_parser.parser import XMLTreeParser


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures / helpers
# ─────────────────────────────────────────────────────────────────────────────

class Producer(ActionNode):
    """Declares an output port in Python only — no <TreeNodesModel> anywhere."""

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        return [InputPort("target"), OutputPort("result")]

    def tick(self) -> NodeStatus:
        self.wrote = self.set_output("result", 42)
        return NodeStatus.SUCCESS


class Accumulator(ActionNode):
    """Declares a bidirectional (INOUT) port."""

    @classmethod
    def provided_ports(cls) -> List[PortDefinition]:
        return [BidirectionalPort("counter")]

    def tick(self) -> NodeStatus:
        self.set_output("counter", (self.get_input("counter") or 0) + 1)
        return NodeStatus.SUCCESS


class Plain(ActionNode):
    """Declares no ports at all."""

    def tick(self) -> NodeStatus:
        return NodeStatus.SUCCESS


@pytest.fixture
def factory():
    """A private factory so these tests never disturb the global singleton."""
    f = NodeFactory()
    f.register(Producer, "Producer")
    f.register(Accumulator, "Accumulator")
    f.register(Plain, "Plain")
    return f


def _parse(factory, xml, tree_id=None, blackboard=None):
    return XMLTreeParser(factory=factory).parse_string(
        xml, tree_id=tree_id, blackboard=blackboard
    )


def _first_child(root):
    return root.get_children()[0]


# ─────────────────────────────────────────────────────────────────────────────
# F1: output ports declared in Python were silently dropped
# ─────────────────────────────────────────────────────────────────────────────

PRODUCER_XML = (
    '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
    '<Producer target="{goal}" result="{reading}"/>'
    '</Sequence></BehaviorTree></root>'
)


class TestF1ManifestPortDirections:
    def test_declared_output_port_lands_in_output_ports(self, factory):
        node = _first_child(_parse(factory, PRODUCER_XML))
        assert node.config.output_ports == {"result": "reading"}
        assert node.config.input_ports == {"target": "goal"}
        assert "result" not in node.config.input_ports

    def test_output_port_value_reaches_the_blackboard(self, factory):
        """The whole point: set_output() used to return False and lose the value."""
        bb = Blackboard.create()
        node = _first_child(_parse(factory, PRODUCER_XML, blackboard=bb))

        assert node.execute_tick() == NodeStatus.SUCCESS
        assert node.wrote is True
        assert bb.get("reading") == 42

    def test_generic_node_tag_also_resolves_directions(self, factory):
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Node type="Producer" result="{reading}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.output_ports == {"result": "reading"}

    def test_undeclared_attribute_still_defaults_to_input(self, factory):
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Plain whatever="{key}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.input_ports == {"whatever": "key"}
        assert node.config.output_ports == {}

    def test_literal_attribute_is_still_a_param(self, factory):
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Producer result="not_a_ref"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.params["result"] == "not_a_ref"
        assert node.config.output_ports == {}


class TestF1InoutPorts:
    def test_python_inout_port_lands_in_both_maps(self, factory):
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Accumulator counter="{c}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.input_ports == {"counter": "c"}
        assert node.config.output_ports == {"counter": "c"}

    def test_inout_port_round_trips_through_the_blackboard(self, factory):
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Accumulator counter="{c}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        bb = Blackboard.create()
        bb.set("c", 4)
        node = _first_child(_parse(factory, xml, blackboard=bb))
        node.execute_tick()
        assert bb.get("c") == 5

    def test_inout_port_tag_in_tree_nodes_model(self, factory):
        """<inout_port> is what export_node_models_xml() emits for INOUT."""
        xml = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Plain"><inout_port name="slot"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Plain slot="{s}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.input_ports == {"slot": "s"}
        assert node.config.output_ports == {"slot": "s"}

    def test_exported_model_round_trips(self, factory):
        """The factory's own export must parse back to the same directions."""
        model = factory.export_node_models_xml()
        xml = (
            '<root BTEng_format="1.0">' + model +
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Accumulator counter="{c}"/><Producer result="{r}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        acc, prod = _parse(factory, xml).get_children()
        assert acc.config.input_ports == {"counter": "c"}
        assert acc.config.output_ports == {"counter": "c"}
        assert prod.config.output_ports == {"result": "r"}
        assert prod.config.input_ports == {}


class TestF1ExplicitModelWins:
    def test_tree_nodes_model_overrides_manifest_output(self, factory):
        """An explicit declaration beats provided_ports(), both directions."""
        xml = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Producer"><input_port name="result"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Producer result="{reading}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.input_ports == {"result": "reading"}
        assert node.config.output_ports == {}

    def test_tree_nodes_model_overrides_manifest_input(self, factory):
        xml = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Producer"><output_port name="target"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Producer target="{goal}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.output_ports == {"target": "goal"}
        assert node.config.input_ports == {}

    def test_attribute_absent_from_the_model_falls_back_to_manifest(self, factory):
        """A partial <TreeNodesModel> entry must not mask the other ports."""
        xml = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Producer"><input_port name="target"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Producer target="{goal}" result="{reading}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(_parse(factory, xml))
        assert node.config.input_ports == {"target": "goal"}
        assert node.config.output_ports == {"result": "reading"}

    def test_seeded_port_model_still_honoured(self, factory):
        """bteng_nav2 seeds parser._port_model before parsing; keep that working."""
        parser = XMLTreeParser(factory=factory)
        parser._port_model.update({"Plain": {"out": "output_port"}})
        xml = (
            '<root BTEng_format="1.0"><BehaviorTree ID="main"><Sequence name="root">'
            '<Plain out="{o}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(parser.parse_string(xml))
        assert node.config.output_ports == {"out": "o"}

    def test_document_model_beats_seeded_model(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser._port_model.update({"Plain": {"out": "output_port"}})
        xml = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Plain"><input_port name="out"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="main"><Sequence name="root">'
            '<Plain out="{o}"/>'
            '</Sequence></BehaviorTree></root>'
        )
        node = _first_child(parser.parse_string(xml))
        assert node.config.input_ports == {"out": "o"}
        assert node.config.output_ports == {}


# ─────────────────────────────────────────────────────────────────────────────
# F8: parser instance state leaked between documents
# ─────────────────────────────────────────────────────────────────────────────

DOC_A = (
    '<root BTEng_format="1.0">'
    '<BehaviorTree ID="a"><Sequence name="a_root"><Plain/></Sequence></BehaviorTree>'
    '<BehaviorTree ID="helper"><Sequence name="helper_root"><Plain/></Sequence></BehaviorTree>'
    '</root>'
)
DOC_B = (
    '<root BTEng_format="1.0">'
    '<BehaviorTree ID="b"><Sequence name="b_root"><Plain/></Sequence></BehaviorTree>'
    '</root>'
)


class TestF8DocumentIsolation:
    def test_second_document_gets_its_own_root(self, factory):
        parser = XMLTreeParser(factory=factory)
        assert parser.parse_string(DOC_A).name == "a_root"
        assert parser.parse_string(DOC_B).name == "b_root"

    def test_subtree_does_not_resolve_across_documents(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string(DOC_A)

        leaky = (
            '<root BTEng_format="1.0"><BehaviorTree ID="b"><Sequence name="b_root">'
            '<SubTree ID="helper"/>'
            '</Sequence></BehaviorTree></root>'
        )
        with pytest.raises(KeyError, match="helper"):
            parser.parse_string(leaky)

    def test_tree_id_from_first_document_is_gone(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string(DOC_A)
        with pytest.raises(KeyError, match="'a'"):
            parser.parse_string(DOC_B, tree_id="a")

    def test_port_model_from_first_document_does_not_leak(self, factory):
        parser = XMLTreeParser(factory=factory)
        doc1 = (
            '<root BTEng_format="1.0">'
            '<TreeNodesModel>'
            '<Action ID="Plain"><output_port name="out"/></Action>'
            '</TreeNodesModel>'
            '<BehaviorTree ID="t"><Sequence name="r"><Plain out="{o}"/></Sequence></BehaviorTree>'
            '</root>'
        )
        first = _first_child(parser.parse_string(doc1))
        assert first.config.output_ports == {"out": "o"}

        doc2 = (
            '<root BTEng_format="1.0">'
            '<BehaviorTree ID="t"><Sequence name="r"><Plain out="{o}"/></Sequence></BehaviorTree>'
            '</root>'
        )
        second = _first_child(parser.parse_string(doc2))
        assert second.config.output_ports == {}
        assert second.config.input_ports == {"out": "o"}

    def test_registry_parse_also_resets(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string(DOC_A)
        registry = parser.parse_string_to_registry(DOC_B)
        assert registry.ids() == ["b"]

    def test_reuse_after_a_failed_parse(self, factory):
        """A raised parse must not leave the instance poisoned."""
        parser = XMLTreeParser(factory=factory)
        with pytest.raises(ValueError):
            parser.parse_string(
                '<root BTEng_format="1.0"><BehaviorTree ID="x"><Nope/></BehaviorTree></root>'
            )
        assert parser.parse_string(DOC_B).name == "b_root"


class TestF8DuplicateTreeId:
    DUP = (
        '<root BTEng_format="1.0">'
        '<BehaviorTree ID="t"><Sequence name="first"><Plain/></Sequence></BehaviorTree>'
        '<BehaviorTree ID="t"><Sequence name="second"><Plain/></Sequence></BehaviorTree>'
        '</root>'
    )

    def test_duplicate_id_raises_naming_the_id(self, factory):
        with pytest.raises(ValueError, match="t"):
            _parse(factory, self.DUP)

    def test_duplicate_id_message_says_duplicate(self, factory):
        with pytest.raises(ValueError) as exc:
            _parse(factory, self.DUP)
        assert "Duplicate" in str(exc.value)
        assert "'t'" in str(exc.value)

    def test_duplicate_id_raises_in_registry_parse_too(self, factory):
        with pytest.raises(ValueError, match="Duplicate"):
            XMLTreeParser(factory=factory).parse_string_to_registry(self.DUP)

    def test_distinct_ids_are_fine(self, factory):
        ok = (
            '<root BTEng_format="1.0">'
            '<BehaviorTree ID="t1"><Sequence name="first"><Plain/></Sequence></BehaviorTree>'
            '<BehaviorTree ID="t2"><Sequence name="second"><Plain/></Sequence></BehaviorTree>'
            '</root>'
        )
        assert _parse(factory, ok, tree_id="t2").name == "second"


# ─────────────────────────────────────────────────────────────────────────────
# F7: parse_*_to_registry() swallowed every per-tree error
# ─────────────────────────────────────────────────────────────────────────────

MIXED_XML = (
    '<root BTEng_format="1.0">'
    '<BehaviorTree ID="good"><Sequence name="g"><Plain/></Sequence></BehaviorTree>'
    '<BehaviorTree ID="typo"><Sequence name="t"><Plani/></Sequence></BehaviorTree>'
    '<BehaviorTree ID="two_roots"><Plain/><Plain/></BehaviorTree>'
    '<BehaviorTree ID="also_good"><Sequence name="ag"><Plain/></Sequence></BehaviorTree>'
    '</root>'
)


class TestF7RegistryErrorsSurfaced:
    def test_good_trees_are_still_registered(self, factory):
        registry = XMLTreeParser(factory=factory).parse_string_to_registry(MIXED_XML)
        assert set(registry.ids()) == {"good", "also_good"}

    def test_one_bad_tree_does_not_raise(self, factory):
        """Non-raising by contract: a bad tree must not kill the whole registry."""
        parser = XMLTreeParser(factory=factory)
        registry = parser.parse_string_to_registry(MIXED_XML)
        assert registry.get("good") is not None

    def test_failures_are_recorded_with_tree_id_and_exception(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string_to_registry(MIXED_XML)

        failed = dict(parser.registry_errors)
        assert set(failed) == {"typo", "two_roots"}
        assert all(isinstance(e, Exception) for e in failed.values())
        assert "Plani" in str(failed["typo"])
        assert "one root child" in str(failed["two_roots"])

    def test_failures_are_logged_as_warnings(self, factory, caplog):
        parser = XMLTreeParser(factory=factory)
        with caplog.at_level(logging.WARNING, logger="bteng.xml_parser.parser"):
            parser.parse_string_to_registry(MIXED_XML)

        messages = [r.getMessage() for r in caplog.records]
        assert any("typo" in m for m in messages)
        assert any("two_roots" in m for m in messages)

    def test_registry_errors_empty_on_a_clean_document(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string_to_registry(DOC_A)
        assert parser.registry_errors == []

    def test_registry_errors_are_reset_between_parses(self, factory):
        parser = XMLTreeParser(factory=factory)
        parser.parse_string_to_registry(MIXED_XML)
        assert parser.registry_errors
        parser.parse_string_to_registry(DOC_A)
        assert parser.registry_errors == []

    def test_tree_gets_its_own_child_scope_of_the_blackboard(self, factory):
        """What the docstring now claims: a child scope, not the shared board."""
        bb = Blackboard.create()
        bb.set("shared", "visible")
        registry = XMLTreeParser(factory=factory).parse_string_to_registry(
            DOC_A, blackboard=bb
        )
        tree_bb = registry.get("a").blackboard
        assert tree_bb is not bb
        assert tree_bb.get("shared") == "visible"       # parent keys fall through
        tree_bb.set("local", 1)
        assert bb.get("local") is None                  # writes stay local


# ─────────────────────────────────────────────────────────────────────────────
# F12: numeric XML attributes had no validation and no context
# ─────────────────────────────────────────────────────────────────────────────

def _tree(body: str) -> str:
    return f'<root BTEng_format="1.0"><BehaviorTree ID="main">{body}</BehaviorTree></root>'


class TestF12NumericValidation:
    @pytest.mark.parametrize(
        "body, tag, attr",
        [
            ('<Parallel success_count="two"><Plain/><Plain/></Parallel>',
             "Parallel", "success_count"),
            ('<Parallel failure_count="1.5"><Plain/><Plain/></Parallel>',
             "Parallel", "failure_count"),
            ('<RetryUntilSuccessful num_attempts="2.5"><Plain/></RetryUntilSuccessful>',
             "RetryUntilSuccessful", "num_attempts"),
            ('<RetryUntilSuccessful num_attempts="x"><Plain/></RetryUntilSuccessful>',
             "RetryUntilSuccessful", "num_attempts"),
            ('<Timeout msec=""><Plain/></Timeout>', "Timeout", "msec"),
            ('<Timeout msec="abc"><Plain/></Timeout>', "Timeout", "msec"),
            ('<Timeout duration="soon"><Plain/></Timeout>', "Timeout", "duration"),
            ('<RateController hz="fast"><Plain/></RateController>',
             "RateController", "hz"),
        ],
    )
    def test_message_names_tag_attribute_and_value(self, factory, body, tag, attr):
        with pytest.raises(ValueError) as exc:
            _parse(factory, _tree(body))
        message = str(exc.value)
        assert f"<{tag} " in message, message
        assert attr in message, message

    def test_integer_attribute_says_integer(self, factory):
        with pytest.raises(ValueError, match="expected an integer"):
            _parse(factory, _tree('<RetryUntilSuccessful num_attempts="2.5"><Plain/></RetryUntilSuccessful>'))

    def test_float_attribute_says_number(self, factory):
        with pytest.raises(ValueError, match="expected a number"):
            _parse(factory, _tree('<Timeout msec=""><Plain/></Timeout>'))

    @pytest.mark.parametrize(
        "body, attr",
        [
            ('<Parallel success_count="{n}"><Plain/><Plain/></Parallel>',
             "success_count"),
            ('<Parallel failure_count="{n}"><Plain/><Plain/></Parallel>',
             "failure_count"),
            ('<RetryUntilSuccessful num_attempts="{n}"><Plain/></RetryUntilSuccessful>', "num_attempts"),
            ('<Timeout duration="{d}"><Plain/></Timeout>', "duration"),
            ('<Timeout msec="{d}"><Plain/></Timeout>', "msec"),
            ('<RateController hz="{rate}"><Plain/></RateController>', "hz"),
        ],
    )
    def test_a_blackboard_ref_binds_as_a_port(self, factory, body, attr):
        """These attributes are declared ports now, re-read every tick, so a
        {ref} resolves against the blackboard instead of being frozen at build
        time. Previously every one of them was rejected as "must be a literal"."""
        node = _parse(factory, _tree(body))
        assert node.config.input_ports.get(attr), node.config.input_ports
        assert attr not in node.config.params


    def test_malformed_brace_form_is_also_rejected_as_non_literal(self, factory):
        with pytest.raises(ValueError, match="literal"):
            _parse(factory, _tree('<RetryUntilSuccessful num_attempts="{a b}"><Plain/></RetryUntilSuccessful>'))

    @pytest.mark.parametrize("hz", ["0", "0.0", "-1", "-0.5"])
    def test_non_positive_hz_is_rejected_at_parse_time(self, factory, hz):
        with pytest.raises(ValueError) as exc:
            _parse(factory, _tree(f'<RateController hz="{hz}"><Plain/></RateController>'))
        message = str(exc.value)
        assert "RateController" in message and "hz" in message, message
        assert "positive" in message, message

    def test_hz_zero_no_longer_builds_a_node_that_dies_later(self, factory):
        """It used to raise ZeroDivisionError from RateController.__init__."""
        with pytest.raises(ValueError):
            _parse(factory, _tree('<RateController hz="0"><Plain/></RateController>'))


class TestF12ValidValuesStillWork:
    def test_positive_hz(self, factory):
        root = _parse(factory, _tree('<RateController hz="10"><Plain/></RateController>'))
        assert root.execute_tick() == NodeStatus.SUCCESS

    def test_thresholds(self, factory):
        root = _parse(
            factory,
            _tree('<Parallel name="p" success_count="2" failure_count="1">'
                  '<Plain/><Plain/></Parallel>'),
        )
        assert root.execute_tick() == NodeStatus.SUCCESS

    def test_negative_success_threshold_is_the_all_children_sentinel(self, factory):
        """-1 is meaningful for Parallel, so only hz rejects non-positive values."""
        root = _parse(
            factory,
            _tree('<Parallel name="p" success_count="-1"><Plain/></Parallel>'),
        )
        assert root.execute_tick() == NodeStatus.SUCCESS

    def test_zero_msec_timeout(self, factory):
        root = _parse(factory, _tree('<Timeout msec="0"><Plain/></Timeout>'))
        assert root is not None

    def test_whitespace_around_a_number_is_tolerated(self, factory):
        root = _parse(factory, _tree('<RetryUntilSuccessful num_attempts=" 3 "><Plain/></RetryUntilSuccessful>'))
        assert root is not None

    def test_retry_and_timeout_defaults_when_attributes_absent(self, factory):
        assert _parse(factory, _tree('<RetryUntilSuccessful><Plain/></RetryUntilSuccessful>')) is not None
        assert _parse(factory, _tree('<Timeout><Plain/></Timeout>')) is not None


# ─────────────────────────────────────────────────────────────────────────────
# Format 1.0: BehaviorTree.CPP names, Timeout in milliseconds, old dialect refused
# ─────────────────────────────────────────────────────────────────────────────


class TestFormat10Document:
    def test_plain_btcpp_document_loads(self, factory):
        xml = ('<root BTCPP_format="4" main_tree_to_execute="main">'
               '<BehaviorTree ID="main"><Plain/></BehaviorTree></root>')
        assert _parse(factory, xml).execute_tick() == NodeStatus.SUCCESS

    def test_bteng_format_1_0_loads(self, factory):
        assert _parse(factory, _tree("<Plain/>")).execute_tick() == NodeStatus.SUCCESS

    def test_unsupported_bteng_format_is_rejected(self, factory):
        xml = '<root BTEng_format="2.0"><BehaviorTree ID="m"><Plain/></BehaviorTree></root>'
        with pytest.raises(ValueError, match="unsupported version"):
            _parse(factory, xml)

    @pytest.mark.parametrize("xml", [
        '<BTEng><Tree ID="m"><Plain/></Tree></BTEng>',
        '<BTEng format_version="1.0"><Tree ID="m"><Plain/></Tree></BTEng>',
        '<root><Tree ID="m"><Plain/></Tree></root>',
        '<root format_version="1.0"><BehaviorTree ID="m"><Plain/></BehaviorTree></root>',
    ])
    def test_old_dialect_is_refused_with_conversion_help(self, factory, xml):
        """Never guessed at: the old dialect's duration="2.5" meant seconds."""
        with pytest.raises(ValueError) as exc:
            _parse(factory, xml)
        message = str(exc.value)
        assert "old BTEng XML format" in message, message
        assert "MILLISECONDS" in message, message

    def test_other_root_element_is_rejected(self, factory):
        with pytest.raises(ValueError, match="must be <root>"):
            _parse(factory, '<trees><BehaviorTree ID="m"><Plain/></BehaviorTree></trees>')

    def test_old_retry_tag_names_its_replacement(self, factory):
        with pytest.raises(ValueError, match="RetryUntilSuccessful"):
            _parse(factory, _tree('<Retry num_attempts="2"><Plain/></Retry>'))

    def test_retry_until_successful_retries(self, factory):
        factory.register(_Fail, "AlwaysFail")
        _Fail.ticks = 0
        root = _parse(factory, _tree(
            '<RetryUntilSuccessful num_attempts="2"><AlwaysFail/></RetryUntilSuccessful>'))
        status = NodeStatus.RUNNING
        for _ in range(10):
            status = root.execute_tick()
            if status != NodeStatus.RUNNING:
                break
        assert status == NodeStatus.FAILURE
        assert _Fail.ticks == 2


class _Fail(ActionNode):
    ticks = 0

    def tick(self):
        type(self).ticks += 1
        return NodeStatus.FAILURE


class TestBuiltinAttributesAreChecked:
    """An unknown attribute on a built-in used to become a param nobody read."""

    def test_btcpp_parallel_count_is_honoured(self, factory):
        root = _parse(factory, _tree(
            '<Parallel success_count="1"><Plain/><Plain/></Parallel>'))
        assert root._raw_threshold_from_port() == 1

    @pytest.mark.parametrize("body, old, new", [
        ('<Parallel success_threshold="1"><Plain/></Parallel>', "success_threshold", "success_count"),
        ('<Parallel failure_threshold="1"><Plain/></Parallel>', "failure_threshold", "failure_count"),
        ('<RetryUntilSuccessful max_attempts="2"><Plain/></RetryUntilSuccessful>',
         "max_attempts", "num_attempts"),
    ])
    def test_renamed_attribute_names_the_new_one(self, factory, body, old, new):
        with pytest.raises(ValueError) as exc:
            _parse(factory, _tree(body))
        assert old in str(exc.value) and new in str(exc.value), str(exc.value)

    @pytest.mark.parametrize("body", [
        '<Sequence foo="1"><Plain/></Sequence>',
        '<Timeout seconds="2"><Plain/></Timeout>',
        '<Inverter msec="1"><Plain/></Inverter>',
    ])
    def test_unknown_attribute_is_an_error(self, factory, body):
        with pytest.raises(ValueError, match="unknown attribute"):
            _parse(factory, _tree(body))

    def test_name_is_always_allowed(self, factory):
        assert _parse(factory, _tree('<Sequence name="s"><Plain/></Sequence>')) is not None


class TestTimeoutMilliseconds:
    def test_duration_literal_is_milliseconds(self, factory):
        root = _parse(factory, _tree('<Timeout duration="2500"><Plain/></Timeout>'))
        assert root._budget() == pytest.approx(2.5)

    def test_msec_is_a_synonym(self, factory):
        root = _parse(factory, _tree('<Timeout msec="2500"><Plain/></Timeout>'))
        assert root._budget() == pytest.approx(2.5)

    def test_blackboard_value_is_milliseconds(self, factory):
        bb = Blackboard.create()
        bb.set("budget_ms", 750)
        root = _parse(factory, _tree('<Timeout duration="{budget_ms}"><Plain/></Timeout>'),
                      blackboard=bb)
        assert root._budget() == pytest.approx(0.75)

    def test_both_spellings_is_an_error(self, factory):
        with pytest.raises(ValueError, match="either duration or msec"):
            _parse(factory, _tree('<Timeout duration="1" msec="1"><Plain/></Timeout>'))

    def test_negative_is_an_error(self, factory):
        with pytest.raises(ValueError, match="negative"):
            _parse(factory, _tree('<Timeout duration="-5"><Plain/></Timeout>'))


class TestAutoremap:
    _DOC = ('<root BTEng_format="1.0" main_tree_to_execute="main">'
            '<BehaviorTree ID="main"><SubTree ID="sub"{attr}/></BehaviorTree>'
            '<BehaviorTree ID="sub"><Plain/></BehaviorTree></root>')

    @pytest.mark.parametrize("attr", ['', ' _autoremap="true"', ' _autoremap="TRUE"',
                                      ' _autoremap="false"', ' _autoremap="nonsense"'])
    def test_any_value_is_accepted(self, factory, attr):
        # 0.4.0: "false" (or anything not truthy) means an isolated subtree; it
        # is no longer refused.  Isolation itself is tested in
        # test_isolation_postconditions.py.
        assert _parse(factory, self._DOC.format(attr=attr)).execute_tick() == NodeStatus.SUCCESS

    def test_autoremap_is_not_allowed_on_other_nodes(self, factory):
        with pytest.raises(ValueError, match="reserved"):
            _parse(factory, _tree('<Plain _autoremap="true"/>'))


class TestMetadataAttributes:
    """_description and _uid are editor metadata (Groot2, BTViz), accepted like BTEng Rust."""

    @pytest.mark.parametrize("body", [
        '<Plain _description="greets the operator"/>',
        '<Sequence _description="main loop" _uid="7"><Plain _uid="8"/></Sequence>',
        '<Timeout duration="100" _description="deadline"><Plain/></Timeout>',
    ])
    def test_accepted_and_not_ports(self, factory, body):
        root = _parse(factory, _tree(body))
        assert "_description" not in root.config.params
        assert "_uid" not in root.config.params

    def test_other_underscore_attributes_still_fail(self, factory):
        with pytest.raises(ValueError):
            _parse(factory, _tree('<Plain _descripton="typo"/>'))
