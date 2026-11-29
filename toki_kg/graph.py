"""
graph.py -- a small typed property graph, pure Python (stdlib only).

Why not an embedded graph database: TOKI's graph is a few thousand nodes
and every query is a lookup or a short traversal that runs in memory. A DB
engine adds a native dependency and a file format to maintain for no
benefit at this size (and the Kuzu project TOKI used before was archived
by its maintainers in October 2025). This keeps the same data model
(typed nodes, typed weighted edges, properties) behind a tiny interface,
so a different backend could be swapped in later without touching the
reasoning code.

Author: MrMIB
"""
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


@dataclass
class Edge:
    src: str
    rel: str
    dst: str
    weight: float = 1.0
    props: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Node:
    id: str
    type: str
    props: Dict[str, Any] = field(default_factory=dict)


class KnowledgeGraph:
    def __init__(self) -> None:
        self.nodes: Dict[str, Node] = {}
        self._out: Dict[str, List[Edge]] = defaultdict(list)
        self._in: Dict[str, List[Edge]] = defaultdict(list)

    # -- building ---------------------------------------------------------
    def add_node(self, node_id: str, node_type: str, **props: Any) -> Node:
        node = self.nodes.get(node_id)
        if node is None:
            node = Node(node_id, node_type, dict(props))
            self.nodes[node_id] = node
        else:
            node.props.update(props)
        return node

    def add_edge(self, src: str, rel: str, dst: str, weight: float = 1.0, **props: Any) -> Edge:
        if src not in self.nodes or dst not in self.nodes:
            raise KeyError(f"edge {src} -[{rel}]-> {dst}: unknown endpoint")
        edge = Edge(src, rel, dst, weight, dict(props))
        self._out[src].append(edge)
        self._in[dst].append(edge)
        return edge

    # -- querying ---------------------------------------------------------
    def out(self, src: str, rel: Optional[str] = None) -> List[Edge]:
        return [e for e in self._out.get(src, ()) if rel is None or e.rel == rel]

    def inn(self, dst: str, rel: Optional[str] = None) -> List[Edge]:
        return [e for e in self._in.get(dst, ()) if rel is None or e.rel == rel]

    def of_type(self, node_type: str) -> List[Node]:
        return [n for n in self.nodes.values() if n.type == node_type]

    def stats(self) -> Dict[str, Any]:
        by_type: Dict[str, int] = defaultdict(int)
        for n in self.nodes.values():
            by_type[n.type] += 1
        by_rel: Dict[str, int] = defaultdict(int)
        for edges in self._out.values():
            for e in edges:
                by_rel[e.rel] += 1
        return {"nodes": dict(by_type), "edges": dict(by_rel)}

    # -- persistence (human-readable, diff-able JSON) --------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "nodes": [{"id": n.id, "type": n.type, "props": n.props} for n in self.nodes.values()],
            "edges": [
                {"src": e.src, "rel": e.rel, "dst": e.dst, "weight": e.weight, "props": e.props}
                for edges in self._out.values() for e in edges
            ],
        }

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "KnowledgeGraph":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        g = cls()
        for n in data["nodes"]:
            g.add_node(n["id"], n["type"], **n["props"])
        for e in data["edges"]:
            g.add_edge(e["src"], e["rel"], e["dst"], e["weight"], **e["props"])
        return g
