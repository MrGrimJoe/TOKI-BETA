"""
slot_schema.py -- what each command's ARGUMENTS are and how they are told apart.

Reviewable data, like ontology_extension.py. slots.py reads it; nothing here runs.

An argument ("slot") is filled by reasoning over MENTIONS found in the message:
  kind      what the mention is      FILE, PATH, URL, QUOTED, NAME, FOLDER, KNOWN, BARE,
                                     DEICTIC, EXT, FORMAT, NUM, APP, SERVICE
  marker    the word that introduces it ("to", "from", "called", "in" ...)
Each slot says which kinds it accepts (and how well), which markers favour or
forbid it, and its preferred position. The solver picks the globally best
one-to-one assignment, so "move A to B" and "to B move A" come out the same.

Author: MrMIB
"""

# ---- vocabulary ------------------------------------------------------------------------------
KNOWN_FOLDERS = {
    "desktop": "Desktop", "documents": "Documents", "docs": "Documents", "downloads": "Downloads",
    "pictures": "Pictures", "pics": "Pictures", "music": "Music", "videos": "Videos",
}
# spoken drive names are handled in slots.py ("d drive", "c drive", "d:")

DEST_MARKERS = {"to", "into", "onto", "in", "inside", "within", "under", "towards", "over to", "in to"}
SRC_MARKERS = {"from", "of", "out of"}
NAME_MARKERS = {"called", "named", "titled", "as", "name"}
FOR_MARKERS = {"for", "about", "containing", "contain", "contains", "with", "including", "includes", "says", "saying"}
ALL_MARKERS = DEST_MARKERS | SRC_MARKERS | NAME_MARKERS | FOR_MARKERS | {"on", "at", "by", "across", "using"}

DETERMINERS = {"the", "a", "an", "my", "this", "that", "these", "those", "our", "your", "some", "any", "all",
               "every", "each", "new", "existing", "whole", "entire", "current"}
DEICTIC_WORDS = {"it", "this", "that", "these", "those", "them", "here", "there", "selected", "current"}
DEICTIC_NOUNS = {"file": "file", "folder": "folder", "directory": "folder", "one": "item", "image": "file",
                 "picture": "file", "archive": "file", "document": "file", "item": "item", "thing": "item",
                 "photo": "file", "path": "item", "video": "file",
                 "app": "app", "program": "app", "process": "app", "application": "app", "window": "app", "game": "app"}
FOLDER_WORDS = {"folder", "directory", "dir", "folders", "directories"}

EXT_WORDS = {"pdf", "docx", "doc", "txt", "json", "csv", "xlsx", "xls", "pptx", "ppt", "jpg", "jpeg", "png", "gif",
             "bmp", "webp", "mp3", "mp4", "wav", "zip", "rar", "7z", "py", "js", "html", "css", "xml", "md",
             "log", "ini", "exe", "bat", "ps1", "yaml", "yml", "sql", "svg", "mov", "avi", "mkv", "flac"}
EXT_CATEGORIES = {"images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"],
                  "image files": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"],
                  "photos": [".jpg", ".jpeg", ".png"],
                  "spreadsheets": [".xlsx", ".xls", ".csv"],
                  "archives": [".zip", ".rar", ".7z"]}
FORMAT_ALIASES = {"jpeg": "jpg", "word": "docx", "word document": "docx", "text": "txt", "markdown": "md",
                  "excel": "xlsx", "powerpoint": "pptx", "yml": "yaml"}
FORMAT_WORDS = EXT_WORDS | set(FORMAT_ALIASES)

NUMBER_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
                "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
                "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
SCALE_WORDS = {"half": 50, "quarter": 25, "double": 200, "twice": 200, "triple": 300, "third": 33}
QUALITY_WORDS = {"lowest": "low", "low": "low", "small": "low", "smaller": "low", "medium": "medium", "mid": "medium",
                 "balanced": "medium", "normal": "medium", "high": "high", "highest": "high", "best": "high",
                 "maximum": "high", "max": "high", "better": "high"}

# words that end a free-text / name span
SPAN_STOPS = {"and", "then", "also", "after", "before", "afterwards", "but", "so", "because", "when", "while"}
TIME_WORDS = {"today", "tomorrow", "tonight", "now", "right", "currently", "weekend", "week", "month",
              "morning", "evening", "yesterday", "next", "this", "coming", "days", "day"}
APP_NOISE = {"app", "application", "program", "software", "the", "a", "an", "my", "up", "for", "me", "please"}

