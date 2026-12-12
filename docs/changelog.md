# Changelog

## 0.4.1 (2026-12-12)

### Fixes

- `Parallel` checks its thresholds after each child, as BehaviorTree.CPP does, instead of
  only after ticking all of them. It used to tick every child first, so a child after the
  deciding one still ran, and a later `SUCCESS` could overrule a `FAILURE` that had
  already met `failure_count` (`[FAILURE, SUCCESS]` with both counts at 1 returned
  `SUCCESS`; it now returns `FAILURE` without ticking the second child). It also fails as
  soon as too few children are left that could still succeed, as BehaviorTree.CPP does.
  `REQUIRE_ALL_COMPLETE` is unchanged: it still waits for every child.
- The `Parallel` example in the control-nodes guide printed `SUCCESS`, not the `RUNNING`
  the guide claimed.
- `ZmqPublisher.stop()` now publishes every record queued before it, as its docstring
  said it did. It used to exit after the next record and close the socket with
  `linger=0`, so a run's last transitions, including the root's final result, never
  reached a viewer: BTViz showed the root and the last composite stuck in RUNNING.
  `stop()` waits up to 5 s for the drain and the socket lingers up to 1 s.

## 0.4.0 (2026-11-28)

### XML format 1.0: BehaviorTree.CPP names — **breaking**

