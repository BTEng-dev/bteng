# BTEng XML Specification

BTEng XML is the **BehaviorTree.CPP v4 format** with a BTEng version number on the root
and a few BTEng extras. A file written for BehaviorTree.CPP or Groot2 loads unchanged, as
long as it only uses node types BTEng has.

> [!IMPORTANT]
> **`Timeout` is in milliseconds.** `<Timeout duration="2500">` is 2.5 seconds. Before
> format 1.0 the same attribute was in seconds; see [Converting old files](#converting-old-files).

## Root Element

```xml
<root BTEng_format="1.0" main_tree_to_execute="main_tree">
  ...
</root>
```

| Attribute | Required | Description |
|-----------|----------|-------------|
| `BTEng_format` | no | BTEng format version. Only `1.0` exists; any other value is an error |
| `BTCPP_format` | no | BehaviorTree.CPP's version attribute; accepted and ignored |
| `main_tree_to_execute` | no | ID of tree to run (default: first `<BehaviorTree>`) |

The root element must be `<root>`.

---

## Tree Definition

```xml
<BehaviorTree ID="my_tree">
  <!-- exactly one root node -->
  <Sequence name="root">
    ...
  </Sequence>
</BehaviorTree>
```

Each `<BehaviorTree>` has exactly one root child. Multiple `<BehaviorTree>` elements are
allowed (subtrees).

---

## Built-in Node Tags

Built-in control nodes and decorators accept only the attributes listed here, plus `name`
and the [preconditions](#preconditions). Any other attribute is an error when the file
loads — a misspelt `success_cuont` fails loudly instead of being ignored.

### Control Nodes

```xml
<Sequence name="optional_label">
  ...children...
</Sequence>

<Fallback name="...">   <!-- also: Selector -->
  ...
</Fallback>

<Parallel success_count="2" failure_count="1">
  ...
</Parallel>

<ReactiveSequence>
  ...
</ReactiveSequence>

<ReactiveFallback>   <!-- also: ReactiveSelector -->
  ...
</ReactiveFallback>

<SequenceWithMemory>   <!-- also: SequenceStar -->
  ...
</SequenceWithMemory>

<IfThenElse>
  <Condition ID="DoorOpen"/>   <!-- 1st child: the condition -->
  <Action ID="DriveThrough"/>  <!-- 2nd: runs on SUCCESS -->
  <Action ID="OpenDoor"/>      <!-- 3rd (optional): runs on FAILURE -->
</IfThenElse>

<WhileDoElse>   <!-- same shape; the condition is re-checked every tick -->
  ...
</WhileDoElse>
```

| Control node | Behaviour |
|---|---|
| `SequenceWithMemory` | Like `Sequence`, but a failure does not rewind: the next activation retries the failed child without re-running the ones that already succeeded |
| `IfThenElse` | The first child decides once: `SUCCESS` runs the second, `FAILURE` the third (or returns `FAILURE` if there is none). The choice sticks while the branch runs |
| `WhileDoElse` | Like `IfThenElse`, but the condition is re-checked every tick; if it flips, the running branch is halted and the other starts |

`IfThenElse` and `WhileDoElse` need 2 or 3 children; any other count fails the load.

`Parallel` attributes:
- `success_count`: integer, any value `<= 0` means all children (default `-1`)
- `failure_count`: integer, default `1`

Both are **input ports** read on every tick, so either may be a literal or a
`{blackboard_ref}`:

```xml
<Parallel success_count="{quorum}" failure_count="1">
  ...
</Parallel>
```

### Decorators

```xml
<Inverter>
  <Action ID="..."/>
</Inverter>

<RetryUntilSuccessful num_attempts="5">
  <Action ID="..."/>
</RetryUntilSuccessful>

<Timeout duration="2500">   <!-- milliseconds; msec="2500" is the same -->
  <Action ID="..."/>
</Timeout>

<Repeat num_cycles="3">   <!-- -1 = forever -->
  <Action ID="..."/>
</Repeat>

<KeepRunningUntilFailure>
  <Action ID="..."/>
</KeepRunningUntilFailure>

<RunOnce then_skip="true">
  <Action ID="..."/>
</RunOnce>

<Delay delay_msec="500">   <!-- milliseconds -->
  <Action ID="..."/>
</Delay>

<RateController hz="10.0">   <!-- BTEng extra, not in BehaviorTree.CPP -->
  <Action ID="..."/>
</RateController>

<ForceSuccess>
  <Action ID="..."/>
</ForceSuccess>

<ForceFailure>
  <Condition ID="..."/>
</ForceFailure>
```

Decorator parameters are **input ports**, re-read on every tick, so a tree can
drive them from the blackboard:

```xml
<RetryUntilSuccessful num_attempts="{max_tries}">
  <Action ID="Navigate"/>
</RetryUntilSuccessful>

<Timeout duration="{deadline_ms}">   <!-- the blackboard value is milliseconds too -->
  <Action ID="Navigate"/>
</Timeout>
```

| Decorator | Port | Also accepts | Unit | Default |
|---|---|---|---|---|
| `RetryUntilSuccessful` | `num_attempts` | (tag alias `RetryNode`) | count | constructor argument |
| `Repeat` | `num_cycles` | — | count; `-1` forever, `0` succeeds at once | `1` |
| `RunOnce` | `then_skip` | — | `true` / `false` | `true` |
| `Timeout` | `duration` | `msec` (BehaviorTree.CPP's name) | **milliseconds** | constructor argument |
| `Delay` | `delay_msec` | — | **milliseconds** | `0` |
| `RateController` | `hz` | — | ticks per second | constructor argument |

| Decorator | Behaviour |
|---|---|
| `Repeat` | Runs the child until it has succeeded `num_cycles` times, one cycle per tick (`RUNNING` in between). A failure ends it with `FAILURE` |
| `KeepRunningUntilFailure` | `RUNNING` while the child succeeds or runs; `FAILURE` once it fails |
| `RunOnce` | Runs the child to completion once; afterwards `SKIPPED`, or with `then_skip="false"` the first result again. A halt does not re-arm it |
| `Delay` | `RUNNING` for `delay_msec`, then ticks the child and returns its status. Never blocks the tick |

Resolution order is blackboard mapping, then a literal XML attribute, then the
constructor argument. A blackboard value that is non-numeric keeps the constructor value
and reports it in `feedback_message` rather than raising mid-tick.

`Timeout` with both `duration` and `msec`, or with a negative value, fails when the file
loads; so does a negative `delay_msec`, a non-integer `num_cycles` or a `then_skip` that is
not `true`/`false`.

> [!NOTE]
> The **Python** constructor `Timeout(duration=...)` and `TreeBuilder` keep their own
> units (seconds and `msec` respectively). Only XML and the `duration`/`msec` ports are
> in milliseconds.

---

## Leaf Nodes

```xml
<!-- Look up by ID in NodeFactory registry -->
<Action ID="MyAction" param1="value" port1="{bb_key}"/>
<Condition ID="MyCondition"/>
```

The tags `Action` / `Condition` are semantic — both look up by `ID` in the
`NodeFactory`. Unrecognised tags are also looked up by name directly in the factory, so
`<MyAction param1="value"/>` works too (BehaviorTree.CPP v4 style).

### Built-in leaves

Registered by default — no `factory.register(...)` needed:

```xml
<AlwaysSuccess/>
<AlwaysFailure/>
<AlwaysRunning/>                          <!-- BTEng extra -->
<Sleep msec="500"/>                       <!-- milliseconds; duration="500" is the same -->
<SetBlackboard output_key="speed" value="0.5"/>   <!-- key="speed" works too -->
<CheckBlackboard key="speed"/>            <!-- BTEng extra: SUCCESS if the key is set -->
```

`Sleep` is `RUNNING` for the given time, then `SUCCESS`; it never blocks the tick. Giving
both `msec` and `duration`, or a negative value, fails the load.

---

## Port Remapping

```xml
<Action ID="Move" target="{goal_position}" speed="1.5"/>
```

| Syntax | Meaning |
|--------|---------|
| `attr="{key}"` | Blackboard read/write using key `key` |
| `attr="value"` | Static string parameter |

Port direction (input vs output) is determined from `TreeNodesModel` declarations, or
defaults to input if absent.

### Input port defaults

`InputPort(name, default=...)` declared in `provided_ports()` is honoured at runtime.
When an attribute is **absent from the XML element**, the declared default is used.
When the attribute is present, the XML value overrides the default.

```python
@register_node()
class MoveJ(StatefulActionNode):
    @classmethod
    def provided_ports(cls):
        return [InputPort("speed", default="1.05")]
```

```xml
<!-- speed = "1.05" (default applied) -->
<Action ID="MoveJ"/>

<!-- speed = "0.5" (XML overrides default) -->
<Action ID="MoveJ" speed="0.5"/>

<!-- speed read from blackboard key "joint_speed" -->
<Action ID="MoveJ" speed="{joint_speed}"/>
```

---

## SubTree

```xml
<SubTree ID="pick" target="{current_goal}" drop_zone="{bin}" _autoremap="true"/>
```

- References a `<BehaviorTree ID="pick">` defined in the same file
- Each `<SubTree>` element gets its own Blackboard scope for that instance
- `target="{current_goal}"` connects local key `target` to the caller's key
  `current_goal`, for reads and writes
- Static values (`key="fixed"`) are set inside the subtree's scope
- Every other key follows `_autoremap`:

| `<SubTree ...>` | Unmapped keys inside the subtree |
|---|---|
| no `_autoremap`, or `_autoremap="false"` | **isolated**: private to that instance; the caller's keys are not visible and writes do not reach the caller |
| `_autoremap="true"` | fall through to the caller, for reads **and** writes |

This is BehaviorTree.CPP's rule, and BTEng Rust's: the same file means the same thing in
every engine. `_autoremap` is true for `1`, `true`, `TRUE`, `True`, `yes` or `on`; any
other value means false. Two instances of the same subtree never share their private
keys. Pre- and postconditions written on the `<SubTree>` element itself use the
**calling** tree's scope; those on nodes inside the subtree use the subtree's scope.

> [!WARNING]
> **Changed in 0.4.0.** Earlier versions read unmapped keys from the caller whether or
> not `_autoremap` was given, and refused `_autoremap="false"`. A subtree that reads or
> writes caller keys it does not remap now needs `_autoremap="true"` (or a
> `key="{key}"` remap per key) to keep working. Without it, a key the subtree expected
> from the caller is simply absent inside the subtree: a precondition or script naming it
> raises `PreconditionError`/`PostconditionError`, and a port bound to it reads its default.

> [!NOTE]
> Two small differences from BehaviorTree.CPP, shared with BTEng Rust: with
> `_autoremap="true"` *every* unmapped key falls through (BehaviorTree.CPP keeps keys
> starting with `_` private), and an `_autoremap` value that is not one of the truthy
> spellings above means false rather than being an error.

---

## Preconditions

Any element — leaf, control node, decorator or `<SubTree>` — can carry up to four
precondition attributes. The names and meaning follow BehaviorTree.CPP v4.

```xml
<Sequence>
  <Action ID="Charge" _skipIf="battery &gt; 80"/>
  <Action ID="Dock"   _successIf="docked"/>
  <Action ID="Work"   _failureIf="emergency" _while="shift_active"/>
</Sequence>
```

| Attribute | Checked | Result |
|---|---|---|
| `_failureIf` | when the node is not `RUNNING` | true → `FAILURE`, node not ticked |
| `_successIf` | when the node is not `RUNNING` | true → `SUCCESS`, node not ticked |
| `_skipIf` | when the node is not `RUNNING` | true → `SKIPPED`, node not ticked |
| `_while` | every tick | false → `SKIPPED`; a `RUNNING` node is halted first |

They are checked in the order above; the first that applies decides. While a node is
`RUNNING`, only `_while` is checked, so a `_skipIf` that turns true mid-action does not
interrupt it — use `_while` for that.

A control node passes over a `SKIPPED` child, and returns `SKIPPED` itself only if every
child was skipped. Decorators pass `SKIPPED` up unchanged. See
[Nodes: Preconditions](nodes.md#preconditions) for the full rules.

### Expression language

| Allowed | Example |
|---|---|
| Comparisons | `battery < 20`, `state == 'DOCKED'`, `0 < x <= 5` |
| Logic | `&&`, `\|\|`, `!` — or `and`, `or`, `not` |
| Arithmetic | `+ - * / %`, unary `-` |
| Literals | numbers, `'single'` or `"double"` quoted strings, `true` / `false` |
| Names | a bare name is a blackboard key: `battery` reads `bb.get("battery")` |

Function calls, attribute access, indexing and assignment are rejected. Remember to
escape `<`, `>` and `&` inside an XML attribute: `&lt;`, `&gt;`, `&amp;`.

> [!WARNING]
> A name that is not on the blackboard when the expression runs raises
> `PreconditionError`, naming the node, the attribute and the key. It is never read as
> false: a typo in a key name would otherwise silently disable the condition.

Errors are reported early where possible: a malformed or forbidden expression and an
unknown attribute starting with `_` (all such names are reserved) fail when the file is
parsed. Two editor metadata attributes are accepted on any element and ignored, as in
BTEng Rust: `_description` (a note written by Groot2 or BTViz) and `_uid`.

A `<SubTree>`'s preconditions read the **calling** tree's blackboard, not the
subtree's own scope.

---

## Postconditions

Any element, `<SubTree>` included, can carry up to four postcondition attributes. Each
holds a **script** that writes the blackboard. The names follow BehaviorTree.CPP v4.

```xml
<Sequence>
  <Action ID="Dock" _onSuccess="state := 'DOCKED'; tries = 0"
                    _onFailure="tries += 1"
                    _post="attempts += 1"
                    _onHalted="state := 'ABORTED'"/>
  <Action ID="Report" _failureIf="state != 'DOCKED'"/>
</Sequence>
```

| Attribute | Runs when |
|---|---|
| `_onSuccess` | the node's result for this tick is `SUCCESS` |
| `_onFailure` | the node's result for this tick is `FAILURE` |
| `_post` | the result is `SUCCESS` or `FAILURE` — after `_onSuccess` / `_onFailure` |
| `_onHalted` | a node that was `RUNNING` is halted: by its parent, a `Timeout`, a reactive sibling, or its own `_while` turning false |

- A result decided by a precondition counts: `_successIf` → `_onSuccess` then `_post`;
  `_failureIf` → `_onFailure` then `_post`.
- Nothing runs on `RUNNING` or `SKIPPED`.
- Scripts run inside the node's tick, after its status is decided and before the parent
  sees it — a sibling ticked next in the same tick sees the written values.
- `_onHalted` runs after the node's own children have been halted, so a parent's
  `_onHalted` sees what its children's wrote.

### Script language

One or more assignments separated by `;` (a trailing `;` is allowed):

```
statement := KEY op expression
op        := ":=" | "=" | "+=" | "-=" | "*=" | "/="
```

The right-hand side is the [precondition expression language](#expression-language),
unchanged. Statements run left to right; each sees the writes of the ones before it.

| Operator | Meaning |
|---|---|
| `:=` | assign, creating the key if it does not exist yet |
| `=` | assign to a key that must already exist |
| `+=` `-=` `*=` `/=` | update a key that must already exist |

A bare expression (`done`), a call, `.`, `[]`, or assigning to anything but a plain key
name fails when the file is loaded, naming the element and attribute. At tick time,
`=` or a compound operator on a missing key, or an operation that fails (`'a' - 1`,
division by zero, a missing key on the right), raises `PostconditionError` naming the
node, the attribute and the key. It is never silently skipped.

> [!NOTE]
> BTEng Rust checks keys and types when the tree is built; Python BTEng checks them
> when the script runs. A file that is valid for Rust behaves the same in both.

---

## Generic Node Syntax

```xml
<Node type="MyCustomNode" param="value" input="{bb_key}"/>
```

A BTEng extra (not in BehaviorTree.CPP). Use when you want to avoid tag-name collisions or prefer explicit typing. `type` must
be registered in NodeFactory. No parser changes needed for new types.

---

## TreeNodesModel (optional)

Declares port metadata — used to determine whether a `{key}` attribute is an input or
output port. Optional; parser defaults to input if absent.

```xml
<TreeNodesModel>
  <Action ID="Move">
    <input_port name="target" default="home"/>
    <output_port name="arrival_status"/>
  </Action>
  <Condition ID="IsReady"/>
</TreeNodesModel>
```

The `default` attribute on `<input_port>` is informational in the model XML; runtime
defaults come from `InputPort(default=...)` declared in `provided_ports()`.

---

## Full Example

```xml
<?xml version="1.0" encoding="UTF-8"?>
<root BTEng_format="1.0" main_tree_to_execute="main">

  <BehaviorTree ID="main">
    <ReactiveFallback name="root">
      <ReactiveSequence name="navigate">
        <Condition ID="IsPathClear"/>
        <Timeout duration="10000">   <!-- 10 s -->
          <Action ID="Navigate" target="{goal}"/>
        </Timeout>
      </ReactiveSequence>
      <SubTree ID="recovery" goal="{goal}" _autoremap="true"/>
    </ReactiveFallback>
  </BehaviorTree>

  <BehaviorTree ID="recovery">
    <Sequence name="recover_seq">
      <Action ID="BackUp"/>
      <Action ID="Replan" target="{goal}"/>
    </Sequence>
  </BehaviorTree>

  <TreeNodesModel>
    <Condition ID="IsPathClear"/>
    <Action ID="Navigate">
      <input_port name="target"/>
    </Action>
    <Action ID="BackUp"/>
    <Action ID="Replan">
      <input_port name="target"/>
    </Action>
  </TreeNodesModel>

</root>
```

---

## Loading from Python

`XMLTreeParser.parse_file()` reads a file and returns the root node of the tree;
`parse_string()` does the same for XML held in a string. Both take an optional `tree_id`
(default: `main_tree_to_execute`, else the first `<BehaviorTree>`) and the `blackboard`
that `{key}` references resolve against.

```python
from bteng import XMLTreeParser, Blackboard

bb = Blackboard.create("demo")
bb.set("target_goal", "dock_station")

parser = XMLTreeParser()
root   = parser.parse_file("mission.xml", blackboard=bb)
```

Node types used in the file must be registered first (`@register_node()`); see
[XML tree from Python nodes](../recipes/xml-tree-from-python-nodes.md).

---

## Converting old files

Files written before format 1.0 (`<BTEng>` root) are **rejected** with an error that lists
these changes. They are never loaded with a guessed meaning, because the old
`duration="2.5"` meant seconds and would now mean 2.5 ms.

| Old (before 1.0) | Format 1.0 |
|---|---|
| `<BTEng format_version="1.0">` … `</BTEng>` | `<root BTEng_format="1.0">` … `</root>` |
| `<Tree ID="x">` | `<BehaviorTree ID="x">` |
| `<Retry num_attempts="3">` / `max_attempts` | `<RetryUntilSuccessful num_attempts="3">` |
| `<Timeout duration="2.5">` (seconds) | `<Timeout duration="2500">` (**milliseconds**) |
| `<Timeout msec="500">` | `<Timeout duration="500">` (`msec` still works) |
| `<Parallel success_threshold failure_threshold>` | `<Parallel success_count failure_count>` |
| `<SubTree ID="x" .../>` | `<SubTree ID="x" ... _autoremap="true"/>` — **required** to keep the old meaning (since 0.4.0 a subtree without it is isolated) |

A `Timeout duration="{key}"` reads the blackboard: whatever writes `key` must now write
milliseconds.

---

## Extensibility

New node types require **no parser changes**:

1. Define a class and register it:
   ```python
   @register_node()
   class MySpecialNode(ActionNode):
       @classmethod
       def provided_ports(cls):
           return [InputPort("param", default="default_val")]
   ```

2. Use in XML:
   ```xml
   <Action ID="MySpecialNode" param="{key}"/>
   <!-- or explicit generic form -->
   <Node type="MySpecialNode" param="static_value"/>
   ```

The parser resolves `ID` / `type` at tree-build time via NodeFactory and seeds port
defaults from the node manifest before processing XML attributes.

---

## API Reference

Most of the engine is type-annotated and every public symbol carries a docstring, so
`help(...)` in a REPL is the fastest reference. The annotations are not verified by a
type checker and BTEng does not ship a `py.typed` marker, so treat them as documentation
rather than a contract. The table below maps each public API symbol to its module.

| Symbol | Kind | Module | Source |
|--------|------|--------|--------|
| `XMLTreeParser` | class | `bteng.xml_parser.parser` | [parser.py](../../bteng/xml_parser/parser.py) |
