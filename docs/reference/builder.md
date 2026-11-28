# TreeBuilder

`TreeBuilder` is a fluent Python DSL for constructing behavior trees without XML or
manual `NodeConfig` wiring.

---

## Basic usage

```python
from bteng import TreeBuilder, Blackboard, NodeStatus

bb = Blackboard.create("demo")

tree = (
    TreeBuilder(blackboard=bb)
    .tree_id("MyTree")
    .sequence("root")
        .condition("Check",    lambda: bb.get("ready", False))
        .action("Work",        lambda: NodeStatus.SUCCESS)
        .fallback("Recover")
            .retry(max_attempts=3)
                .action("Retry", lambda: NodeStatus.SUCCESS)
            .end()
            .action("GiveUp",  lambda: NodeStatus.FAILURE)
        .end()
    .end()
    .build()
)
```

---

## Stack rules

- `sequence()`, `fallback()`, `parallel()`, and all decorator methods open a scope.
- Every open scope **must** be closed with `end()`.
- Decorator scopes require exactly one child before `end()` — `RuntimeError` is raised
  if the child is missing.
- `build()` raises `RuntimeError` if any scopes remain unclosed.

---

## Control nodes

```python
.sequence("name")          # SequenceNode
.fallback("name")          # FallbackNode
.parallel("name",
    success_threshold=2,
    failure_threshold=1)   # ParallelNode
.reactive_sequence("name") # ReactiveSequenceNode
.reactive_fallback("name") # ReactiveFallbackNode
```

## Decorator nodes

```python
.inverter("name")
.retry(max_attempts=3)
.timeout(msec=5000)         # milliseconds, like XML
.rate_controller(hz=10.0)
.force_success()
.force_failure()
```

## Leaf nodes

```python
# Lambda — no class needed
.action("name",    lambda: NodeStatus.SUCCESS)
.condition("name", lambda: True)

# Registered class
.action("name",    MyActionClass)
.condition("name", MyConditionClass)
```

---

## Port mapping

After adding a leaf node that uses typed ports, chain `.map()` / `.map_output()` /
`.literal()` to configure its port bindings:

```python
.action("Move", MoveAction)
    .map("target", "current_goal")    # input port → blackboard key
    .map_output("arrived", "done")    # output port → blackboard key
    .literal("speed", 1.05)           # static parameter
```

## Preconditions

`.skip_if()`, `.success_if()`, `.failure_if()` and `.while_true()` attach a precondition
to the most recently added node (leaf or scope opener). Each takes an expression string
or a callable that receives the node:

```python
.action("Charge", charge).skip_if("battery > 80")
.action("Work", work).while_true(lambda n: n.blackboard.get("shift_active"))
```

An expression reads the node's blackboard, so construct the builder with one
(`TreeBuilder(blackboard=bb)`). See [Nodes: Preconditions](nodes.md#preconditions).

## Postconditions

`.on_success()`, `.on_failure()`, `.post()` and `.on_halted()` attach a postcondition
(`_onSuccess`, `_onFailure`, `_post`, `_onHalted`) to the most recently added node. Each
takes a script string — compiled immediately, so a bad one raises `ExpressionError`
here — or a callable that receives the node:

```python
.action("Dock", dock).on_success("state := 'DOCKED'; tries = 0").on_failure("tries += 1")
.action("Work", work).on_halted(lambda n: log.warning("%s halted", n.name))
```

A script writes the node's blackboard, so construct the builder with one. See
[XML: Postconditions](xml.md#postconditions) for when each runs and the script language.

---

## Full method reference

| Method | Description |
|--------|-------------|
| `tree_id(id)` | Set the tree's metadata ID |
| `sequence(name)` | Open a SequenceNode scope |
| `fallback(name)` | Open a FallbackNode scope |
| `parallel(name, ...)` | Open a ParallelNode scope |
| `reactive_sequence(name)` | Open a ReactiveSequenceNode scope |
| `reactive_fallback(name)` | Open a ReactiveFallbackNode scope |
| `inverter(name)` | Open an Inverter scope |
| `retry(max_attempts)` | Open a Retry scope |
| `timeout(msec)` | Open a Timeout scope; `msec` is milliseconds (default 1000) |
| `rate_controller(hz)` | Open a RateController scope |
| `force_success()` | Open a ForceSuccess scope |
| `force_failure()` | Open a ForceFailure scope |
| `action(name, impl)` | Add an ActionNode leaf |
| `condition(name, impl)` | Add a ConditionNode leaf |
| `map(port, key)` | Map input port to blackboard key |
| `map_output(port, key)` | Map output port to blackboard key |
| `literal(port, value)` | Set a static port parameter |
| `skip_if(pred)` | `_skipIf` on the last node: SKIPPED without ticking when true |
| `success_if(pred)` | `_successIf` on the last node: SUCCESS without ticking when true |
| `failure_if(pred)` | `_failureIf` on the last node: FAILURE without ticking when true |
| `while_true(pred)` | `_while` on the last node: SKIPPED (halting it if RUNNING) when false |
| `on_success(script)` | `_onSuccess` on the last node: runs when it returns SUCCESS |
| `on_failure(script)` | `_onFailure` on the last node: runs when it returns FAILURE |
| `post(script)` | `_post` on the last node: runs on SUCCESS or FAILURE, after the two above |
| `on_halted(script)` | `_onHalted` on the last node: runs when it is halted while RUNNING |
| `end()` | Close the current scope |
| `build()` | Finalize and return `Tree` |

---

## API Reference

Most of the engine is type-annotated and every public symbol carries a docstring, so
`help(...)` in a REPL is the fastest reference. The annotations are not verified by a
type checker and BTEng does not ship a `py.typed` marker, so treat them as documentation
rather than a contract. The table below maps each public API symbol to its module.

| Symbol | Kind | Module | Source |
|--------|------|--------|--------|
| `TreeBuilder` | class | `bteng.core.tree_builder` | [tree_builder.py](../../bteng/core/tree_builder.py) |