BTEng XML now uses BehaviorTree.CPP v4's element and attribute names, with a BTEng
version on the root. A BehaviorTree.CPP / Groot2 file loads unchanged as long as it only
uses node types BTEng has. Full table: [Converting old files](reference/xml.md#converting-old-files).

- Root `<BTEng format_version="1.0">` → `<root BTEng_format="1.0">`; trees
  `<Tree>` → `<BehaviorTree>`.
- `<Retry>` → `<RetryUntilSuccessful>` (`num_attempts` only; `max_attempts` is gone from XML).
- **`Timeout` is in milliseconds.** `duration="2500"` is 2.5 s; `msec` (BehaviorTree.CPP's
  name) is a synonym. A `duration="{key}"` blackboard value is milliseconds too. Giving
  both, or a negative value, fails the load. The Python constructor `Timeout(duration=)`
  stays in seconds.
- `Parallel` attributes and ports: `success_threshold`/`failure_threshold` →
  `success_count`/`failure_count`. The `ParallelNode` constructor keeps its Python names.
- **Old files are refused, not guessed at.** A `<BTEng>` root, `<Tree>`,
  `format_version`, or `<Retry>` fails the load with an error listing what to change —
  the old `duration="2.5"` meant seconds and would otherwise silently become 2.5 ms.

### Isolated subtrees — **breaking**

`<SubTree>` now follows BehaviorTree.CPP's (and BTEng Rust's) scoping rule. Details:
[XML: SubTree](reference/xml.md#subtree).

- **A `<SubTree>` without `_autoremap="true"` is isolated.** Its unmapped keys are
  private to that instance: it no longer sees the caller's keys, and its writes do not
  reach the caller. Two instances of the same subtree never share private keys.
  `_autoremap="false"` is accepted and means the same (it used to be refused).
- `_autoremap="true"` (also `1`, `TRUE`, `True`, `yes`, `on`) makes unmapped keys fall
  through to the caller for reads **and writes**. Before, writes inside a subtree always
  stayed in the subtree's scope; with `_autoremap="true"` they now land in the caller,
  unless the key was set by a literal attribute.
- Remaps (`key="{parent_key}"`) and literals (`key="value"`) work as before in both modes.
- **To keep the old behaviour** — a subtree that reads caller keys it does not remap —
  add `_autoremap="true"` to the `<SubTree>` element, or remap each key it needs
  explicitly. Scopes from `create_child_scope()` and `parse_*_to_registry()` are not
  `<SubTree>`s and are unchanged.
- New Python API: `Blackboard.create_subtree(parent, remapping, autoremap=False)`,
  `Blackboard.set_local()`, `Blackboard.mode`.

### Postconditions

BehaviorTree.CPP v4's postconditions, in XML on any element (`<SubTree>` included), as
`TreeBuilder.on_success()` / `on_failure()` / `post()` / `on_halted()`, and as
`TreeNode.set_postcondition(PostCond.X, ...)`. Details:
[XML: Postconditions](reference/xml.md#postconditions).

- `_onSuccess` / `_onFailure` run when the tick's result is SUCCESS / FAILURE — also when
  `_successIf` / `_failureIf` decided it — then `_post` runs for either. `_onHalted` runs
  when a RUNNING node is halted (by its parent, a `Timeout`, a reactive sibling, or
  `_while`). Nothing runs on RUNNING or SKIPPED.
- Scripts are assignments: `done := true; count += 1`, with `:=`, `=`, `+=`, `-=`,
  `*=`, `/=` and the precondition expression language on the right
  (`bteng.core.expression.compile_script`). A malformed script fails the load.
- `=` or a compound operator on a missing key, or a failing operation, raises
  `PostconditionError` at tick time, naming the node, attribute and key.

### Standard nodes (BehaviorTree.CPP v4)

The nodes BehaviorTree.CPP and BTEng Rust have and Python BTEng lacked, so a format 1.0
file means the same thing in both engines. Semantics are BTEng Rust's.

- Control: `SequenceWithMemory` (alias `SequenceStar`), `IfThenElse`, `WhileDoElse`.
- Decorators: `Repeat` (`num_cycles`, one cycle per tick), `KeepRunningUntilFailure`,
  `RunOnce` (`then_skip`), `Delay` (`delay_msec`, milliseconds).
- Leaf: `Sleep` (`msec`, or `duration` — both milliseconds).
- Aliases `ReactiveSelector` and `RetryNode`.
- **Built-in leaves are registered by default**: `AlwaysSuccess`, `AlwaysFailure`,
  `AlwaysRunning`, `Sleep`, `SetBlackboard`, `CheckBlackboard`. Registering the same class
  again stays silent, so existing `register_nodes()` helpers keep working.
- `SetBlackboard` accepts BehaviorTree.CPP's `output_key` as well as `key`.
- Bad literals (`num_cycles="many"`, a negative `delay_msec`, `then_skip="maybe"`) and a
  wrong child count on `IfThenElse`/`WhileDoElse` fail the load.

### Fixes

- `_description` and `_uid` (editor metadata from Groot2/BTViz) are accepted on any element
  and ignored, as in BTEng Rust; they were refused as unknown `_` attributes.
- `Sleep` and `SetBlackboard` pass `TreeExecutor.set_tree()` validation with either
  spelling (`msec`/`duration`, `output_key`/`key`). Ports can now be declared
  `InputPort(..., required=False)`, and a node can list `port_alternatives()` — groups
  of which exactly one must be given, so `SetBlackboard` without a key (or with both)
  is still reported.
- **Unknown attributes on built-in nodes are errors.** They used to become params nobody
  read: `<Parallel success_count="1">` loaded and silently ran with the default "all
  children must succeed". Every built-in control node and decorator now accepts only its
  own attributes, `name` and the preconditions; a renamed attribute's error names the new one.
- `<Timeout msec="{key}">` binds as a port instead of being rejected.

## 0.3.3 (2026-11-03)

### `SKIPPED` status and preconditions

BTEng gains BehaviorTree.CPP v4's fifth status and the four preconditions that produce
it. The design, and where it deliberately differs from BehaviorTree.CPP, is in
[docs/design/skipped-status.md](design/skipped-status.md).

- `NodeStatus.SKIPPED`: the node did not take part. Sequence, Fallback and both
  reactive variants pass over a skipped child and return `SKIPPED` when every child
  was skipped. Parallel leaves skipped children out of its thresholds. Every decorator
  and `SubTree` passes `SKIPPED` up; `Retry` does not count it as an attempt.
- Preconditions `_failureIf`, `_successIf`, `_skipIf`, `_while` as XML attributes on
  any element, as `TreeBuilder.failure_if()` / `success_if()` / `skip_if()` /
  `while_true()`, and as `TreeNode.set_precondition(PreCond.X, ...)`.
- A small expression language for them (`bteng.core.expression`): comparisons,
  `&&`/`||`/`!` or `and`/`or`/`not`, arithmetic, literals, blackboard keys. Standard
  library only, no `eval()`. Bad expressions fail when the tree is built.
- A key missing from the blackboard raises `PreconditionError`, as BehaviorTree.CPP
  throws `Variable not found`; it is never read as false.
- XML attributes starting with `_` are now reserved. An unknown one, or a
  BehaviorTree.CPP postcondition (`_onSuccess`, `_onFailure`, `_onHalted`, `_post`;
  not supported yet), fails the load instead of becoming a param.
- Introspection: `NodeStats.skipped_count`, an automatic `ExplainEntry` when a
  precondition decides, `⤼` in `ascii_tree()`, grey in the coloured logger.

> [!WARNING]
> **Behaviour note for custom control nodes.** Code that treats "not SUCCESS" as
> failure will misread `SKIPPED`. It can only meet `SKIPPED` in a tree that uses
> preconditions; trees without them behave exactly as before.

## 0.3.2 (2026-08-24)

First release from the relaunched repository. No functional change from 0.3.1 — the
engine, the node library, and the 562-test suite are carried over unchanged.

### Documentation is plain markdown

MkDocs and its theme/plugin stack are gone. `docs/` is read directly from the
repository and renders on GitHub; a separate project website is planned. The
`[docs]` optional-dependency group, `mkdocs.yml`, `requirements-docs.txt` and the
gh-pages deploy workflow were all removed. Markdown that only rendered under MkDocs
was converted: mkdocstrings `:::` directives became symbol tables linking to the
defining module, and `!!!` admonitions became GitHub alert blockquotes.

### Licensing is documented in the package

`bteng/licenses/THIRD_PARTY_LICENSES.md` ships as package data, so the audit is
readable from an installed copy without visiting GitHub:

```bash
bteng licenses           # print the third-party audit
bteng licenses --path    # print its location on disk instead
```

It carries the date its facts were verified from primary sources.

The open-source alternatives survey is a planning document, not a licence
record, so it is **not** packaged. It lives in the repository only, at
[docs/license/OPEN_SOURCE_ALTERNATIVES.md](license/OPEN_SOURCE_ALTERNATIVES.md).

### Clearer names on the mock nodes

Two mock methods shared a name but took incompatible types, and one tick counter was a
method where the equivalent on `TreeNode` is a property. Both are renamed:

| Old | New | Why |
|-----|-----|-----|
| `MockActionNode.set_result(NodeStatus)` | `set_status(NodeStatus)` | the old name collided with the condition mock's, which takes a `bool` |
| `MockConditionNode.set_result(bool)` | `set_bool(bool)` | same collision, from the other side |
| `mock.tick_count_local()` | `mock.tick_count_local` | now a property, matching `node.tick_count` |

**Nothing breaks.** The old names still work and emit a `DeprecationWarning`; the counter
returns a value that can still be called like a method. Both forms will be removed in a
later release.

### A pytest plugin so blackboards stop leaking between tests

`Blackboard.create(name)` returns a process-wide singleton, so state written by one test
is visible to the next unless it is cleared by hand. That made leaked state the default.

BTEng now ships fixtures for it. One line in `conftest.py`:

```python
pytest_plugins = ["bteng.testing.plugin"]
```

- an autouse fixture clears every named blackboard before and after each test
- `bteng_blackboard` provides a throwaway blackboard scoped to a single test
- `Blackboard.reset_all()` and `Blackboard.registered_names()` are new public
  classmethods for doing the same thing outside pytest

`pytest` remains a `[dev]` extra only — `bteng.testing.plugin` is the sole module that
imports it, and nothing in the runtime path touches that module.

### Documentation corrected against the code

Every Python snippet in `docs/` was extracted and executed against the built package.
The sweep found API claims that had never been run:

- **`.node()` was documented wrong in 16 places across 6 pages.** The docs showed
  `.node("Nav", Navigate)` — passing a node class. The real signature is
  `.node(type_name, node_name="", attrs=None)`: it resolves a node by its *registered*
  type name, so the documented form raised `KeyError: Unknown node type`. All 16 sites now
  register the class with `@register_node` and refer to it by name.
- **`.timeout(seconds)`** is `.timeout(msec)` — milliseconds, not seconds.
- **`.rate_controller(hz)`** was listed as a `TreeBuilder` method. It does not exist;
  reach `RateController` through the factory or XML.
- **`logger.add_file_sink()`** does not exist. The method is `add_json_file_sink()`.

98 self-contained snippets now run clean; the remaining failures are illustrative
fragments that depend on earlier code on their page.

### Known gaps in this release

Stated plainly rather than left for someone to discover:

| Area | State |
|------|-------|
| Test coverage | 83% overall, 562 tests |
| `bteng/cli.py` | **0% — no test exercises the `bteng` command.** It is verified by hand only |
| `bteng/testing/test_framework.py` | 42% |
| `bteng/core/tree_builder.py` | 71% |
| CI | Runs the suite on 3.12 and 3.13; no coverage floor is enforced |

The engine core is well covered; the gaps are in the command-line entry point and in the
testing helpers. Raising them is planned, not done.

### `py.typed` is no longer shipped

The marker file told downstream type checkers to trust BTEng's annotations as a contract.
Nothing verified them: mypy reports 28 errors across 10 modules, mostly attributes typed
only in a comment (`self._thread_pool = None  # ThreadPool`) rather than in code.

The annotations themselves are unchanged — roughly 94% of the public API carries them and
they remain useful for editors and autocomplete. What is gone is the *claim* that they are
checked. It will be shipped again once a type checker runs in CI.

### Python 3.12 or newer

`requires-python` is now `>=3.12`, raised from `>=3.9`. The engine uses no 3.12-only
syntax — this is a support decision, not a technical one: fewer interpreters to stand
behind means the ones that are claimed can actually be verified.

If your system Python is older (Ubuntu 22.04 and ROS 2 Humble ship 3.10), install a
newer interpreter alongside it and build the virtual environment from that. See
[Install](start-here/install.md).

### `[zmq]` extra requires pyzmq >= 26

Raised from `>=24`. Versions 24.x and 25.x predate pyzmq's relicense and still carry
`LGPL+BSD` metadata; 26.0.0 is the first release where pyzmq is fully BSD-3-Clause
and its bundled libzmq is MPL-2.0. There is now no resolution path by which
installing BTEng pulls LGPL code.

---

## Earlier releases

BTEng 0.2.x and 0.3.0–0.3.1 were published from the previous repository, which is no
longer used. Those releases remain installable from PyPI:
<https://pypi.org/project/bteng/#history>

Two things are worth knowing about them:

- **0.3.0 relicensed the project to MIT.** Releases before it are not MIT.
- **0.2.8 shipped with contradictory license metadata** — its bundled `LICENSE` file
  is Apache-2.0 while its `PKG-INFO` declares `LicenseRef-BTEng-Proprietary`. Use
  0.3.0 or later, where the two agree and both say MIT. Full detail in
  `bteng/licenses/THIRD_PARTY_LICENSES.md` §1b, or run `bteng licenses`.