# ---- kind compatibility ---------------------------------------------------------------------
# How well a mention KIND fits a slot TYPE (0 = never). Cue/anti markers adjust this per slot.
COMPAT = {
    "item":     {"FILE": 1.0, "PATH": 1.0, "FOLDER": 0.9, "KNOWN": 0.7, "DEICTIC": 0.85, "BARE": 0.4, "NAME": 0.8, "QUOTED": 0.7},
    "folder":   {"KNOWN": 1.0, "FOLDER": 1.0, "PATH": 1.0, "DEICTIC": 0.75, "NAME": 0.7, "BARE": 0.45, "QUOTED": 0.6},
    # copy/move may target a new file name ("copy a.txt to b.txt"), but a folder is far likelier
    "destination": {"KNOWN": 1.0, "FOLDER": 1.0, "PATH": 1.0, "DEICTIC": 0.75, "NAME": 0.7, "BARE": 0.45,
                    "QUOTED": 0.6, "FILE": 0.6},
    "newname":  {"FILE": 1.0, "NAME": 1.0, "QUOTED": 1.0, "BARE": 0.55, "FOLDER": 0.5},
    "destname": {"FOLDER": 1.0, "NAME": 1.0, "QUOTED": 1.0, "BARE": 0.55, "KNOWN": 0.5},
    "query":    {"FILE": 1.0, "NAME": 1.0, "QUOTED": 1.0, "BARE": 0.75, "EXT": 0.7},
    "filename": {"FILE": 1.0, "NAME": 1.0, "QUOTED": 0.9, "BARE": 0.5},
}


def S(slot, typ, req=False, pos=None, cues=(), anti=(), minscore=None):
    # An OPTIONAL slot must be earned (a marker or a strong kind), so a stray word is never taken as a value.
    if minscore is None:
        minscore = 0.45 if req else 0.6
    return {"slot": slot, "type": typ, "required": req, "pos": pos, "cues": set(cues), "anti": set(anti),
            "min": minscore}


