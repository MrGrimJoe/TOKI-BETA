"""Scripted UIA apps shaped like pywinauto dumps. They exist so the engine can be exercised on any OS.
They are fixtures, NOT evidence of real-world accuracy: real accuracy needs the Windows benchmark
(collect_windows.py + a real-app run)."""
from __future__ import annotations


def N(type_, name="", aid="", children=None, handle=None, **kw):
    d = {"type": type_, "name": name, "aid": aid, "handle": handle}
    d.update(kw)
    if children is not None:
        d["children"] = children
    return d


PAGES = {
    "home": ["System", "Bluetooth & devices", "Network & internet", "Personalization", "Accounts", "Privacy & security", "Windows Update"],
    "System": ["Display", "Sound", "Notifications", "Focus", "Power & battery", "Storage"],
}


class SettingsSim:
    app = "SystemSettings.exe"

    def __init__(self):
        self.page, self.query = "home", ""
        self.toggles = {"Notifications": "on", "Allow notifications to play sounds": "on",
                        "Show notifications on the lock screen": "off", "Do not disturb": "off"}
        self.fail_next_invoke = 0
        self.log = []

    def observe(self):
        p = self.page
        body = []
        if p != "home":
            body.append(N("Button", "Back", "NavigationBackButton", handle="back"))
        if p == "home":
            body.append(N("Edit", "Find a setting", "SearchBox", handle="search", value=self.query))
            body.append(N("Text", "Settings home", handle="h:home"))
            body += [N("ListItem", t, f"Nav_{t.split()[0]}", handle=f"nav:{t}") for t in PAGES["home"]]
        elif p == "System":
            body.append(N("Text", "System", handle="h:System"))
            body += [N("ListItem", t, "", handle=f"nav:{t}") for t in PAGES["System"]]
        elif p == "search":
            body.append(N("Text", "Search results", handle="h:search"))
            hits = [t for pg in PAGES.values() for t in pg if any(w[:5] in t.lower() for w in self.query.lower().split())]
            body += [N("ListItem", t, "", handle=f"nav:{t}") for t in dict.fromkeys(hits)]
        elif p == "Notifications":
            body.append(N("Text", "Notifications", handle="h:Notifications"))
            body.append(N("Pane", "Notification toggles", children=[
                N("CheckBox", n, "Tgl_" + n.split()[0], handle=f"tg:{n}", toggle=self.toggles[n], patterns=["Toggle"])
                for n in ("Notifications", "Allow notifications to play sounds", "Show notifications on the lock screen")]))
        elif p == "Focus":
            body.append(N("Text", "Focus", handle="h:Focus"))
            body.append(N("CheckBox", "Do not disturb", "DND", handle="tg:Do not disturb", toggle=self.toggles["Do not disturb"], patterns=["Toggle"]))
        else:
            body.append(N("Text", p, handle=f"h:{p}"))
        return N("Window", "Settings", "SettingsWindow", [N("Pane", "Main content", "", body, handle="main")], handle="win")

    def perform(self, action, node, payload=None):
        h = node.handle
        self.log.append((action, h))
        if action in ("invoke", "select", "click") and self.fail_next_invoke and action == "invoke":
            self.fail_next_invoke -= 1
            return True                                   # silent no-op, like a flaky Invoke pattern
        if h == "back":
            self.page = "home" if self.page in ("System", "search") else "System"
        elif h.startswith("nav:"):
            self.page = h[4:]
        elif h.startswith("tg:") and action in ("toggle", "click"):
            k = h[3:]
            self.toggles[k] = "off" if self.toggles[k] == "on" else "on"
        elif h == "search" and action == "set_text":
            self.query = payload or ""
            self.page = "search" if self.query else "home"
        else:
            return False
        return True


class NotepadSim:
    app = "notepad.exe"

    def __init__(self):
        self.text, self.dirty, self.menu, self.dialog, self.closed = "", False, False, False, False
        self.fail_next_invoke = 0

    def observe(self):
        if self.closed:
            return None
        items = [N("MenuItem", "File", "File", handle="m:File"), N("MenuItem", "Edit", "Edit", handle="m:Edit"),
                 N("MenuItem", "View", "View", handle="m:View")]
        if self.menu:
            items[0]["children"] = [N("MenuItem", t, "", handle=f"mi:{t}") for t in ("New", "Open", "Save", "Exit")]
        root = N("Window", "Untitled - Notepad" if not self.dirty else "*Untitled - Notepad", "NotepadWindow", [
            N("Pane", "Title Bar", "TitleBar", [N("Button", "Minimize", "Minimize", handle="min"), N("Button", "Maximize", "Maximize", handle="max"),
                                                N("Button", "Close", "Close", handle="close:title")], handle="tb"),
            N("MenuBar", "Application", "MenuBar", items, handle="mb"),
            N("Pane", "Tab Strip", "TabStrip", [N("TabItem", "Untitled", "Tab1", [N("Button", "Close", "CloseTab", handle="close:tab")], handle="tab", selected=True)], handle="ts"),
            N("Document", "Text editor", "RichEditD2DPT", handle="doc", value=self.text, focused=True),
        ], handle="win")
        if self.dialog:
            root["children"].append(N("Window", "Notepad", "Dlg", [
                N("Text", "Do you want to save changes to Untitled?", handle="dtxt"),
                N("Button", "Save", "Save", handle="d:save"), N("Button", "Don't Save", "DontSave", handle="d:dont"),
                N("Button", "Cancel", "Cancel", handle="d:cancel")], handle="dlg", modal=True, cls="#32770"))
        return root

    def perform(self, action, node, payload=None):
        h = node.handle
        if action == "invoke" and self.fail_next_invoke:
            self.fail_next_invoke -= 1
            return True
        if h == "doc" and action == "set_text":
            self.text, self.dirty = payload or "", bool(payload)
        elif h == "m:File":
            self.menu = not self.menu
        elif h.startswith("mi:"):
            self.menu = False
            if h == "mi:Exit":
                self.dialog, self.closed = (self.dirty, not self.dirty)
        elif h.startswith("close:"):
            self.dialog, self.closed = (self.dirty, not self.dirty)
        elif action == "close_window":
            self.dialog, self.closed = (self.dirty, not self.dirty)
        elif h == "d:cancel":
            self.dialog = False
        elif h == "d:dont":
            self.closed = True
        elif h == "d:save":
            self.dirty, self.dialog, self.closed = False, False, True
        elif h in ("min", "max", "m:Edit", "m:View"):
            pass
        else:
            return False
        return True


def synthetic_tree(n_nodes: int, seed: int = 1):
    """Explorer-like tree of ~n_nodes for LATENCY measurement only (names drawn from a small vocabulary)."""
    import random
    r = random.Random(seed)
    words = "report invoice photo budget notes draft archive music video project backup scan resume travel recipe".split()
    items = [N("ListItem", f"{r.choice(words).title()} {r.choice(words)} {i}.txt", f"Item{i}", handle=i,
               children=[N("Text", "Date modified", "", handle=-i), N("Text", "Type", "", handle=-i)]) for i in range(max(1, (n_nodes - 20) // 3))]
    nav = [N("TreeItem", t, "", handle=f"nav{t}") for t in ("Home", "Desktop", "Downloads", "Documents", "Pictures", "Music", "Videos", "This PC")]
    return N("Window", "File Explorer", "Explorer", [
        N("Pane", "Navigation pane", "Nav", nav),
        N("Edit", "Search Documents", "SearchEditBox"),
        N("Button", "Settings", "SettingsBtn"),
        N("List", "Items View", "ItemsView", items)])
