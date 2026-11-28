# Command Line

Installing BTEng adds a `bteng` command (entry point `bteng.cli:main`).

```bash
bteng --version
```

---

## `bteng run`

Load a tree from XML and tick it until it finishes:

```bash
bteng run mission.xml --plugin my_robot_nodes.py --tree main --hz 10 --log run.json -v
```

| Option | Meaning |
|--------|---------|
| `xml_file` | Path to the XML tree definition (see [XML Format](xml.md)) |
| `--tree ID` | Tree ID to run (default: `main_tree_to_execute`, else the first tree) |
| `--hz HZ` | Tick frequency in Hz |
| `--max-ticks N` | Stop after at most `N` ticks |
| `--plugin FILE` | Python file that registers node types; repeat for several files |
| `--log FILE` | Save the execution log as JSON |
| `-v`, `--verbose` | Print a summary of the run when it ends |

The tree runs on the legacy `BehaviorTreeEngine` (see [Executor & Engine](executor.md)).
`Ctrl+C` halts the tree. Plugin files are loaded as described in
[Plugins and NodeFactory](../advanced/plugins-nodefactory.md).

---

## `bteng licenses`

```bash
bteng licenses          # print the third-party license audit
bteng licenses --path   # print where it lives on disk instead
```

See [License documentation](../license/README.md).