# ---- per-intent argument specs ----------------------------------------------------------------
# type: an entry of COMPAT (solved jointly), or a bespoke extractor name in slots.py (prefix "x:").
SCHEMA = {
    "MOVE_ITEM": [S("path", "item", True, 0, SRC_MARKERS, DEST_MARKERS),
                  S("dest", "destination", True, 1, DEST_MARKERS, SRC_MARKERS)],
    "COPY_ITEM": [S("path", "item", True, 0, SRC_MARKERS, DEST_MARKERS),
                  S("dest", "destination", True, 1, DEST_MARKERS, SRC_MARKERS)],
    "RENAME_ITEM": [S("path", "item", True, 0, SRC_MARKERS, {"to", "as", "called", "named"}),
                    S("new_name", "newname", True, 1, {"to", "as", "called", "named", "into"}, SRC_MARKERS)],
    "DELETE_ITEM": [S("path", "item", True, 0)],
    "MAKE_FILE": [S("path", "filename", True, 0, NAME_MARKERS | {"named"}), ],
    "MAKE_FOLDER": [S("path", "folder", True, 0, NAME_MARKERS)],
    "READ_FILE": [S("path", "item", True, 0)],
    "OPEN_ITEM": [S("path", "item", True, 0)],
    "ITEM_PROPERTIES": [S("path", "item", True, 0)],
    "PATH_EXISTS": [S("path", "item", True, 0)],
    "RESOLVE_PATH": [S("path", "item", True, 0)],
    "SPLIT_PATH": [S("path", "item", True, 0)],
    "LIST_FILES": [S("path", "folder", False, 0)],
    "COUNT_FILES": [S("path", "folder", False, 0)],
    "COUNT_FOLDERS": [S("path", "folder", False, 0)],
    "FILE_TYPE_BREAKDOWN": [S("path", "folder", False, 0)],
    "FIND_DUPLICATE_FILES": [S("path", "folder", False, 0)],
    "EXPORT_FOLDER_LISTING_CSV": [S("path", "folder", False, 0)],
    "SORT_FOLDER_BY_TYPE": [S("path", "folder", False, 0)],
    "ORGANIZE_FILES_BY_TOPIC": [S("path", "folder", False, 0), S("include_suggestions", "x:suggest")],
    "FIND_FILES": [S("query", "query", True, 0, FOR_MARKERS | NAME_MARKERS, DEST_MARKERS),
                   S("root", "folder", False, 1, DEST_MARKERS | {"on"}, FOR_MARKERS)],
    "FIND_FILES_BY_CONTENT": [S("pattern", "x:pattern", True), S("path", "folder", False, 0, DEST_MARKERS)],
    "GROUP_FILES_BY_EXTENSION": [S("extensions", "x:extlist", True), S("dest_name", "destname", True, 0,
                                                                         NAME_MARKERS | DEST_MARKERS),
                                 S("path", "folder", False, 1, SRC_MARKERS | {"in"}, {"into", "to"})],
    # an optional "path": a file NAMED in the message overrides the selection (resize photo.jpg ... acts on photo.jpg)
    "COMPRESS_SELECTED_FILE": [S("quality", "x:quality"), S("path", "item", False, 0)],
    "CONVERT_SELECTED_FILE": [S("target_format", "x:format", True), S("path", "item", False, 0)],
    "RESIZE_SELECTED_FILE": [S("width", "x:dims"), S("height", "x:dims"), S("scale", "x:scale"), S("path", "item", False, 0)],
    "SAVE_CLIPBOARD_TO_FILE": [S("filename", "filename", False, 0, NAME_MARKERS | DEST_MARKERS),
                               S("extension", "x:clipext")],
    # content is optional on purpose: with none, the QR code is made from the clipboard (extractor.py design note)
    "GENERATE_QR_CODE": [S("content", "x:qrcontent"), S("filename", "filename", False, 0, NAME_MARKERS)],
    "DOWNLOAD_VIDEO_URL": [S("url", "x:url", True), S("audio_only", "x:audio")],
    "DOWNLOAD_PLAYING_VIDEO": [S("audio_only", "x:audio")],
    "LAUNCH_APP": [S("app_name", "x:app", True)],
    "KILL_PROCESS": [S("process", "x:process", True)],
    "FIND_PROCESS": [S("process_name", "x:process", True)],
    "WAIT_FOR_PROCESS": [S("process_name", "x:process", True)],
    "FIND_SERVICE": [S("service_name", "x:service", True)],
    "TOP_PROCESSES_BY_CPU": [S("count", "x:count")],
    "GET_WEATHER": [S("city", "x:city")],
    "GET_FORECAST": [S("city", "x:city"), S("days", "x:days")],
    "SEARCH_WEB": [S("query", "x:websearch", True)],
    # GET_TIME / GET_DATE only know LOCAL facts: a place is parsed so it can be refused clearly (see UNSUPPORTED)
    "GET_TIME": [S("city", "x:city")],
    "GET_DATE": [S("city", "x:city"), S("day_offset", "x:dayoffset")],
    "SET_CLIPBOARD": [S("value", "x:clipvalue", True)],
    "TYPE_INTO_ELEMENT": [S("text", "x:typetext", True), S("target_description", "x:target", True)],
    "CLICK_ELEMENT": [S("target_description", "x:target", True)],
    "DOUBLE_CLICK_ELEMENT": [S("target_description", "x:target", True)],
    "RIGHT_CLICK_ELEMENT": [S("target_description", "x:target", True)],
}

# Commands whose item can be located by a folder phrase: "move a.pdf FROM downloads", "make a folder in documents".
# The folder becomes a hidden `_loc` role and is composed into the path ("Downloads\\a.pdf"). For move/copy a bare
# "in" is far more likely the destination, so only "from"-style markers locate the source there.
LOC_INTENTS = {"MOVE_ITEM": SRC_MARKERS, "COPY_ITEM": SRC_MARKERS}
for _n in ("RENAME_ITEM", "DELETE_ITEM", "MAKE_FILE", "MAKE_FOLDER", "READ_FILE", "OPEN_ITEM", "ITEM_PROPERTIES",
           "PATH_EXISTS"):
    LOC_INTENTS[_n] = SRC_MARKERS | {"in", "inside", "on", "under", "within", "at"}

# At least one of these must be filled, or the command has nothing to do.
AT_LEAST_ONE = {"RESIZE_SELECTED_FILE": ["width", "height", "scale"]}

