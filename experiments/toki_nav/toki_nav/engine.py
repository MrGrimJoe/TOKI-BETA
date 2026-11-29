"""One-action-at-a-time navigation loop: parse -> observe -> rank -> act -> verify -> repeat."""
from __future__ import annotations
import re, time, uuid
from dataclasses import dataclass, field
from . import lang, match
from .match import ACCEPT
from .memory import Memory
from .uia import Normalizer, Tree

DESTRUCTIVE = re.compile(r"\b(delete|remove|erase|format|uninstall|reset|discard|don'?t save|wipe|clear all)\b", re.I)


@dataclass
class Result:
    status: str                     # done|no_match|ambiguous|needs_user|needs_confirmation|failed|max_steps|stopped
    message: str = ""
    steps: list = field(default_factory=list)
    run_id: str = ""
    alternatives: list = field(default_factory=list)


class Engine:
    def __init__(self, driver, memory: Memory | None = None, app: str | None = None, max_steps=8):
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
        for step in range(self.max_steps):
            raw, tree = self._observe()
            if tree is None:                          # window gone
                if inst.intent == "close":
                    res.status, res.message = "done", "window closed"
                else:
                    res.status, res.message = "failed", "target window disappeared"
                break

            # ---- completion checks --------------------------------------------------
            if inst.intent == "navigate" and step > 0 and self._page_reached(tree, inst):
                res.status, res.message = "done", f"reached '{self._page_reached(tree, inst).name}' page"
                break

            # ---- intent specific candidate generation ---------------------------------------
            eff = inst
            if inst.intent == "close":
                non_gen = [t for t in inst.target if t not in lang.GENERIC and t != "close"]
                eff = lang.Instruction(inst.raw, "close", ["close"], "close", scope=inst.scope or ["title", "bar"])  # default: the window's own title-bar Close
            cands = match.rank(tree, eff, mem_hits, exclude=tried)
            if inst.intent == "type":
                cands = match.rank(tree, eff, mem_hits, exclude=tried) if inst.target else \
                    [c for c in match.rank(tree, lang.Instruction("", "type", ["editor", "text"]), None) ] or \
                    [match.Cand(n, 0.6, 0.6) for n in tree.nodes if n.ctype in ("Document", "Edit") and n.visible and n.enabled][:1]
            top = cands[0] if cands else None

            # ---- unexpected dialog guard -------------------------------------------------------------
            if tree.modal_root is not None and (top is None or top.score < ACCEPT):
                buttons = [n.name for n in tree.nodes if n.ctype == "Button" and tree.in_modal(n) and n.visible]
                res.status, res.alternatives = "needs_user", buttons
                res.message = f"blocked by dialog '{tree.nodes[tree.modal_root].name}': choose one of {buttons}"
                self._record(run_id, inst, tree, raw, None, 0, "blocked", "dialog")
                break

            # ---- fallback: close window / search box -----------------------------------------------------------
            if inst.intent == "close" and (top is None or top.score < ACCEPT):
                ok = self.driver.perform("close_window", tree.nodes[0])
                self._record(run_id, inst, tree, raw, tree.nodes[0], 1.0, "close_window", "fallback")
                res.steps.append({"step": step, "action": "close_window", "target": tree.nodes[0].name, "verified": ok})
                continue
            # ---- hop: target not on this page; follow a navigation item that names it ----------------
            if (top is None or top.score < ACCEPT) and inst.intent in ("set_state", "select", "click", "activate"):
                nav = match.rank(tree, inst, mem_hits, exclude=tried, intent="navigate")
                nav = [c for c in nav if c.node.toggle is None and c.node.ctype != "Edit"]
                if nav and nav[0].score >= ACCEPT and not match.is_ambiguous(nav):
                    hn = nav[0].node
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
            if DESTRUCTIVE.search(node.name) and not DESTRUCTIVE.search(inst.raw) and not confirm_destructive:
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
            raw2, tree2 = self._observe()
            verified = self._verify(inst, action, node, tree, tree2, payload)
            if not verified and ok and action != "click" and tree2 is not None:      # flaky pattern -> physical click once
                self.driver.perform("click", node)
                raw2, tree2 = self._observe()
                verified = self._verify(inst, "click", node, tree, tree2, payload)
                action += "+click"
            res.steps.append({"step": step, "action": action, "target": node.name or node.aid, "score": round(top.score, 2),
                              "why": top.why, "verified": verified})
            if not verified:
                tried.add(node.id)
                continue
            if inst.intent == "close" and tree2 is None:
                res.status, res.message = "done", "window closed"; self._credit(inst, node, tree, top); break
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
