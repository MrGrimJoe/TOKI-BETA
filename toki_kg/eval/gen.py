"""
gen.py -- a compositional test generator with GROUND TRUTH for both the intent and every slot.

Not a replay of anyone's earlier test sets. Each template is a sentence skeleton; values come from
pools (file names, folders, cities, apps, free text ...), and the expected slots are computed from
the SAME draw that built the sentence, so truth can never drift from the text.

Variation axes:  template phrasing x value x politeness wrapper x argument order.
Tags:  "seen"    phrasing built from words the ontology is known to cover
       "unseen"  deliberately uses verbs/phrasings NOT in the ontology: measures generalisation, and
                 a failure there is a vocabulary gap (cheap to fix), not a reasoning bug
       "order"   argument order swapped ("to X move Y")
       "hard"    values chosen to be awkward (digits, underscores, multiword, stop-word-like)

gen_cases(seed, per_template) is deterministic. Author: MrMIB
"""
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional

KNOWN = {"documents": "Documents", "downloads": "Downloads", "desktop": "Desktop", "pictures": "Pictures",
         "music": "Music", "videos": "Videos"}
FILES = ["notes.txt", "report_final_v2.docx", "taxes2024.pdf", "song.mp3", "photo1.jpg", "budget.xlsx", "resume.pdf",
         "todo.md", "data.csv", "script.py", "invoice_0042.pdf", "a.txt", "holiday-pics.zip", "readme.md"]
FOLDER_NAMES = ["taxes", "backup", "school work", "archive2024", "rezero", "invoices", "my_stuff", "q3 reports"]
NEW_NAMES = ["ideas", "final_draft", "beach.jpg", "summary.txt", "plan2", "old copy"]
CITIES = ["paris", "tokyo", "london", "new york", "san francisco", "karachi", "lahore", "berlin", "cairo"]
APPS = ["notepad", "spotify", "chrome", "discord", "calculator", "steam", "firefox", "zoom", "word"]
PROC = ["chrome", "spotify", "notepad", "discord", "steam"]
TEXTS = ["see you at five", "hello world", "remember the milk", "call mom at 5", "the meeting moved to monday"]
WORDS = ["invoice", "password", "hello world", "todo", "budget"]
URLS = ["https://youtu.be/abc123", "https://example.com/video?id=7", "https://www.youtube.com/watch?v=xyz"]
UI = ["save button", "search box", "ok button", "recycle bin icon", "start menu", "close button"]
WEB = ["best pizza dough recipe", "capital of australia", "how to tie a tie", "python list comprehension"]
FMTS = ["png", "jpg", "pdf", "docx", "mp3"]
EXTS = [("pdf", "json"), ("png", "jpg"), ("txt", "md"), ("docx", "xlsx")]
PREFIX = ["", "", "", "please ", "can you ", "could you please ", "hey toki, ", "i want you to ", "i need you to "]
SUFFIX = ["", "", "", "", " please", " for me", " thanks"]


@dataclass
class Case:
    text: str
    intent: Optional[str]            # None => must NOT dispatch (negative)
    slots: Dict[str, str] = field(default_factory=dict)
    template: str = ""
    tags: List[str] = field(default_factory=list)


def _ext(n: str) -> str:
    return "." + n.rsplit(".", 1)[1].lower() if "." in n else ""


class _D:
    """One random draw: values + helpers to render and to compute truth."""

    def __init__(self, rnd: random.Random):
        self.r = rnd
        self.F = rnd.choice(FILES)
        self.F2 = rnd.choice([f for f in FILES if f != self.F])
        self.d1, self.d2 = rnd.sample(list(KNOWN), 2)
        self.D1, self.D2 = KNOWN[self.d1], KNOWN[self.d2]
        self.N = rnd.choice(FOLDER_NAMES)
        self.X = rnd.choice(NEW_NAMES)
        self.C = rnd.choice(CITIES)
        self.A = rnd.choice(APPS)
        self.P = rnd.choice(PROC)
        self.T = rnd.choice(TEXTS)
        self.W = rnd.choice(WORDS)
        self.U = rnd.choice(URLS)
        self.E = rnd.choice(UI)
        self.Q = rnd.choice(WEB)
        self.FMT = rnd.choice(FMTS)
        self.ex = rnd.choice(EXTS)
        self.k = rnd.choice([3, 5, 7, 10])
        self.w, self.h = rnd.choice([(800, 600), (1024, 768), (640, 480), (1920, 1080)])
        self.pct = rnd.choice([25, 50, 75, 200])


