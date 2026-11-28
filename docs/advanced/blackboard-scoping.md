# Blackboard Scoping

Blackboard child scopes let a subtree work in an isolated namespace while still
communicating with the parent tree through explicit key remapping. This is the
mechanism that prevents a subtree's internal keys from polluting the parent blackboard.

---

## Why scoping matters

When you reuse a subtree in multiple places, each instance needs its own "view" of the
blackboard. Without scoping, all instances share the same flat keyspace:

```
parent bb: {"goal": (1,0), "result": "done"}
subtree_1 writes "result" → overwrites subtree_2's "result"
```

With a child scope, each subtree instance maps its local key names to different parent
keys:

```
parent bb: {"pickup_result": "done", "dropoff_result": "done"}
subtree_1 child scope: {"result" → "pickup_result"}
subtree_2 child scope: {"result" → "dropoff_result"}
```

---

## Creating a child scope

```python
from bteng import Blackboard

parent = Blackboard.create("robot")
parent.set("goal", "dock")

child = parent.create_child_scope("approach", remapping={"target": "goal"})
```

The `remapping` dict maps **child key names** to **parent key names**.

### Reading through a scope

```python
child.get("target")    # resolves "target" → parent["goal"] → "dock"
```

### Writing through a scope

```python
child.set("target", "charger")   # forwards to parent["goal"]
print(parent.get("goal"))         # "charger"
```

### Fall-through for unmapped keys

In a scope made with `create_child_scope()`, keys not in the remapping fall through
from child to parent:

```python
parent.set("speed", 0.5)
child.get("speed")    # not in remapping → falls through to parent["speed"] → 0.5
```

Non-remapped writes remain **local** to the child scope and do not propagate to the
parent:

```python
child.set("internal_flag", True)
parent.has("internal_flag")   # False — stayed in child scope
```

---

## Scoping rules summary

| Operation | Remapped key | Unmapped key |
|-----------|--------------|--------------|
| Read | Resolves to parent key | Falls through to parent |
| Write | Forwarded to parent key | Stays local in child scope |

This is the rule for scopes you create with `create_child_scope()` (and for the
per-tree scopes `parse_*_to_registry()` makes). `<SubTree>` scopes use a different one,
below.

---

## Usage in SubTree (XML)

When the XML parser encounters a `<SubTree>` element, it creates a scope for that
subtree instance with `Blackboard.create_subtree()`. Port attributes on the `<SubTree>`
element define the remapping, and `_autoremap` decides what happens to every other key
(BehaviorTree.CPP's rule, the same in BTEng Rust):

| `<SubTree ...>` | Remapped key (`target="{goal}"`) | Literal (`speed="2.0"`) | Any other key |
|---|---|---|---|
| no `_autoremap` (or `"false"`) | reads and writes the parent's key | set inside the subtree | **isolated**: private to this instance; parent keys are not visible, writes stay inside |
| `_autoremap="true"` | reads and writes the parent's key | set inside the subtree | falls through to the parent for reads **and** writes |

> [!WARNING]
> Changed in 0.4.0. Before, a `<SubTree>` always read unmapped keys from the parent.
> A subtree that relies on parent keys it does not remap now needs
> `_autoremap="true"`, or an explicit `key="{key}"` per key.

Truthy spellings of `_autoremap` are `1`, `true`, `TRUE`, `True`, `yes`, `on`; anything
else means isolated. Each instance has its own private keys, so two `<SubTree ID="x"/>`
never share them. Pre- and postconditions written on the `<SubTree>` element itself use
the **calling** tree's scope; those on nodes inside the subtree use the subtree's scope.

```xml
<root BTEng_format="1.0" main_tree_to_execute="main">
  <BehaviorTree ID="main">
    <Sequence name="root">
      <!-- Each SubTree gets its own child scope -->
      <SubTree ID="approach" target="{pickup_goal}"/>
      <SubTree ID="approach" target="{dropoff_goal}"/>
    </Sequence>
  </BehaviorTree>

  <BehaviorTree ID="approach">
    <Sequence name="approach_root">
      <!-- "target" is a local name; mapped to different parent keys each time -->
      <Condition ID="TargetValid" target="{target}"/>
      <Action    ID="Navigate"    target="{target}"/>
    </Sequence>
  </BehaviorTree>
</root>
```

The first `SubTree` creates a scope with `{"target": "pickup_goal"}`. The second
creates one with `{"target": "dropoff_goal"}`. Both run the same `approach` behavior
but operate on different parent keys, and neither sees any other parent key.

In Python the same scopes are:

```python
iso  = Blackboard.create_subtree(parent, {"target": "goal"})                  # isolated
auto = Blackboard.create_subtree(parent, {"target": "goal"}, autoremap=True)  # falls through
iso.set_local("speed", "2.0")   # what a literal attribute does: stays in this scope
```

---

## Nested scopes

Child scopes can be nested. Each level's remapping applies independently:

```
parent_bb  [scope: "robot"]
    └── child_bb  [scope: "mission", remapping: {"goal" → "mission_goal"}]
            └── grandchild_bb  [scope: "subtask", remapping: {"target" → "goal"}]
```

A write to `grandchild.set("target", x)` propagates:
- Grandchild "target" → child "goal" (via grandchild remapping)
- Child "goal" → parent "mission_goal" (via child remapping)

---

## Practical example

```python
from bteng import Blackboard

parent = Blackboard.create("mission")
parent.set("pickup_goal",  (1.0, 0.0))
parent.set("dropoff_goal", (5.0, 0.0))

# First subtree instance
scope1 = parent.create_child_scope("approach_1", remapping={"target": "pickup_goal"})
print(scope1.get("target"))    # (1.0, 0.0)

# Second subtree instance
scope2 = parent.create_child_scope("approach_2", remapping={"target": "dropoff_goal"})
print(scope2.get("target"))    # (5.0, 0.0)

# Write through scope1 updates pickup_goal, not dropoff_goal
scope1.set("target", (1.5, 0.5))
print(parent.get("pickup_goal"))   # (1.5, 0.5)
print(parent.get("dropoff_goal"))  # (5.0, 0.0) — unchanged
```
