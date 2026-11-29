"""Observation normalizer: raw UIA dump (dict) -> compact Tree with inverted token index.

Raw node schema (what collect_windows.py emits from pywinauto element_info):
  type, name, aid (AutomationId), cls, enabled, visible, focused, selected,
  toggle ("on"/"off"), value, patterns [..], children [..], handle (opaque, for the driver)
Irrelevant data (rectangles, runtime ids, help text, ...) is not carried at all.
"""
from __future__ import annotations
import hashlib
from dataclasses import dataclass, field
from . import lang

INTERACTIVE = {"Button", "CheckBox", "RadioButton", "ListItem", "MenuItem", "TabItem", "TreeItem",
               "Hyperlink", "Edit", "ComboBox", "Document", "SplitButton", "Slider", "DataItem", "Spinner"}
DEFAULT_PATTERNS = {
    "Button": ("Invoke",), "Hyperlink": ("Invoke",), "MenuItem": ("Invoke", "ExpandCollapse"),
    "SplitButton": ("Invoke",), "CheckBox": ("Toggle",), "RadioButton": ("SelectionItem",),
    "ListItem": ("SelectionItem",), "TabItem": ("SelectionItem",), "TreeItem": ("SelectionItem", "ExpandCollapse"),
    "Edit": ("Value",), "Document": ("Value", "Text"), "ComboBox": ("Value", "ExpandCollapse"),
}


@dataclass(slots=True)
class Node:
    id: int
    parent: int
    ctype: str
    name: str
    aid: str
    enabled: bool
    visible: bool
    focused: bool
    selected: bool
    toggle: str | None
    value: str | None
    patterns: tuple
    toks: tuple            # canonical tokens of name
    atoks: tuple           # canonical tokens of automation id
    handle: object = None
    children: list = field(default_factory=list)
    depth: int = 0
    modal: bool = False

    @property
    def interactive(self):
        return self.ctype in INTERACTIVE

    @property
    def ckey(self):         # stable identity across sessions
        return f"{self.ctype}:{self.aid or self.name.lower()}"


class Tree:
    def __init__(self, app, window, nodes, sig):
        self.app, self.window, self.nodes, self.sig = app, window, nodes, sig
        self.by_tok: dict[str, list[int]] = {}
        self.df: dict[str, int] = {}
        for n in nodes:
            if not n.visible:
                continue
            for t in set(n.toks) | set(n.atoks):
                self.by_tok.setdefault(t, []).append(n.id)
            for t in set(n.toks):
                self.df[t] = self.df.get(t, 0) + 1
        self.vocab = list(self.by_tok)
        self.modal_root = next((n.id for n in nodes if n.modal and n.visible), None)

    def pkey(self, n: Node) -> str:
        return self.nodes[n.parent].ckey if n.parent >= 0 else ""

    def ancestors(self, n: Node, limit=4):
        out, p = [], n.parent
        while p >= 0 and len(out) < limit:
            out.append(self.nodes[p]); p = self.nodes[p].parent
        return out

    def in_modal(self, n: Node) -> bool:
        if self.modal_root is None:
            return True
        p = n.id
        while p >= 0:
            if p == self.modal_root:
                return True
            p = self.nodes[p].parent
        return False

    def __len__(self):
        return len(self.nodes)


class Normalizer:
    """Caches name->tokens (the dominant cost) so unchanged elements are never re-tokenized,
    and caches whole trees by structural signature so identical observations cost one hash."""
    def __init__(self, tree_cache=8):
        self._tok: dict[str, tuple] = {}
        self._atok: dict[str, tuple] = {}
        self._trees: dict[str, Tree] = {}
        self._tree_cache = tree_cache

    def clear(self):
        self._tok.clear(); self._atok.clear(); self._trees.clear()

    def normalize(self, raw: dict, app: str = "", signature: str | None = None) -> Tree:
        nodes: list[Node] = []
        stack = [(raw, -1, 0)]
        parts = []
        while stack:
            r, parent, depth = stack.pop()
            name = r.get("name") or ""
            aid = r.get("aid") or ""
            ct = r.get("type", "Pane")
            toks = self._tok.get(name)
            if toks is None:
                toks = self._tok[name] = tuple(lang.canon_tokens(name))
            atoks = self._atok.get(aid)
            if atoks is None:
                atoks = self._atok[aid] = tuple(lang.id_tokens(aid))
            pats = tuple(r["patterns"]) if "patterns" in r else DEFAULT_PATTERNS.get(ct, ())
            n = Node(len(nodes), parent, ct, name, aid, r.get("enabled", True), r.get("visible", True),
                     r.get("focused", False), r.get("selected", False), r.get("toggle"), r.get("value"),
                     pats, toks, atoks, r.get("handle"), [], depth,
                     bool(r.get("modal")))
            nodes.append(n)
            if parent >= 0:
                nodes[parent].children.append(n.id)
            parts.append(f"{ct}|{name}|{aid}|{n.enabled}|{n.selected}|{n.toggle}|{n.value}|{n.visible}|{parent}")
            # DFS preorder: push children reversed so ids follow document order
            for c in reversed(r.get("children", ())):
                stack.append((c, n.id, depth + 1))
        # parent ids above are assigned at pop time; fix up because reversed push keeps preorder
        sig = signature or hashlib.blake2b("\n".join(parts).encode(), digest_size=8).hexdigest()
        window = nodes[0].name if nodes else ""
        cached = self._trees.get(sig)
        if cached is not None:
            for a, b in zip(cached.nodes, nodes):      # refresh live handles only
                a.handle = b.handle
            return cached
        t = Tree(app, window, nodes, sig)
        if len(self._trees) >= self._tree_cache:
            self._trees.pop(next(iter(self._trees)))
        self._trees[sig] = t
        return t