# What a step leaves behind for the next one: intent -> (entity kind, slot that names it, how)
#   "slot"  -> the entity is that slot's value;  "dest/slot" -> that slot inside the dest folder
PRODUCES = {
    "MAKE_FOLDER": ("folder", "path"), "MAKE_FILE": ("file", "path"),
    "COPY_ITEM": ("item", "dest"), "MOVE_ITEM": ("item", "dest"),
    "RENAME_ITEM": ("item", "new_name"),
    "GROUP_FILES_BY_EXTENSION": ("folder", "dest_name"),
    "GENERATE_QR_CODE": ("file", "filename"), "SAVE_CLIPBOARD_TO_FILE": ("file", "filename"),
}
# Entities a step merely *touches* (so "it" can refer to them later)
TOUCHES = {"OPEN_ITEM": ("item", "path"), "READ_FILE": ("file", "path"), "ITEM_PROPERTIES": ("item", "path"),
           "DELETE_ITEM": ("item", "path"), "LAUNCH_APP": ("app", "app_name"), "FIND_PROCESS": ("process", "process_name"),
           "KILL_PROCESS": ("process", "process"), "LIST_FILES": ("folder", "path"),
           "COUNT_FILES": ("folder", "path"), "COUNT_FOLDERS": ("folder", "path"),
           "FIND_DUPLICATE_FILES": ("folder", "path"), "SORT_FOLDER_BY_TYPE": ("folder", "path"),
           "ORGANIZE_FILES_BY_TOPIC": ("folder", "path"), "FILE_TYPE_BREAKDOWN": ("folder", "path"),
           "EXPORT_FOLDER_LISTING_CSV": ("folder", "path")}

# Clarifying questions, one per (slot); {path} etc. are filled from what IS known.
ASK = {
    "path": "Which file or folder do you mean?",
    "dest": "Where should I put {path}?",
    "new_name": "What should I rename {path} to?",
    "query": "What should I look for?",
    "pattern": "What text should I search for?",
    "target_format": "Which format should I convert it to?",
    "app_name": "Which app do you want me to open?",
    "process": "Which process do you mean?",
    "process_name": "Which process do you mean?",
    "service_name": "Which service do you mean?",
    "url": "What is the link?",
    "value": "What text should go on the clipboard?",
    "text": "What should I type?",
    "target_description": "Which button or field do you mean?",
    "extensions": "Which file types do you want to move?",
    "dest_name": "What should the new folder be called?",
    "content": "What should the QR code contain?",
    "_resize": "How big should it be: a width, a height, or a percentage?",
}

# Where the generic question reads badly, say it for the command.
ASK_INTENT = {
    ("MAKE_FOLDER", "path"): "What should the new folder be called?",
    ("MAKE_FILE", "path"): "What should the new file be called?",
    ("DELETE_ITEM", "path"): "Which file or folder should I delete?",
    ("OPEN_ITEM", "path"): "What should I open?",
    ("READ_FILE", "path"): "Which file should I read?",
    ("MOVE_ITEM", "path"): "Which file or folder should I move?",
    ("COPY_ITEM", "path"): "Which file or folder should I copy?",
    ("RENAME_ITEM", "path"): "Which file or folder should I rename?",
    ("FIND_FILES", "query"): "What file name should I look for?",
    ("SEARCH_WEB", "query"): "What should I search for?",
}

# Arguments the command's handler cannot honour. They are extracted (so nothing is silently dropped) and then turned
# into a question instead of a wrong answer ("what time is it in dallas" must not answer with the LOCAL time).
UNSUPPORTED = {
    "GET_TIME": {"city": "I can only tell you the time here. Want me to look up the time in {city} on the web?"},
    "GET_DATE": {"city": "I can only tell you the date here. Want me to look up the date in {city} on the web?"},
}


# ---- safety: values that must never be taken at face value ----------------------------------------------------
QUANTIFIERS = {"all", "every", "everything", "each", "entire", "whole", "any", "anything"}
DESTRUCTIVE_INTENTS = {"DELETE_ITEM", "KILL_PROCESS", "EMPTY_RECYCLE_BIN"}
PROTECTED_PROCESSES = {"explorer", "csrss", "winlogon", "lsass", "system", "svchost", "services", "smss", "wininit",
                       "dwm", "registry", "memory compression", "idle", "system idle process"}
PROTECTED_PATH_PARTS = {"windows", "system32", "syswow64", "program files", "program files (x86)", "programdata",
                        "boot", "$recycle.bin", "system volume information"}
RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
SHELL_HOSTS = {"cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "regsvr32", "rundll32", "bash", "sh", "wsl",
               "msiexec", "bitsadmin", "certutil"}
INVALID_NAME_CHARS = set('<>"|?*;&`$\x00') | {chr(i) for i in range(32)}

# Discourse evidence: after a browser was opened, a bare "search X" is a web search, not a file search.
BROWSER_APPS = {"chrome", "firefox", "edge", "brave", "opera", "safari", "browser", "vivaldi", "chromium", "msedge"}
