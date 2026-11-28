# Subtree Reuse

Use XML subtrees when the same behavior needs to run multiple times with different
inputs. Each `SubTree` instance gets its own child blackboard scope, so the same
internal key names can map to different parent keys on each invocation.

## When to use this pattern

- A behavior is structurally identical but operates on different data (e.g., "approach
  this object" reused for pickup and dropoff).
- You want to define behavior once in XML and parameterize it at the call site.
- You need namespace isolation so internal keys do not collide.

## Example

```xml
<root BTEng_format="1.0" main_tree_to_execute="main">
  <BehaviorTree ID="main">
    <Sequence name="root">
      <!-- Both use the same "approach" subtree, but with different targets -->
      <SubTree ID="approach" target="{pickup_goal}"/>
      <SubTree ID="approach" target="{dropoff_goal}"/>
    </Sequence>
  </BehaviorTree>

  <BehaviorTree ID="approach">
    <Sequence name="approach_root">
      <Condition ID="TargetValid" target="{target}"/>
      <Action    ID="Navigate"    target="{target}"/>
    </Sequence>
  </BehaviorTree>
</root>
```

## How scoping works

Each `SubTree` element creates a child blackboard scope. The XML attributes on
`<SubTree>` define the key remapping:

| Outer key | Inner key |
|-----------|-----------|
| `pickup_goal` | `target` (first instance) |
| `dropoff_goal` | `target` (second instance) |

Inside the `approach` subtree, all nodes read from `target`. Outside, the main tree
only sees `pickup_goal` and `dropoff_goal`. The subtree's internal keys cannot
accidentally overwrite the parent blackboard.

A `<SubTree>` without `_autoremap` is **isolated**: apart from the keys it remaps, it
cannot see the parent's keys at all, and each instance's private keys are its own.
Pass every input the subtree needs explicitly — that is what makes it reusable.

> [!NOTE]
> If a subtree should share the caller's whole blackboard instead, write
> `<SubTree ID="approach" _autoremap="true"/>`: unmapped keys then fall through to the
> parent for reads and writes. Before 0.4.0 BTEng read unmapped keys from the parent
> even without `_autoremap`; see the [changelog](../changelog.md).

To record what a subtree did without giving it access to the caller's keys, put a
postcondition on the `<SubTree>` element — it runs in the caller's scope:

```xml
<SubTree ID="approach" target="{pickup_goal}" _onSuccess="picked := true"/>
```

## Python equivalent

The same scopes can be created manually in Python:

```python
from bteng import Blackboard

parent = Blackboard.create("mission")
parent.set("pickup_goal",  (1.0, 0.0))
parent.set("dropoff_goal", (5.0, 0.0))

scope1 = Blackboard.create_subtree(parent, {"target": "pickup_goal"})   # isolated
scope2 = Blackboard.create_subtree(parent, {"target": "dropoff_goal"})

print(scope1.get("target"))   # (1.0, 0.0)
print(scope2.get("target"))   # (5.0, 0.0)
```

For the full scoping API, see [Blackboard scoping](../advanced/blackboard-scoping.md).
