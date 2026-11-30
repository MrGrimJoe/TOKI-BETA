"""One-action-at-a-time navigation loop: parse -> observe -> rank -> act -> verify -> repeat.

Closing is deliberately narrow: the whole window is closed only when the user named it (or nothing), at most once;
naming anything else ("the tab", "the sidebar") only ever presses a Close control that belongs to that thing."""
from __future__ import annotations
import re, time, uuid
from dataclasses import dataclass, field
from . import lang, match
from .match import ACCEPT
from .memory import Memory
from .uia import Normalizer, Tree

DESTRUCTIVE = re.compile(r"\b(delete|remove|erase|format|uninstall|reset|discard|don'?t save|wipe|clear all)\b", re.I)
# words in a close request that can still mean "the whole window"
WINDOW_WORDS = {"window", "app", "application", "program", "current", "active", "whole", "entire", "title", "bar", "close"}
DIALOG_WORDS = {"dialog", "dialogue", "box", "prompt", "message", "notification"}


def _needs_ok(name: str, instruction: str) -> bool:
    """True when `name` looks destructive and the instruction didn't use that same destructive word."""
    said = {m.lower().replace("'", "") for m in DESTRUCTIVE.findall(instruction)}
    return any(m.lower().replace("'", "") not in said for m in DESTRUCTIVE.findall(name))


@dataclass
class Result:
    status: str                     # done|no_match|ambiguous|needs_user|needs_confirmation|failed|max_steps|stopped
    message: str = ""
    steps: list = field(default_factory=list)
    run_id: str = ""
    alternatives: list = field(default_factory=list)


