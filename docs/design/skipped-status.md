# Design: `NodeStatus.SKIPPED` and preconditions

> [!NOTE]
> **Status: implemented in Python, released in 0.3.3 (2026-11-03).** The user-facing
> description lives in [Nodes: Preconditions](../reference/nodes.md#preconditions) and
> [XML: Preconditions](../reference/xml.md#preconditions); this page keeps the design
> and the reasons behind each decision. The Rust engine implements the same spec
> separately.

This spec is written for **both** BTEng implementations: Python (`bteng`) and Rust
(`bteng-rust`). Neither had `SKIPPED` before this change. The Rust port even documents the gap: its
`RunOnce` decorator cannot return SKIPPED for `then_skip`
(`crates/bteng-core/src/builtins/decorator.rs:88`). Both should implement the same
behaviour and pass the same test cases (section 6).

## 1. Summary

BehaviorTree.CPP v4 has a fifth node status, `SKIPPED`. A node returns it when a
**precondition** written in the tree (for example `_skipIf="battery < 20"`) stops it from
running. Control nodes pass over a skipped child: it counts as neither success nor failure.

BTEng adds the same status and the same four preconditions. **A tree that uses no
precondition never sees `SKIPPED`**, so existing trees do not change.

## 2. What BT.CPP does — verified from source

Checked against BehaviorTree.CPP `master` at commit `a9d6e56` (2026-10-26), and against
tag `4.0.1` for when the feature appeared.

| # | Behaviour | Source |
|---|---|---|
| B1 | `SKIPPED` and the preconditions arrived **together** in the first v4 release, 4.0.1 (2022-11-19). | `basic_types.h`, `tree_node.h` at tag `4.0.1` |
| B2 | Preconditions are checked in `executeTick()`, before `tick()`. If one decides, `tick()` is not called. | `tree_node.cpp:86` |
| B3 | Order: `_failureIf` → `_successIf` → `_skipIf` → `_while`. The first three are checked only when the node is IDLE or SKIPPED, never while RUNNING. | `tree_node.cpp:208–240` |
| B4 | `_while` false while IDLE → `SKIPPED`. `_while` false while RUNNING → node is halted, returns `SKIPPED`. It is the only precondition checked while RUNNING. | `tree_node.cpp:241–256` |
| B5 | Sequence, Fallback, ReactiveSequence: a skipped child is passed over. If **all** children were skipped, the parent returns `SKIPPED`. | `sequence_node.cpp:81–103`, `fallback_node.cpp:71–93`, `reactive_sequence.cpp:27–90` |
| B6 | **ForceSuccess / ForceFailure pass `SKIPPED` through.** They force only a completed child (SUCCESS/FAILURE). Source comment: `// RUNNING or skipping`. | `force_success_node.h:40–53`, `force_failure_node.h` |
| B7 | Inverter passes `SKIPPED` through. | `inverter_node.cpp:41` |
| B8 | Parallel: with the default threshold (all children), skipped children count toward success. With an explicit threshold they do not. "All skipped → SKIPPED" is checked last, so with the default threshold an all-skipped Parallel actually returns SUCCESS. | `parallel_node.cpp:69–131` |
| B9 | A missing blackboard variable in a script throws `RuntimeError("Variable not found: <name>")`. It does not become FAILURE or a default value. | `scripting/operators.hpp:122` |
| B10 | Scripts use C-style operators: `&&`, `\|\|`, `!`. | `scripting/operators.hpp` |

## 3. Decisions

| Question | BT.CPP | BTEng decision |
|---|---|---|
| ForceSuccess / ForceFailure on a skipped child | Pass `SKIPPED` through (B6) | **Same.** A skipped child did not run, so forcing a result would make up an outcome. It also lets "all children skipped" reach the parent. |
| Missing blackboard key in an expression | Throws (B9) | **Same: raise an error** naming the node, the attribute and the key. Matches how BTEng already fails loud on a bad `tick()` result. A typo in a key name must not quietly turn into "condition false". |
| Operator spelling | `&&` `\|\|` `!` (B10) | **Accept the BT.CPP spelling**, so trees move between engines unchanged. Python's `and`/`or`/`not` are accepted too. |
| Parallel with skipped children | Inconsistent (B8) | **Simpler rule:** skipped children are removed from the child count before thresholds are applied. All skipped → `SKIPPED`. Same result as BT.CPP for the default threshold except the all-skipped case. This is a deliberate difference. |
| First release scope | Status and preconditions shipped together (B1) | **Same: ship both together.** `SKIPPED` alone is useless, because nothing produces it except preconditions. |

## 4. Behaviour

### 4.1 Status

Add `SKIPPED` to the status enum. Only two things may produce it:

- the precondition check (4.2);
- a control node or decorator passing it up (4.3).

A leaf's own `tick()` returning `SKIPPED` stays an error, as any invalid status is today.

### 4.2 Preconditions

Four attributes, checked before `tick()`:

```text
if node is not RUNNING:
    _failureIf true  → FAILURE   (tick() not called)
    _successIf true  → SUCCESS   (tick() not called)
    _skipIf    true  → SKIPPED   (tick() not called)
if _while present and false:
    if RUNNING: halt the node
    → SKIPPED                    (tick() not called)
otherwise: tick() as usual
```

A result decided by a precondition goes through logging and introspection exactly like a
ticked result. Its feedback message names the precondition, for example
`_skipIf: battery < 20 was true`.

### 4.3 Propagation

| Node | Skipped child | All children skipped |
|---|---|---|
| Sequence, Fallback | passed over, move to next child | `SKIPPED` |
| ReactiveSequence, ReactiveFallback | passed over | `SKIPPED` |
| Parallel | removed from the child count before thresholds | `SKIPPED` |
| Inverter, ForceSuccess, ForceFailure, Retry, Timeout, RateController, SubTree | pass `SKIPPED` through | — |

Empty composites keep their current results. "All children skipped" needs at least one
child.

### 4.4 Expressions

The expression language is deliberately small:

| Allowed | Example |
|---|---|
| Comparisons | `battery < 20`, `state == 'DOCKED'` |
| Logic | `&&` `\|\|` `!` (or `and` `or` `not`) |
| Arithmetic | `+ - * / %` |
| Literals | numbers, strings, `true`/`false` |
| Names | a bare name is a blackboard key |

Not allowed: function calls, attribute access, indexing, assignment. Expressions are
checked when the tree loads, so a bad one fails at load time, not on the first tick.

Each implementation uses what its standard library gives it, with no new dependency.
Python parses with `ast` against an allow-list and never calls `eval()`. Rust uses a
small hand-written parser.

## 4.5 As built in Python

Details the spec left open, settled during implementation:

- **Predicate signature.** A precondition is an expression string or a callable that
  receives the **node** (not the blackboard), matching `TreeBuilder.action()` lambdas.
  An expression reads `node.blackboard`.
- **"Not RUNNING", not "IDLE".** BT.CPP checks `_failureIf`/`_successIf`/`_skipIf` when
  the node is IDLE or SKIPPED. BTEng nodes keep SUCCESS/FAILURE after finishing rather
  than resetting to IDLE, so the equivalent test is "not RUNNING".
- **Parallel re-ticks skipped children** every tick, as BT.CPP does, so a child whose
  `_skipIf` turns false joins in. Completed (SUCCESS/FAILURE) children are still not
  re-ticked.
- **"All children skipped"** is read from the children's own statuses, so it covers
  children skipped in earlier ticks of the same activation.
- **SubTree preconditions** read the calling tree's blackboard.
- **Errors.** Evaluation failures raise `PreconditionError` (a `RuntimeError`) naming
  node, attribute and cause; compile errors raise `ExpressionError` (a `ValueError`),
  which the XML parser reports as `ValueError` naming the element.
- **Tests:** `tests/test_skipped_preconditions.py` covers section 6 and every row of 4.3.

## 5. Phases

Two phases. Each is complete and releasable on its own terms.

**Phase 1 — the engine.**

- `SKIPPED` in the enum.
- Propagation in every built-in node (4.3).
- Preconditions checked before `tick()` (4.2), set from code as plain functions.
- Logger, renderer and inspector show the new status.

Needs: no parser work. Everything is testable from code.

**Phase 2 — XML.**

- The expression parser (4.4).
- XML attributes `_failureIf`, `_successIf`, `_skipIf`, `_while`. Other attributes that
  start with `_` are rejected at load time.

Needs: phase 1.

Release phases 1 and 2 together (decision in section 3). Python and Rust can be built in
either order, because both follow this document and pass the same cases.

## 6. Shared test cases

One list of cases, written once, implemented in both test suites. Each case is a small
XML tree, a starting blackboard, and the expected status per tick:

1. Every row of the table in 4.3: one child skipped, all children skipped.
2. Precondition order: `_failureIf` wins over `_successIf`, which wins over `_skipIf`.
3. `_skipIf` is not re-checked while the node is RUNNING.
4. `_while` turning false while RUNNING halts the node once and returns `SKIPPED`.
5. ForceSuccess and ForceFailure pass `SKIPPED` through.
6. Missing blackboard key raises an error that names the key.
7. `&&`, `||`, `!` and `and`, `or`, `not` give the same results.
8. A forbidden expression (function call, attribute access) fails at load time.
9. A tree with no preconditions behaves exactly as before.

## 7. Compatibility

- Existing trees: unchanged.
- Custom control nodes in user code or downstream packages (for example BTEng_aas) that
  treat "not SUCCESS" as failure would misread `SKIPPED`, but only in trees that use
  preconditions. Note it in the changelog, and run the BTEng_aas compatibility check
  before release.
- Shipped in **0.3.3** (2026-11-03). A minor bump was recommended because the status
  enum gains a member; the maintainer chose a patch number.
- **Rust only — `RunOnce`.** `bteng-rust` has a `RunOnce` decorator (Python does not).
  It now matches BT.CPP: after its one run, `then_skip="true"` (the default) returns
  `Skipped`. This is the one place a tree without preconditions can see `Skipped`, and it
  changes a bare `<RunOnce>` under a Fallback. `then_skip="false"` restores the old
  behaviour. Decided 2026-11-03.

## 8. Not in scope

Postconditions (`_onSuccess`, `_onFailure`, `_onHalted`, `_post`) and a `Script` node.
Both need assignment in the expression language and can come later.

> [!NOTE]
> Postconditions arrived in 0.4.0 — see [XML: Postconditions](../reference/xml.md#postconditions).
> A `Script` node is still not provided.