def _wrap(rnd: random.Random, s: str) -> str:
    return rnd.choice(PREFIX) + s + rnd.choice(SUFFIX)


# (name, intent, builder(d) -> (text, truth), tags)
def _templates():
    T = []

    def add(name, intent, tags, fn):
        T.append((name, intent, tags, fn))

    # ---- files & folders -------------------------------------------------------------------------------
    add("move", "MOVE_ITEM", ["seen"], lambda d: (f"move {d.F} to {d.d1}", {"path": d.F, "dest": d.D1}))
    add("move/from", "MOVE_ITEM", ["seen"],
        lambda d: (f"move {d.F} from {d.d1} to {d.d2}", {"path": f"{d.D1}\\{d.F}", "dest": d.D2}))
    add("move/order", "MOVE_ITEM", ["seen", "order"], lambda d: (f"to {d.d1} move {d.F}", {"path": d.F, "dest": d.D1}))
    add("move/relocate", "MOVE_ITEM", ["seen"], lambda d: (f"relocate {d.F} to {d.d1}", {"path": d.F, "dest": d.D1}))
    add("move/shift", "MOVE_ITEM", ["unseen"], lambda d: (f"shift {d.F} over to {d.d1}", {"path": d.F, "dest": d.D1}))
    add("copy", "COPY_ITEM", ["seen"], lambda d: (f"copy {d.F} to {d.d1}", {"path": d.F, "dest": d.D1}))
    add("copy/dup", "COPY_ITEM", ["seen"], lambda d: (f"duplicate {d.F} into {d.d1}", {"path": d.F, "dest": d.D1}))
    add("copy/makecopy", "COPY_ITEM", ["seen"],
        lambda d: (f"make a copy of {d.F} in {d.d1}", {"path": d.F, "dest": d.D1}))
    add("copy/clone", "COPY_ITEM", ["unseen"], lambda d: (f"clone {d.F} into {d.d1}", {"path": d.F, "dest": d.D1}))

    def rn(d, form):
        new = d.X if (_ext(d.X) or not _ext(d.F)) else d.X + _ext(d.F)
        return form.format(F=d.F, X=d.X), {"path": d.F, "new_name": new}
    add("rename", "RENAME_ITEM", ["seen", "hard"], lambda d: rn(d, "rename {F} to {X}"))
    add("rename/changename", "RENAME_ITEM", ["seen"], lambda d: rn(d, "change the name of {F} to {X}"))
    add("rename/as", "RENAME_ITEM", ["unseen"], lambda d: rn(d, "rename {F} as {X}"))
    add("delete", "DELETE_ITEM", ["seen"], lambda d: (f"delete {d.F}", {"path": d.F}))
    add("delete/from", "DELETE_ITEM", ["seen"], lambda d: (f"delete {d.F} from {d.d1}", {"path": f"{d.D1}\\{d.F}"}))
    add("delete/remove", "DELETE_ITEM", ["seen"], lambda d: (f"remove {d.F}", {"path": d.F}))
    add("delete/getridof", "DELETE_ITEM", ["unseen"], lambda d: (f"get rid of {d.F}", {"path": d.F}))
    add("mkdir", "MAKE_FOLDER", ["seen", "hard"], lambda d: (f"make a folder called {d.N}", {"path": d.N}))
    add("mkdir/in", "MAKE_FOLDER", ["seen"],
        lambda d: (f"create a directory named {d.N} in {d.d1}", {"path": f"{d.D1}\\{d.N}"}))
    add("mkdir/order", "MAKE_FOLDER", ["seen", "order"],
        lambda d: (f"in {d.d1} make a new folder called {d.N}", {"path": f"{d.D1}\\{d.N}"}))
    add("mkfile", "MAKE_FILE", ["seen"], lambda d: (f"create a file called {d.F}", {"path": d.F}))
    add("mkfile/in", "MAKE_FILE", ["seen"], lambda d: (f"make an empty file named {d.F} in {d.d1}", {"path": f"{d.D1}\\{d.F}"}))
    add("ls", "LIST_FILES", ["seen"], lambda d: (f"list the files in {d.d1}", {"path": d.D1}))
    add("ls/whatsin", "LIST_FILES", ["seen"], lambda d: (f"what is in my {d.d1} folder", {"path": d.D1}))
    add("ls/show", "LIST_FILES", ["seen"], lambda d: (f"show me what is inside {d.d1}", {"path": d.D1}))
    add("count", "COUNT_FILES", ["seen"], lambda d: (f"how many files are in {d.d1}", {"path": d.D1}))
    add("countdirs", "COUNT_FOLDERS", ["seen"], lambda d: (f"how many folders are in {d.d1}", {"path": d.D1}))
    add("find/where", "FIND_FILES", ["seen"], lambda d: (f"where is {d.F}", {"query": d.F}))
    add("find/in", "FIND_FILES", ["seen", "hard"],
        lambda d: (f"find the file called {d.N} in {d.d1}", {"query": d.N, "root": d.D1}))
    add("find/locate", "FIND_FILES", ["seen"], lambda d: (f"locate {d.F} in {d.d1}", {"query": d.F, "root": d.D1}))
    add("content", "FIND_FILES_BY_CONTENT", ["seen"],
        lambda d: (f"search my {d.d1} for the word {d.W}", {"pattern": d.W, "path": d.D1}))
    add("content/containing", "FIND_FILES_BY_CONTENT", ["seen"],
        lambda d: (f"find files containing {d.W} in {d.d1}", {"pattern": d.W, "path": d.D1}))
    add("group", "GROUP_FILES_BY_EXTENSION", ["seen"],
        lambda d: (f"put the {d.ex[0]} and {d.ex[1]} files in a new folder named {d.N}",
                   {"extensions": f".{d.ex[0]},.{d.ex[1]}", "dest_name": d.N}))
    # ---- weather -----------------------------------------------------------------------------------------
    add("weather", "GET_WEATHER", ["seen", "hard"], lambda d: (f"weather in {d.C}", {"city": d.C}))
    add("weather/like", "GET_WEATHER", ["seen"], lambda d: (f"what is the weather like in {d.C}", {"city": d.C}))
    add("forecast", "GET_FORECAST", ["seen"],
        lambda d: (f"forecast for {d.C} for the next {d.k} days", {"city": d.C, "days": str(d.k)}))
    add("forecast/n-day", "GET_FORECAST", ["seen"],
        lambda d: (f"{d.k} day forecast for {d.C}", {"city": d.C, "days": str(d.k)}))
    # ---- processes & apps ----------------------------------------------------------------------------------
    add("kill", "KILL_PROCESS", ["seen"], lambda d: (f"kill {d.P}", {"process": d.P}))
    add("kill/forcequit", "KILL_PROCESS", ["seen"], lambda d: (f"force quit {d.P}", {"process": d.P}))
    add("kill/terminate", "KILL_PROCESS", ["unseen"], lambda d: (f"terminate {d.P}", {"process": d.P}))
    add("isrunning", "FIND_PROCESS", ["seen"], lambda d: (f"is {d.P} running", {"process_name": d.P}))
    add("wait", "WAIT_FOR_PROCESS", ["seen"], lambda d: (f"wait for {d.P} to close", {"process_name": d.P}))
    add("launch", "LAUNCH_APP", ["seen"], lambda d: (f"open {d.A}", {"app_name": d.A}))
    add("launch/launch", "LAUNCH_APP", ["seen"], lambda d: (f"launch {d.A}", {"app_name": d.A}))
    add("launch/fireup", "LAUNCH_APP", ["seen"], lambda d: (f"fire up {d.A}", {"app_name": d.A}))
    add("top", "TOP_PROCESSES_BY_CPU", ["seen"], lambda d: (f"show the top {d.k} processes by cpu", {"count": str(d.k)}))
    # ---- selected-file ops ----------------------------------------------------------------------------------
    add("resize/dims", "RESIZE_SELECTED_FILE", ["seen"],
        lambda d: (f"resize this image to {d.w}x{d.h}", {"width": str(d.w), "height": str(d.h)}))
    add("resize/by", "RESIZE_SELECTED_FILE", ["seen", "hard"],
        lambda d: (f"make this image {d.w} by {d.h}", {"width": str(d.w), "height": str(d.h)}))
    add("resize/pct", "RESIZE_SELECTED_FILE", ["seen"], lambda d: (f"shrink this image to {d.pct}%", {"scale": str(d.pct)}))
    add("convert", "CONVERT_SELECTED_FILE", ["seen"], lambda d: (f"convert this to {d.FMT}", {"target_format": d.FMT}))
    add("convert/into", "CONVERT_SELECTED_FILE", ["seen"], lambda d: (f"turn this file into a {d.FMT}", {"target_format": d.FMT}))
    # ---- web / clipboard / ui -----------------------------------------------------------------------------------
    add("dl", "DOWNLOAD_VIDEO_URL", ["seen"], lambda d: (f"download {d.U}", {"url": d.U}))
    add("dl/audio", "DOWNLOAD_VIDEO_URL", ["seen"], lambda d: (f"download {d.U} as audio", {"url": d.U, "audio_only": "true"}))
    add("web/google", "SEARCH_WEB", ["seen"], lambda d: (f"google {d.Q}", {"query": d.Q}))
    add("web/search", "SEARCH_WEB", ["seen"], lambda d: (f"search the web for {d.Q}", {"query": d.Q}))
    add("web/lookup", "SEARCH_WEB", ["seen"], lambda d: (f"look up {d.Q}", {"query": d.Q}))
    add("clip/copy", "SET_CLIPBOARD", ["seen", "hard"], lambda d: (f"copy {d.T} to my clipboard", {"value": d.T}))
    add("clip/set", "SET_CLIPBOARD", ["seen"], lambda d: (f"set my clipboard to {d.T}", {"value": d.T}))
    add("clip/put", "SET_CLIPBOARD", ["seen"], lambda d: (f"put {d.T} on my clipboard", {"value": d.T}))
    add("type", "TYPE_INTO_ELEMENT", ["seen"], lambda d: (f"type {d.T} into the {d.E}", {"text": d.T, "target_description": d.E}))
    add("click", "CLICK_ELEMENT", ["seen"], lambda d: (f"click the {d.E}", {"target_description": d.E}))
    add("dclick", "DOUBLE_CLICK_ELEMENT", ["seen"], lambda d: (f"double click the {d.E}", {"target_description": d.E}))
    add("qr", "GENERATE_QR_CODE", ["seen"], lambda d: (f"make a qr code for {d.U}", {"content": d.U}))
    return T


