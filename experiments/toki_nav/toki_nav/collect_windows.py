"""Windows-only: pywinauto UIA collector + driver. *** UNTESTED: written on Linux, never executed on Windows. ***
Treat as a first draft to validate on a real machine (see STATUS.md, "Windows validation").
Per-node COM calls (patterns, toggle state) are slow; expect tens-hundreds of ms for big trees.
"""
from __future__ import annotations
from .uia import DEFAULT_PATTERNS


class PywinautoDriver:
    def __init__(self, title_re: str, backend: str = "uia", max_nodes: int = 1500, max_depth: int = 12):
        from pywinauto import Desktop
        self._Desktop, self.title_re, self.backend = Desktop, title_re, backend
        self.max_nodes, self.max_depth = max_nodes, max_depth
        self.app = title_re

    def _window(self):
        w = self._Desktop(backend=self.backend).window(title_re=self.title_re)
        return w if w.exists() else None

    def observe(self):
        w = self._window()
        if w is None:
            return None
        self._count = 0
        return self._walk(w.wrapper_object(), 0)

    def _walk(self, wrap, depth):
        self._count += 1
        info = wrap.element_info
        ct = info.control_type or "Pane"
        d = {"type": ct, "name": info.name or "", "aid": info.automation_id or "", "cls": info.class_name or "",
             "enabled": bool(info.enabled), "visible": bool(info.visible), "handle": wrap}
        pats = list(DEFAULT_PATTERNS.get(ct, ()))
        try:
            if "Toggle" in pats or hasattr(wrap, "get_toggle_state"):
                st = wrap.get_toggle_state()          # 0 off, 1 on, 2 indeterminate
                d["toggle"] = {0: "off", 1: "on"}.get(st)
                if "Toggle" not in pats:
                    pats.append("Toggle")
        except Exception:
            pass
        try:
            if "SelectionItem" in pats:
                d["selected"] = bool(wrap.is_selected())
        except Exception:
            pass
        try:
            if "Value" in pats:
                d["value"] = wrap.get_value() if hasattr(wrap, "get_value") else wrap.window_text()
        except Exception:
            pass
        d["patterns"] = pats
        if depth == 1 and ct == "Window" and (info.class_name == "#32770" or ct == "Window"):
            d["modal"] = True if getattr(wrap, "is_dialog", lambda: False)() else d.get("modal", False)
        if depth < self.max_depth and self._count < self.max_nodes:
            d["children"] = [self._walk(c, depth + 1) for c in wrap.children() if self._count < self.max_nodes]
        return d

    def perform(self, action, node, payload=None):
        w = node.handle
        try:
            if action == "invoke":
                w.invoke()
            elif action == "toggle":
                w.toggle()
            elif action == "select":
                w.select()
            elif action == "expand":
                w.expand()
            elif action == "set_text":
                try:
                    w.set_edit_text(payload or "")
                except Exception:
                    w.set_focus(); w.type_keys("^a" + (payload or ""), with_spaces=True, set_foreground=False)
            elif action == "close_window":
                self._window().close()
            else:
                w.click_input()
            return True
        except Exception:
            return False