class Engine:
    def __init__(self, driver, memory: Memory | None = None, app: str | None = None, max_steps=8, settle=1.0):
        self.settle = settle                          # seconds to give a slow window before judging an action
        self.driver = driver
        self.mem = memory or Memory()
        self.norm = Normalizer()
        self.app = app or getattr(driver, "app", "unknown")
        self.max_steps = max_steps
        self.runs: dict[str, dict] = {}
        self.last_run: str | None = None

    # ------------------------------------------------------------------ helpers
    def _observe(self):
        raw = self.driver.observe()
        if raw is None:
            return None, None
        return raw, self.norm.normalize(raw, self.app)

    @staticmethod
    def _action_for(inst, node):
        p = node.patterns
        if inst.intent == "set_state":
            return "toggle" if "Toggle" in p else "click"
        if inst.intent in ("type", "search"):
            return "set_text"
        if inst.intent == "select" and "SelectionItem" in p:
            return "select"
        if "Invoke" in p:
            return "invoke"
        if "SelectionItem" in p:
            return "select"
        if "ExpandCollapse" in p:
            return "expand"
        return "click"

    @staticmethod
    def _page_reached(tree: Tree, inst):
        Tn = {t for t in inst.target if t not in lang.GENERIC}
        if not Tn:
            return False
        for n in tree.nodes:
            if not n.visible or not tree.in_modal(n):
                continue
            if n.ctype in ("Text", "Header", "Window") or (n.selected and n.ctype in ("ListItem", "TabItem", "TreeItem")):
                nt = {t for t in n.toks if t not in lang.GENERIC}
                if (Tn <= nt and len(nt) <= len(Tn) + 2) if n.id else nt == Tn:
                    return n
        return None

    def _close_target(self, tree: Tree, inst):
        """The words naming something other than this window; empty means the window itself."""
        title = re.split(r"\s[-\u2013\u2014]\s", tree.window)[-1]
        own = set(lang.canon_tokens(title)) | set(lang.canon_tokens(re.sub(r"\.exe$", "", self.app, flags=re.I)))
        return [t for t in inst.target + inst.scope if t not in WINDOW_WORDS and t not in own]

    @staticmethod
    def _closes(tree: Tree, node, named):
        """Is pressing this Close control what was asked for?"""
        chain = [node] + [a for a in tree.ancestors(node, 3) if a.parent >= 0]   # the window's own title doesn't count
        words = {t for n in chain for t in (*n.toks, *n.atoks)}
        if named:
            required = set([t for t in named if t not in lang.GENERIC] or named)
            if tree.modal_root is not None and required <= DIALOG_WORDS:
                return True
            return required <= words
        if tree.modal_root is not None:
            return True
        return "title" in words or any(n.ctype == "TitleBar" for n in chain)

    @staticmethod
    def _search_box(tree: Tree, tried):
        for n in tree.nodes:
            if n.visible and n.enabled and n.ctype in ("Edit", "ComboBox") and ("search" in n.atoks or "search" in n.toks) and n.ckey not in tried:
                return n
        return None

    @staticmethod
    def _find_same(tree: Tree, ckey, pkey):
        for n in tree.nodes:
            if n.ckey == ckey and tree.pkey(n) == pkey:
                return n

    def _record(self, run_id, inst, tree, raw, chosen, score, action, why):
        from copy import deepcopy
        rec = self.runs.setdefault(run_id, {"run_id": run_id, "ts": time.time(), "app": self.app,
                                            "instruction": inst.raw, "phrase": inst.phrase_key, "intent": inst.intent, "steps": []})
        slim = _slim(raw)
        rec["steps"].append({"obs": slim, "window": tree.window, "chosen": chosen.ckey if chosen else None,
                             "parent": tree.pkey(chosen) if chosen else None, "name": chosen.name if chosen else None,
                             "score": round(score, 3), "action": action, "why": why})

    # ------------------------------------------------------------------- run
    def run(self, text: str, confirm_destructive=False) -> Result:
        inst = lang.parse(text)
        run_id = uuid.uuid4().hex[:12]
        self.last_run = run_id
        res = Result("failed", run_id=run_id)
        if inst.intent == "stop":
            res.status, res.message = "stopped", "task cancelled"
            return res
        mem_hits = self.mem.lookup(self.app, inst.phrase_key) if inst.phrase_key else {}
        tried, searched = set(), set()
        close_sent = False                            # the window has been told to close: never tell it twice
        for step in range(self.max_steps):
            raw, tree = self._observe()
            if tree is None:                          # window gone
                if inst.intent == "close":
                    res.status, res.message = "done", "window closed"
                else:
                    res.status, res.message = "failed", "target window disappeared"
                break

            # ---- completion checks --------------------------------------------------
            if close_sent:
                if tree.modal_root is not None:
                    self._blocked_by_dialog(res, tree)
                    self._record(run_id, inst, tree, raw, None, 0, "blocked", "dialog")
                else:
                    res.status, res.message = "failed", "asked the window to close, but it is still open"
                break
            if inst.intent == "navigate" and step > 0 and self._page_reached(tree, inst):
                res.status, res.message = "done", f"reached '{self._page_reached(tree, inst).name}' page"
                break

            # ---- intent specific candidate generation ---------------------------------------
            eff = inst
            named = []
            if inst.intent == "close":
                named = self._close_target(tree, inst)
                eff = lang.Instruction(inst.raw, "close", ["close"], "close", scope=named or ["title", "bar"])
            cands = match.rank(tree, eff, mem_hits, exclude=tried, limit=50 if inst.intent == "close" else 5)
            if inst.intent == "close":
                cands = [c for c in cands if c.why == "memory" or self._closes(tree, c.node, named)]
            if inst.intent == "type":
                cands = match.rank(tree, eff, mem_hits, exclude=tried) if inst.target else \
                    [c for c in match.rank(tree, lang.Instruction("", "type", ["editor", "text"]), None) ] or \
                    [match.Cand(n, 0.6, 0.6) for n in tree.nodes if n.ctype in ("Document", "Edit") and n.visible and n.enabled][:1]
            top = cands[0] if cands else None

            # ---- unexpected dialog guard -------------------------------------------------------------
            if tree.modal_root is not None and (top is None or top.score < ACCEPT):
                self._blocked_by_dialog(res, tree)
                self._record(run_id, inst, tree, raw, None, 0, "blocked", "dialog")
                break

            # ---- fallback: close window / search box -----------------------------------------------------------
            if inst.intent == "close" and (top is None or top.score < ACCEPT):
                if named:
                    res.status = "no_match"
                    res.message = f"found no Close control for '{' '.join(named)}', so nothing was closed"
                    self._record(run_id, inst, tree, raw, None, 0, "none", "low-confidence")
                    break
                ok = self.driver.perform("close_window", tree.nodes[0])
                self._record(run_id, inst, tree, raw, tree.nodes[0], 1.0, "close_window", "fallback")
                res.steps.append({"step": step, "action": "close_window", "target": tree.nodes[0].name, "verified": ok})
                if not ok:
                    res.status, res.message = "failed", "could not close the window"
                    break
                close_sent = True
                continue
            # ---- hop: target not on this page; follow a navigation item that names it ----------------
            if (top is None or top.score < ACCEPT) and inst.intent in ("set_state", "select", "click", "activate"):
                nav = match.rank(tree, inst, mem_hits, exclude=tried, intent="navigate")
                nav = [c for c in nav if c.node.toggle is None and c.node.ctype != "Edit"]
                if nav and nav[0].score >= ACCEPT and not match.is_ambiguous(nav):
                    hn = nav[0].node
                    if _needs_ok(hn.name, inst.raw) and not confirm_destructive:
                        res.status, res.message = "needs_confirmation", f"'{hn.name}' looks destructive"
                        self._record(run_id, inst, tree, raw, hn, nav[0].score, "none", "destructive")
                        break
                    act = self._action_for(lang.Instruction("", "navigate"), hn)
                    self._record(run_id, inst, tree, raw, hn, nav[0].score, act, "hop")
                    self.driver.perform(act, hn)
                    _, t2 = self._observe()
                    ok = t2 is not None and t2.sig != tree.sig
                    res.steps.append({"step": step, "action": act, "target": hn.name, "score": round(nav[0].score, 2), "why": "hop", "verified": ok})
                    tried.add(hn.id)
                    continue
            if (top is None or top.score < ACCEPT) and inst.intent in ("navigate", "click", "activate", "set_state", "select"):
                box = self._search_box(tree, searched)
                text_q = inst.target_text or " ".join(inst.target)
                if box is not None and text_q:
                    searched.add(box.ckey)
                    ok = self.driver.perform("set_text", box, text_q)
                    self._record(run_id, inst, tree, raw, box, 0.5, "set_text", "search-fallback")
                    res.steps.append({"step": step, "action": "set_text", "target": box.name, "text": text_q, "verified": ok})
                    continue
            if top is None or top.score < ACCEPT:
                res.status = "no_match"
                res.alternatives = [(c.node.name or c.node.aid, round(c.score, 2)) for c in cands[:3]]
                res.message = "no element matched confidently"
                self._record(run_id, inst, tree, raw, top.node if top else None, top.score if top else 0, "none", "low-confidence")
                break
            if match.is_ambiguous(cands):
                res.status = "ambiguous"
                res.alternatives = [(c.node.name or c.node.aid, c.node.id, round(c.score, 2)) for c in cands[:3]]
                res.message = "multiple equally good targets"
                self._record(run_id, inst, tree, raw, top.node, top.score, "none", "ambiguous")
                break

            node = top.node
            if _needs_ok(node.name, inst.raw) and not confirm_destructive:
                res.status, res.message = "needs_confirmation", f"'{node.name}' looks destructive"
                self._record(run_id, inst, tree, raw, node, top.score, "none", "destructive")
                break

            # ---- state-based completion --------------------------------------------------------------------
            if inst.intent == "set_state" and inst.state in ("on", "off") and node.toggle == inst.state:
                res.status, res.message = "done", f"'{node.name}' already {inst.state}"
                self._record(run_id, inst, tree, raw, node, top.score, "noop", top.why)
                self._credit(inst, node, tree, top)
                break

            action = self._action_for(inst, node)
            payload = inst.payload if action == "set_text" else None
            self._record(run_id, inst, tree, raw, node, top.score, action, top.why)
            ok = self.driver.perform(action, node, payload)
            tree2, verified = self._await_change(inst, action, node, tree, payload)
            # flaky pattern -> physical click once, and only after `settle` showed no change at all. (Real Windows needs
            # this: invoking Notepad's title-bar Close with unsaved text does nothing, a click opens the save dialog.)
            if not verified and ok and action != "click" and tree2 is not None:
                self.driver.perform("click", node)
                tree2, verified = self._await_change(inst, "click", node, tree, payload)
                action += "+click"
            res.steps.append({"step": step, "action": action, "target": node.name or node.aid, "score": round(top.score, 2),
                              "why": top.why, "verified": verified})
            if not verified:
                if inst.intent == "close":            # don't go on to press some other Close
                    res.status, res.message = "failed", f"pressed '{node.name or node.aid}', but nothing changed"
                    break
                tried.add(node.id)
                continue
            if inst.intent == "close":
                if tree2 is None:
                    res.status, res.message = "done", "window closed"
                elif named or tree.modal_root is not None:
                    res.status, res.message = "done", f"{action} on '{node.name or node.aid}' verified"
                else:
                    close_sent = True                 # look again: gone, or asking something
                    continue
                self._credit(inst, node, tree, top)
                break
            if inst.intent in ("set_state", "type", "search", "select", "click", "activate"):
                res.status, res.message = "done", f"{action} on '{node.name}' verified"
                self._credit(inst, node, tree, top)
                break
            if inst.intent == "navigate":
                if top.lex >= 0.9 or top.why == "memory":     # exact label match (or user-taught alias) + observed transition
                    res.status, res.message = "done", f"opened '{node.name}'"
                    self._credit(inst, node, tree, top)
                    break
        else:
            res.status, res.message = "max_steps", "step budget exhausted"
        if res.status == "failed" and not res.message:
            res.message = "no verified progress"
        rec = self.runs.get(run_id)
        if rec:
            rec.update(status=res.status)
            self.mem.log(rec)
        return res

    @staticmethod
    def _blocked_by_dialog(res, tree: Tree):
        buttons = [n.name for n in tree.nodes if n.ctype == "Button" and tree.in_modal(n) and n.visible]
        res.status, res.alternatives = "needs_user", buttons
        res.message = f"blocked by dialog '{tree.nodes[tree.modal_root].name}': choose one of {buttons}"

    def _await_change(self, inst, action, node, before: Tree, payload):
        """Look until the action shows or `settle` runs out. Acting again on a window that is merely slow would
        undo a toggle or press something twice."""
        end = time.monotonic() + self.settle
        while True:
            _, after = self._observe()
            verified = self._verify(inst, action, node, before, after, payload)
            if verified or time.monotonic() >= end:
                return after, verified
            time.sleep(0.1)

    def _credit(self, inst, node, tree, cand):
        if cand.why == "memory":
            self.mem.add_success(self.app, inst.phrase_key, node.ckey, tree.pkey(node))

    @staticmethod
    def _verify(inst, action, node, before: Tree, after: Tree | None, payload):
        if after is None:                       # the window vanished: that is an observable transition
            return True
        if action == "set_text":
            n2 = Engine._find_same(after, node.ckey, before.pkey(node))
            return bool(n2 and (n2.value or "").strip() == (payload or "").strip()) or after.sig != before.sig
        if action in ("toggle", "click") and inst.intent == "set_state":
            n2 = Engine._find_same(after, node.ckey, before.pkey(node))
            if n2 is None or n2.toggle is None:
                return after.sig != before.sig
            want = inst.state if inst.state in ("on", "off") else ("off" if node.toggle == "on" else "on")
            return n2.toggle == want
        return after.sig != before.sig

    # ----------------------------------------------------------------- corrections
    def correct(self, text: str | None = None, run_id: str | None = None, node_index: int | None = None, rerun=False):
        """'No, I meant X' (text) or an explicit element index from the preserved observation."""
        rid = run_id or self.last_run
        rec = self.runs.get(rid) or self.mem.load_record(rid)
        if not rec or not rec["steps"]:
            return {"ok": False, "reason": "unknown run"}
        step = rec["steps"][-1]
        tree = self.norm.normalize(_unslim(step["obs"]), self.app)           # original observation, preserved
        wrong = step["chosen"]
        orig = lang.parse(rec["instruction"])
        right = None
        if node_index is not None and 0 <= node_index < len(tree.nodes):
            right = tree.nodes[node_index]
        else:
            phrase = lang.parse_correction(text or "") or (text or "")
            tgt = lang.parse(phrase)
            probe = lang.Instruction(phrase, orig.intent if orig.intent != "stop" else "activate", tgt.target, tgt.target_text, scope=tgt.scope)
            ex = {n.id for n in tree.nodes if n.ckey == wrong and tree.pkey(n) == step["parent"]}
            c = match.rank(tree, probe, None, exclude=ex)
            if c and c[0].score >= ACCEPT and not match.is_ambiguous(c):
                right = c[0].node
        if right is None:
            return {"ok": False, "reason": "could not resolve the corrected target in the original observation"}
        if not right.visible or not right.enabled:
            return {"ok": False, "reason": "corrected element is hidden or disabled"}
        if right.ckey == wrong:
            return {"ok": False, "reason": "correction equals the original prediction"}
        self.mem.add_correction(app=self.app, window=step["window"], run_id=rid, phrase=orig.phrase_key,
                                instruction=rec["instruction"], wrong_ckey=wrong, right_ckey=right.ckey,
                                right_pkey=tree.pkey(right), right_name=right.name)
        out = {"ok": True, "learned": f"'{orig.phrase_key}' -> {right.ckey}", "run_id": rid}
        if rerun:
            out["rerun"] = self.run(rec["instruction"])
        return out


def _slim(raw):
    """Preserve an observation without live handles."""
    keep = ("type", "name", "aid", "enabled", "visible", "focused", "selected", "toggle", "value", "patterns", "modal")
    out = {k: raw[k] for k in keep if k in raw and raw[k] is not None}
    if raw.get("children"):
        out["children"] = [_slim(c) for c in raw["children"]]
    return out


def _unslim(o):
    return o