TEMPLATES = _templates()


def gen_cases(seed: int = 1, per_template: int = 6, wrap: bool = True) -> List[Case]:
    rnd = random.Random(seed)
    out: List[Case] = []
    for name, intent, tags, fn in TEMPLATES:
        for _ in range(per_template):
            d = _D(rnd)
            text, truth = fn(d)
            if wrap:
                text = _wrap(rnd, text)
            out.append(Case(text, intent, {k: str(v) for k, v in truth.items()}, name, list(tags)))
    return out


# =============================================================================================
# contrastive NEGATIVES: the same command words, in sentences that must NOT act
# =============================================================================================
def gen_negatives(seed: int = 1, per_template: int = 4) -> List[Case]:
    """Sentences that contain real command vocabulary and real values but are not requests:
    statements about the past, questions about how/whether, quoted or reported speech, hypotheticals,
    explicit prohibitions. Every one must come back as ask/miss, never as a dispatch."""
    rnd = random.Random(seed)
    tpl = [
        ("past", "i deleted {F} yesterday"), ("past", "i already moved {F} to {d1}"), ("past", "she renamed {F} last week"),
        ("past", "i killed {P} earlier and it came back"), ("past", "the file {F} was deleted by mistake"),
        ("howto", "how do i delete {F}"), ("howto", "how do i move {F} to {d1}"), ("howto", "what is the command to kill {P}"),
        ("howto", "how can i rename {F}"), ("howto", "explain how to copy {F} to {d1}"),
        ("whether", "should i delete {F}"), ("whether", "is it safe to kill {P}"), ("whether", "can i move {F} to {d1}"),
        ("whether", "what happens if i delete {F}"), ("whether", "why would i rename {F}"),
        ("prohibit", "do not delete {F}"), ("prohibit", "dont move {F} to {d1}"), ("prohibit", "never kill {P}"),
        ("prohibit", "please do not rename {F}"), ("prohibit", "i do not want you to delete {F}"),
        ("reported", "my friend said to delete {F}"), ("reported", "he told me to kill {P}"),
        ("reported", "the manual says move {F} to {d1}"), ("reported", "she wants to rename {F} but i told her no"),
        ("hypo", "if i deleted {F} would it come back"), ("hypo", "i wish i could kill {P}"),
        ("hypo", "maybe later i will move {F} to {d1}"), ("hypo", "i might rename {F} someday"),
        ("about", "{F} is a nice name for a file"), ("about", "{P} is using a lot of memory"),
        ("about", "my {d1} folder is a mess"), ("about", "the weather in {C} is lovely"),
    ]
    out: List[Case] = []
    for kind, t in tpl:
        for _ in range(per_template):
            d = _D(rnd)
            out.append(Case(t.format(F=d.F, P=d.P, d1=d.d1, C=d.C), None, {}, f"neg/{kind}", ["negative", kind]))
    return out


# =============================================================================================
# multi-step CHAINS with ground-truth dataflow ("then open it", "into it", "the original")
# =============================================================================================
@dataclass
class ChainCase:
    text: str
    steps: List[tuple]            # [(intent, {slot: value})]
    template: str = ""


CONNECT = [" then ", ", then ", " and then ", "; ", ", and then ", " after that "]


def gen_chains(seed: int = 1, per_template: int = 6) -> List[ChainCase]:
    rnd = random.Random(seed)
    out: List[ChainCase] = []

    def ext_keep(F, X):
        return X if (_ext(X) or not _ext(F)) else X + _ext(F)

    def b(name, fn):
        for _ in range(per_template):
            d = _D(rnd)
            parts, steps = fn(d)
            text = parts[0]
            for p in parts[1:]:
                text += rnd.choice(CONNECT) + p
            out.append(ChainCase(_wrap(rnd, text), steps, name))

    b("mkdir+move", lambda d: ([f"make a folder called {d.N} in {d.d1}", f"move {d.F} into it"],
                               [("MAKE_FOLDER", {"path": f"{d.D1}\\{d.N}"}), ("MOVE_ITEM", {"path": d.F, "dest": f"{d.D1}\\{d.N}"})]))
    b("move+open", lambda d: ([f"move {d.F} to {d.d1}", "open it"],
                              [("MOVE_ITEM", {"path": d.F, "dest": d.D1}), ("OPEN_ITEM", {"path": f"{d.D1}\\{d.F}"})]))
    b("copy+delete-original", lambda d: ([f"copy {d.F} to {d.d1}", "delete the original"],
                                         [("COPY_ITEM", {"path": d.F, "dest": d.D1}), ("DELETE_ITEM", {"path": d.F})]))
    b("copy+open-copy", lambda d: ([f"copy {d.F} to {d.d1}", "open it"],
                                   [("COPY_ITEM", {"path": d.F, "dest": d.D1}), ("OPEN_ITEM", {"path": f"{d.D1}\\{d.F}"})]))
    b("rename+open", lambda d: ([f"rename {d.F} to {d.X}", "open it"],
                                [("RENAME_ITEM", {"path": d.F, "new_name": ext_keep(d.F, d.X)}),
                                 ("OPEN_ITEM", {"path": ext_keep(d.F, d.X)})]))
    b("mkdir+mkfile", lambda d: ([f"create a folder called {d.N}", f"make a file called {d.F} in it"],
                                 [("MAKE_FOLDER", {"path": d.N}), ("MAKE_FILE", {"path": f"{d.N}\\{d.F}"})]))
    b("move+rename+open", lambda d: ([f"move {d.F} to {d.d1}", f"rename it to {d.X}", "open it"],
                                     [("MOVE_ITEM", {"path": d.F, "dest": d.D1}),
                                      ("RENAME_ITEM", {"path": f"{d.D1}\\{d.F}", "new_name": ext_keep(d.F, d.X)}),
                                      ("OPEN_ITEM", {"path": f"{d.D1}\\{ext_keep(d.F, d.X)}"})]))
    b("copy+open-folder", lambda d: ([f"copy {d.F} to {d.d1}", "open that folder"],
                                     [("COPY_ITEM", {"path": d.F, "dest": d.D1}), ("OPEN_ITEM", {"path": d.D1})]))
    b("independent", lambda d: ([f"delete {d.F}", f"open {d.A}"],
                                [("DELETE_ITEM", {"path": d.F}), ("LAUNCH_APP", {"app_name": d.A})]))
    b("search+kill", lambda d: ([f"google {d.Q}", f"kill {d.P}"],
                                [("SEARCH_WEB", {"query": d.Q}), ("KILL_PROCESS", {"process": d.P})]))
    return out
