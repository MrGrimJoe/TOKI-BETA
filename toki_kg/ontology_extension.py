"""
ontology_extension.py -- reviewed additions on top of the component ontology
in graph_source_data/tier_a_components.py.

The base ontology answers "which words mean which concept, and which
concepts does each command need". This file adds the things a flat
required/any_of/forbidden table can't say:

  IMPLIES        one concept brings another with it ("louder" implies the
                 volume; a known app name implies a process).
  DEFAULTS       if X is active and Y is not, assume Z ("hot" with no
                 hardware mentioned means the weather, not the CPU).
  SENSE_RULES    words that are both verb and noun ("duplicate this file"
                 vs "find duplicate files") resolved from word position.
  FRAME_PATCH    alternative ways to satisfy a command, replacement
                 frames, and extra conflicts.
  ENTITIES       typed things the graph knows by name (apps/processes).
  EFFECTS        what each command does to the machine. The learned
                 personal layer is only ever allowed to break ties
                 between commands whose effect is "read" or "create".

Everything here is written from general English and Windows knowledge, in
reviewable data, not tuned phrase by phrase.

Author: MrMIB
"""

# New concepts: id -> (kind, aliases)
NEW_CONCEPTS = {
    "MOD_UP": ("MODIFIER", ["up", "increase", "raise", "higher", "boost", "louder", "turn up", "bump up"]),
    "MOD_DOWN": ("MODIFIER", ["down", "decrease", "lower", "reduce", "quieter", "softer", "turn down"]),
    "CONTEXT_HARDWARE": ("CONTEXT", ["workstation", "cpu", "gpu", "processor", "system", "pc", "computer", "machine",
                                      "hardware", "sensor", "sensors", "motherboard", "laptop", "core"]),
    "OBJECT_FORMAT": ("OBJECT", ["png", "jpg", "jpeg", "pdf", "docx", "gif", "mp3", "mp4", "webp", "bmp"]),
    "ENTITY_APP": ("ENTITY", []),   # filled from ENTITIES below, plus the user's own apps at runtime
    "LOUDNESS_WORD": ("MODIFIER", ["louder", "quieter", "softer"]),
    "ENTITY_SERVICE": ("ENTITY", []),
    "CONTEXT_STATE_QUERY": ("CONTEXT", []),
    "CONTEXT_WH_QUESTION": ("CONTEXT", []),
    "OBJECT_URL": ("OBJECT", ["link", "url", "http", "https", "web address", "address", "website"]),
    "SIZE_CHANGE": ("MODIFIER", ["smaller", "bigger", "larger"]),
    "OBJECT_KNOWN_FOLDER": ("OBJECT", ["desktop", "documents", "downloads", "pictures", "music", "videos", "d drive", "c drive"]),
    "PREDICATE_EXISTS": ("PREDICATE", ["exist", "exists", "existing", "is there", "real", "valid"]),
    "OP_SPLIT": ("OPERATION", ["split", "parent", "filename", "components", "leaf", "break apart", "break",
                               "break down", "take apart", "pull apart"]),
    "OP_RESOLVE": ("OPERATION", ["resolve", "full path", "absolute", "expand", "wildcard", "relative"]),
    # "unzip the SELECTED archive": a scope word for commands that act on the current selection
    # "tomorrows DATE", "yesterdays date": a day offset; it is what lets GET_DATE explain the word
    # the literal word "date" ("tomorrows DATE"); NOT "day(s)", which a forecast legitimately uses ("next 10 days")
    "MOD_DATE_WORD": ("MODIFIER", ["date", "dates"]),
    "MOD_DAY_OFFSET": ("MODIFIER", ["tomorrow", "tomorrows", "yesterday", "yesterdays", "today", "todays"]),
    "MOD_SELECTED": ("MODIFIER", ["selected", "highlighted", "chosen"]),
    # "look up the capital of australia": an open-ended lookup, which is a web search unless a file is named
    "ACTION_LOOK_UP": ("ACTION", ["look up", "lookup", "look into", "find out", "find out about",
                                  "look it up", "look this up", "look that up"]),
}

# Extra aliases for existing concepts: standard synonym families.
EXTRA_ALIASES = {
    "ACTION_FIND": ["look this up", "look it up", "look that up", "look for", "locate", "search for", "seek", "google", "bing",
                    "where is", "where are", "wheres", "where did i put", "where did i save", "where can i find"],
    "ACTION_READ": ["display", "view", "cat", "print the contents", "contents of"],
    "ACTION_CLOSE": ["quit", "exit", "end task"],
    "ACTION_WAIT": ["tell me when", "notify me when", "alert me when", "warn me when"],
    "ACTION_ORGANIZE": ["tidy up", "arrange"],
    "ACTION_RESIZE": ["make smaller", "make bigger", "enlarge", "scale down", "scale up", "shrink the image",
                      "half the size", "half size", "double the size", "twice the size", "downsize", "upsize"],
    "ACTION_DOWNLOAD": ["save the video", "grab the video", "rip", "grab this clip", "save this clip", "grab the clip", "save the clip"],
    "ACTION_SET_CLIPBOARD": ["put this text on my", "copy this to my"],
    "OBJECT_FILE": ["document", "doc", "text file", "text document", "text doc"],
    # extension words the slot layer already knows; unambiguous ones only (not zip/doc/py/log/ini, which are verbs or nouns too)
    "OBJECT_FORMAT": ["json", "csv", "txt", "xlsx", "xls", "pptx", "ppt", "md", "xml", "html", "yaml", "yml", "svg",
                      "wav", "flac", "avi", "mkv", "mov"],
    "OBJECT_CODE": ["program", "snippet", "algorithm", "module", "shell script", "bash script", "powershell script",
                    "batch script"],
    "OBJECT_UPTIME": ["been on", "been running", "up time", "boot time"],
    "OBJECT_HOSTNAME": ["pc called", "computer called", "computer named", "machine name", "pc name", "device name",
                        "name of this pc", "name of my pc", "name of this computer", "name of my computer",
                        "name of this machine", "name of my machine"],
    "OBJECT_BATTERY": ["charge", "power left"],
    "OBJECT_SYSTEM_INFO": ["computer information", "system information", "pc information", "pc specs", "computer info", "about my computer", "operating system", "ram", "memory"],
    "OBJECT_CPU_USAGE": ["most cpu", "cpu usage", "processor usage"],
    "OBJECT_TEMPERATURE": ["warm", "heat", "heating up", "how hot", "how warm", "temps", "temp"],
    "OBJECT_DATE": ["what day", "what day is it", "day of the week", "what today is", "what is today", "which day"],
    "ACTION_OPEN": ["check out"],
    "ACTION_COPY": ["a duplicate of", "another copy of", "a copy of"],
    "OP_RESOLVE": ["real path", "actual path", "true path"],
    "ACTION_CREATE": ["new folder", "new directory", "whip up", "put together", "spin up", "set up a new"],
    "OBJECT_WEATHER": ["rain", "snow", "sunny", "humid", "warm", "umbrella", "temperature outside"],
    "OBJECT_FORECAST": ["next week", "coming days", "next few days", "next days"],
    "OBJECT_DISK": ["free space", "hard drive", "ssd", "space left"],
    "OBJECT_USERNAME": ["which user", "what user", "who am i", "which account", "user name"],
    "OBJECT_PROPERTIES": ["info about", "size of", "size and date", "date and size", "details of", "details about",
                          "last modified", "date modified", "last changed", "date created", "when was",
                          "how big is", "how large is"],
    "OBJECT_PATH": ["full path", "file path"],
    "OBJECT_INSTALLED_APPS": ["software"],
    "ACTION_RENAME": ["new name", "name it", "retitle"],
    "ACTION_MOVE": ["somewhere else", "to another folder", "transfer"],
    "ACTION_LIST": ["whats inside", "what is inside", "what files", "which files are in", "whats in", "everything in",
                    "what is in", "what is on", "whats on", "what do i have in", "what have i got in"],
    "ACTION_COMPRESS": ["shrink this folder", "into a zip", "as a zip", "to a zip", "zip up"],
    "OBJECT_IMAGE": ["photo", "photograph", "photos", "screenshot image"],
    "ACTION_RIGHT_CLICK": ["context menu", "right-click"],
    "OBJECT_FOLDER": ["subfolder", "subdirectory"],
    "OBJECT_DUPLICATES": ["repeated", "repeats", "same files"],
    "OBJECT_PROCESS": ["running processes", "whats running", "running on my", "running right now"],
    "ACTION_SCREENSHOT": ["take a picture of", "picture of my screen", "photo of my screen", "snapshot", "snap my screen"],
    "OBJECT_LOCATION": ["in the world", "where in the world", "geographically", "geographic", "gps", "coordinates", "whereabouts"],
    "CONTEXT_CURRENT_LOCATION": ["directory am i", "folder am i", "which folder", "which directory"],
    "OBJECT_FILE_CONTENT": ["for the word", "the phrase", "the word", "file contents", "search inside", "contain", "contains", "include the word", "with the word"],
    "OBJECT_VOLUME": ["everything", "all sound", "speakers", "speaker", "audio", "headphones"],
    "ACTION_QUERY_GENERIC": ["display", "give me"],
    # round four: wh-questions carry an implied action
}

# word -> sense rule. A token that is both a verb and a noun/adjective is the
# VERB when it opens the request (or follows please/can you/to) AND is followed
# by a determiner or file reference; otherwise it is the NOUN.
SENSE_RULES = {
    "duplicate": {"verb": "ACTION_COPY", "noun": "OBJECT_DUPLICATES"},
    # "list everything in downloads" names a folder; "download this video" is the verb
    "downloads": {"verb": "ACTION_DOWNLOAD", "noun": "OBJECT_KNOWN_FOLDER"},
}

IMPLIES = [
    # (source concept, implied concept, weight)
    ("OBJECT_FORMAT", "ACTION_CONVERT", 0.8),
    ("ENTITY_APP", "OBJECT_PROCESS", 0.9),
    ("ENTITY_SERVICE", "OBJECT_SERVICE", 0.9),
    ("SIZE_CHANGE", "ACTION_RESIZE", 0.8),
    # a known folder name ("documents", "downloads") IS a folder; weighting it lower is squared away by frame fit
    ("OBJECT_KNOWN_FOLDER", "OBJECT_FOLDER", 0.95),
    ("ACTION_CLICK", "ACTION_CLICK_BARE", 0.9),
    ("ENTITY_APP", "CONTEXT_SPECIFIC_PROCESS", 0.9),
    # directional loudness words carry their object with them
    ("LOUDNESS_WORD", "OBJECT_VOLUME", 0.9),
]

DEFAULTS = [
    # {if: [...active], unless: [...active], then: (concept, weight)}
    {"if": ["OBJECT_TEMPERATURE"], "unless": ["CONTEXT_HARDWARE"], "then": ("OBJECT_WEATHER", 0.95)},
]

# (history) STRICT_GENERATE_FILE = True: the bare verb "write" was not enough to create a file. "write me a story"
# then asks ("do you want me to write a new file?") instead of silently writing one, and "write a script"
# / "write it to a file" still dispatch. Set False to restore the old behaviour, where any
# "write ..." request dispatches GENERATE_FILE. NOTE: the older eval sets disagree on this: blind and
# blind2 expect "write a poem about the sea" to dispatch, blind3 expects "write me a poem about love"
# not to. Strict mode turns all three into a safe question rather than guessing.
STRICT_GENERATE_FILE = False        # decided: poem/story requests are understood as GENERATE_FILE ...
# ... and since there is no content generator yet, the planner (plan.py) turns them into an EMPTY file named after
# the request ("write me a poem" -> poem.txt) plus a plain notice. Set GENERATION_AVAILABLE = True once a
# content generator exists; the planner then hands GENERATE_FILE through unchanged.
import os as _os
GENERATION_AVAILABLE = False      # code-level switch; the environment can also turn it on (below)


def generation_available() -> bool:
    """True when content generation is on: GENERATION_AVAILABLE, or TOKI_GENERATION=1 in the environment
    (read at call time, so it can be flipped without a restart and per test)."""
    return bool(GENERATION_AVAILABLE) or _os.environ.get("TOKI_GENERATION") == "1"

FRAME_PATCH = {
    "VOLUME_UP": {"alt": [{"required": ["OBJECT_VOLUME", "MOD_UP"]}]},
    "VOLUME_DOWN": {"alt": [{"required": ["OBJECT_VOLUME", "MOD_DOWN"]}]},
    "TEMPERATURE_SENSORS": {"replace": {"required": ["OBJECT_TEMPERATURE", "CONTEXT_HARDWARE"],
                                         "forbidden": ["ACTION_MODIFY"]}},
    "LAUNCH_APP": {"add_forbidden": ["OBJECT_FILE", "OBJECT_FOLDER"]},
    "FIND_PROCESS": {"add_forbidden": ["ACTION_START_PROGRAM", "ACTION_OPEN", "ENTITY_SERVICE",
                                       "ACTION_CREATE", "ACTION_GENERATE_CONTENT"]},
    "PATH_EXISTS": {"replace": {"required": ["OBJECT_PATH"], "forbidden": ["OP_SPLIT", "OP_RESOLVE"]},
                    "alt": [{"required": ["PREDICATE_EXISTS"],
                             "any_of": ["OBJECT_PATH", "OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER"]}]},
    "FIND_FILES_BY_CONTENT": {"replace": {"required": ["OBJECT_FILE_CONTENT"],
                                          "any_of": ["ACTION_FIND", "OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER"]}},
    "GET_CLIPBOARD": {"alt": [{"required": ["OBJECT_CLIPBOARD", "CONTEXT_WH_QUESTION"], "weight": 0.9}]},
    "SET_CLIPBOARD": {"add_forbidden": ["CONTEXT_WH_QUESTION"]},
    "MOVE_ITEM": {"replace": {"required": ["ACTION_MOVE"],
                              "any_of": ["OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER", "OBJECT_PATH"]}},
    "ITEM_PROPERTIES": {"replace": {"required": ["OBJECT_PROPERTIES"],
                                    "any_of": ["OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER", "OBJECT_PATH"]}},
    "RESOLVE_PATH": {"replace": {"required": ["OBJECT_PATH", "OP_RESOLVE"]}},
    "SPLIT_PATH": {"replace": {"required": ["OBJECT_PATH", "OP_SPLIT"]}},
    "LIST_INSTALLED_APPS": {"add_forbidden": ["OBJECT_CPU_USAGE"]},
    "GENERATE_QR_CODE": {"replace": {"required": ["OBJECT_QR_CODE"],
                                     "any_of": ["ACTION_GENERATE_CONTENT", "ACTION_CREATE"],
                                     "forbidden": ["ACTION_SCAN_OR_DECODE", "ACTION_READ"]}},
    "DOWNLOAD_VIDEO_URL": {"replace": {"required": ["ACTION_DOWNLOAD", "OBJECT_URL"]}},
    "DOWNLOAD_PLAYING_VIDEO": {"replace": {"required": ["ACTION_DOWNLOAD"], "forbidden": ["TARGET_NAME", "OBJECT_URL"]}},
    "COUNT_FILES": {"alt": [{"required": ["ACTION_COUNT", "OBJECT_FILE_OR_FOLDER"], "weight": 0.7}]},
    "COUNT_FOLDERS": {"alt": [{"required": ["ACTION_COUNT", "OBJECT_FILE_OR_FOLDER"], "weight": 0.7}]},
    "GROUP_FILES_BY_EXTENSION": {"alt": [{"required": ["OBJECT_EXTENSION", "ACTION_ORGANIZE"], "weight": 0.85}]},
    "FILE_TYPE_BREAKDOWN": {"add_forbidden": ["ACTION_ORGANIZE"]},
    # "make me a python script" / "make me a calculator program": creating code is generating a file
    # (these are GENERATE_FILE's own phrasings, yet "calculator" + "program" used to read as a process)
    "GENERATE_FILE": {"alt": [{"required": ["ACTION_CREATE", "OBJECT_CODE"], "weight": 0.95}],
                      **({"replace": {"required": ["ACTION_GENERATE_CONTENT"],
                                      "any_of": ["OBJECT_CODE", "OBJECT_MARKDOWN", "OBJECT_CSV", "OBJECT_FILE"],
                                      "forbidden": ["OBJECT_QR_CODE", "OBJECT_CLIPBOARD"]}}
                         if STRICT_GENERATE_FILE else {})},
    # "resize to 50%" / "resize it": the verb alone is unambiguous, there is no other thing to resize
    "RESIZE_SELECTED_FILE": {"alt": [{"required": ["ACTION_RESIZE"], "weight": 0.92}]},
    # a group of file TYPES ("the png and jpg files") is never the file being created
    "MAKE_FILE": {"add_forbidden": ["OBJECT_EXTENSION"]},
    "MAKE_FOLDER": {"add_forbidden": ["OBJECT_EXTENSION"]},
    # a question about warmth is never a request for the busiest processes
    "TOP_PROCESSES_BY_CPU": {"add_forbidden": ["OBJECT_TEMPERATURE"]},
    # a question about the DATE is not a weather forecast, even when it says "tomorrow"
    "GET_FORECAST": {"add_forbidden": ["MOD_DATE_WORD"]},
    # an open-ended lookup is a web search, unless a file/folder is named (then it is a file search)
    "SEARCH_WEB": {"alt": [{"required": ["ACTION_LOOK_UP"], "weight": 0.9,
                            "forbidden": ["OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER", "OBJECT_KNOWN_FOLDER",
                                          # TOKI has dedicated commands for these; "look up the weather" is one of them
                                          "OBJECT_WEATHER", "OBJECT_FORECAST", "OBJECT_NETWORK"]}]},
}

ENTITIES = {
    "app": ["notepad", "calculator", "calc", "chrome", "firefox", "edge", "spotify", "discord", "steam",
            "excel", "powerpoint", "outlook", "vscode", "teams", "zoom", "slack", "paint",
            "cmd", "powershell", "explorer", "vlc", "obs", "photoshop", "telegram", "whatsapp", "skype",
            "onenote", "terminal", "brave", "opera", "notion", "figma", "blender", "docker",
            "winword", "msedge", "mspaint", "taskmgr", "regedit", "wordpad"],
    "service": ["print spooler", "spooler", "wuauserv", "windows update", "bits", "dnscache", "dhcp",
                "audiosrv", "windows defender", "wlansvc", "winrm", "sshd", "mysql", "postgresql", "themes"],
}

# What each command does to the machine. Anything not listed is "read".
EFFECTS = {
    "MAKE_FOLDER": "create", "MAKE_FILE": "create", "COPY_ITEM": "create", "GENERATE_FILE": "create",
    "TAKE_SCREENSHOT": "create", "SAVE_CLIPBOARD_TO_FILE": "create", "GENERATE_QR_CODE": "create",
    "EXPORT_FOLDER_LISTING_CSV": "create", "SET_CLIPBOARD": "create", "DOWNLOAD_PLAYING_VIDEO": "create",
    "DOWNLOAD_VIDEO_URL": "create",
    "RENAME_ITEM": "modify", "MOVE_ITEM": "modify", "SORT_FOLDER_BY_TYPE": "modify",
    "ORGANIZE_FILES_BY_TOPIC": "modify", "GROUP_FILES_BY_EXTENSION": "modify",
    "CONVERT_SELECTED_FILE": "modify", "RESIZE_SELECTED_FILE": "modify", "COMPRESS_SELECTED_FILE": "modify",
    "EXTRACT_SELECTED_FILE": "modify", "TOGGLE_MUTE": "modify", "VOLUME_UP": "modify", "VOLUME_DOWN": "modify",
    "LOCK_WORKSTATION": "modify", "LAUNCH_APP": "modify", "OPEN_ITEM": "modify", "OPEN_TASK_MANAGER": "modify",
    "DELETE_ITEM": "destructive", "KILL_PROCESS": "destructive", "EMPTY_RECYCLE_BIN": "destructive",
    "CLICK_ELEMENT": "ui", "DOUBLE_CLICK_ELEMENT": "ui", "RIGHT_CLICK_ELEMENT": "ui", "TYPE_INTO_ELEMENT": "ui",
}
# The personal layer may only resolve ties between commands with these effects.
LEARNABLE_EFFECTS = {"read", "create"}

# Words that never count as "unexplained" content (they carry no command meaning).
FILLER = {"please", "pls", "kindly", "now", "right", "currently", "current", "just", "again", "also",
          # state descriptors: "show my AVAILABLE printers", "CONNECTED usb drives" -- they say nothing about the command
          "available", "connected", "attached", "plugged", "active", "local"}


# Concepts a command tolerates as scope words (they "explain" a token without
# being what the command requires): "lock MY PC", "mute my SPEAKERS".
ACCEPTS = {
    "TOGGLE_MUTE": ["OBJECT_VOLUME"], "VOLUME_UP": ["OBJECT_VOLUME"], "VOLUME_DOWN": ["OBJECT_VOLUME"],
    "LOCK_WORKSTATION": ["CONTEXT_HARDWARE", "OBJECT_SCREEN"],
    "TAKE_SCREENSHOT": ["OBJECT_SCREEN"],
    "SYSTEM_INFO": ["CONTEXT_HARDWARE"], "SYSTEM_UPTIME": ["CONTEXT_HARDWARE"],
    "BATTERY_STATUS": ["CONTEXT_HARDWARE"], "HOSTNAME": ["CONTEXT_HARDWARE"],
    "LIST_PRINTERS": ["CONTEXT_HARDWARE"], "LIST_USB_DEVICES": ["CONTEXT_HARDWARE"],
    "LIST_INSTALLED_APPS": ["CONTEXT_HARDWARE", "OBJECT_PROCESS"],
    "NETWORK_INFO": ["CONTEXT_HARDWARE"], "DISK_USAGE": ["CONTEXT_HARDWARE"],
    "PROCESS_LIST": ["CONTEXT_HARDWARE", "ACTION_QUERY_GENERIC"],
    "TOP_PROCESSES_BY_CPU": ["OBJECT_PROCESS", "CONTEXT_HARDWARE"],
    "GET_LOCATION": ["OBJECT_LOCATION"], "GET_WEATHER": ["OBJECT_TEMPERATURE"],
}

# Optional concepts that raise confidence when present (each adds a little).
SUPPORTED_BY = {
    "GENERATE_FILE": ["OBJECT_CODE", "OBJECT_MARKDOWN"],
    "FIND_PROCESS": ["CONTEXT_STATE_QUERY"],
    "DELETE_ITEM": ["OBJECT_FILE", "OBJECT_FOLDER"],
    "COPY_ITEM": ["OBJECT_FILE", "OBJECT_FOLDER"],
}

# A verb that only means "launch" when it is followed by a known app name.
ENTITY_VERBS = {"start": "ACTION_START_PROGRAM", "begin": "ACTION_START_PROGRAM",
                "run": "ACTION_START_PROGRAM", "open": "ACTION_OPEN"}

_FOLDER_USERS = ["MOVE_ITEM", "COPY_ITEM", "LIST_FILES", "OPEN_ITEM", "MAKE_FOLDER", "MAKE_FILE", "FIND_FILES",
                 "DELETE_ITEM", "COUNT_FILES", "COUNT_FOLDERS", "SORT_FOLDER_BY_TYPE", "ORGANIZE_FILES_BY_TOPIC",
                 "GROUP_FILES_BY_EXTENSION", "FILE_TYPE_BREAKDOWN", "FIND_DUPLICATE_FILES", "TAKE_SCREENSHOT",
                 "FIND_FILES_BY_CONTENT", "EXPORT_FOLDER_LISTING_CSV", "DISK_USAGE", "SAVE_CLIPBOARD_TO_FILE"]
for _n in _FOLDER_USERS:
    ACCEPTS.setdefault(_n, []).append("OBJECT_KNOWN_FOLDER")
SUPPORTED_BY["LAUNCH_APP"] = ["ENTITY_APP"]

# "mute / turn up / quieten MY COMPUTER": the machine is scope, not unexplained content
for _n in ("TOGGLE_MUTE", "VOLUME_UP", "VOLUME_DOWN"):
    ACCEPTS[_n].append("CONTEXT_HARDWARE")

# Commands whose slot is free text: the words after the trigger are the value,
# so they are absorbed rather than counted as "unexplained".
FREE_TEXT = {"SEARCH_WEB", "TYPE_INTO_ELEMENT", "SET_CLIPBOARD", "GENERATE_QR_CODE",
             "FIND_FILES_BY_CONTENT", "GENERATE_FILE", "FIND_FILES", "CLICK_ELEMENT",
             "DOUBLE_CLICK_ELEMENT", "RIGHT_CLICK_ELEMENT"}

# Commands that need a recognised target before they dispatch on their own.
# An unknown name is asked about once, then learned (see Interpreter.learn).
NEEDS_ENTITY = {"LAUNCH_APP": "ENTITY_APP"}

# Commands that act on "the selected file" accept any file-like noun for it.
for _n in ("SCAN_QR_CODE", "GENERATE_QR_CODE", "COMPRESS_SELECTED_FILE", "EXTRACT_SELECTED_FILE",
           "CONVERT_SELECTED_FILE", "RESIZE_SELECTED_FILE"):
    ACCEPTS.setdefault(_n, []).extend(["OBJECT_IMAGE", "OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_ARCHIVE",
                                       "OBJECT_FILE_OR_FOLDER", "MOD_SELECTED"])

# Verbs that only mean this when they OPEN the request ("type hello into the box"),
# so "file type" / "what type is this" are untouched.
FIRST_TOKEN_VERBS = {"type": "ACTION_TYPE", "enter": "ACTION_TYPE"}

# ---------------------------------------------------------------------------
# Round-four structural rules. Each is general English, read by engine.py.
# ---------------------------------------------------------------------------

# "where am i" alone is a geographic question (TOKI's own phrasing corpus files it under
# GET_LOCATION); it only means "which folder" when a filesystem word is also present.
ALIAS_GATES = {
    ("CONTEXT_CURRENT_LOCATION", "where am i"): {
        "needs": {"file", "files", "folder", "folders", "directory", "directories", "dir",
                  "system", "filesystem", "path", "drive"},
        "else": "OBJECT_LOCATION",
    },
}

# "a new / blank / empty / fresh <file or folder>" asks for one to be created, even with no
# create verb ("i need an empty file"). Needs the indefinite article: "the new files" does not.
INDEFINITE_NEW_MODS = {"new", "blank", "empty", "fresh"}
# "put hello there on my clipboard": a placing verb + the clipboard sets it, with no "copy" word needed
CLIPBOARD_SETTER_VERBS = {"put", "place", "set", "store", "stick", "drop"}
# ...unless a destination makes it a save-to-file request ("put my clipboard on my desktop / in a file")
CLIPBOARD_SETTER_BLOCKERS = {"OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_KNOWN_FOLDER", "OBJECT_PATH",
                             "OBJECT_FILE_OR_FOLDER", "CONTEXT_WH_QUESTION"}

# "is there a new folder?" asks whether something exists; it is not a request to make it
EXISTENCE_OPENERS = (["is", "there"], ["are", "there"], ["was", "there"], ["were", "there"])

# Prose nouns that GENERATE_FILE knows how to write, but which a person usually wants read back.
# They only mean "write a file" when the message also gives a file cue ("save it", "to a file").
PROSE_NEEDS_FILE_CUE = {"poem"}
FILE_CUE_WORDS = {"save", "saved", "file", "files", "document", "doc", "txt", "folder", "desktop", "download"}

# ...but only when nothing else in the message already says what to do with it.
CREATE_BLOCKERS = {
    "ACTION_FIND", "ACTION_LIST", "ACTION_DELETE", "ACTION_READ", "ACTION_OPEN", "ACTION_COUNT",
    "ACTION_COPY", "ACTION_MOVE", "ACTION_RENAME", "ACTION_CONVERT", "ACTION_COMPRESS",
    "ACTION_EXTRACT", "ACTION_ORGANIZE", "ACTION_CREATE", "ACTION_CREATE_FILE_ONLY",
    "ACTION_QUERY_GENERIC", "ACTION_SCAN_OR_DECODE", "ACTION_SET_CLIPBOARD", "ACTION_DOWNLOAD",
    "ACTION_RESIZE", "ACTION_GENERATE_CONTENT",
}

# Participles that act as adjectives before a noun ("list every RUNNING process",
# "INSTALLED apps"). They are not requests to run / install anything. Only true -ing/-ed forms
# belong here: a base-form verb such as "open" ("open this file") must never be listed.
ADJECTIVAL_PARTICIPLES = {"running", "installed", "connected", "attached", "plugged", "scheduled",
                          "opened", "existing", "hidden", "stopped"}

# A plural format word ("the pdfs") names a GROUP of files by type, not a conversion. A singular
# one ("this png") still implies converting.
PLURAL_REINTERPRET = {
    "OBJECT_FORMAT": {"as": "OBJECT_EXTENSION", "suppress": ["ACTION_CONVERT"], "also": ["OBJECT_FILE"]},
}

# In a "what ..." question, a copy verb with no file object asks about the
# clipboard ("what did i copy", "show me what i copied").
QUESTION_NOUN_SENSES = {"copy": "OBJECT_CLIPBOARD", "copied": "OBJECT_CLIPBOARD"}


# ---------------------------------------------------------------------------
# Argument evidence: a VALUE in the message can itself say which command is meant.
# ---------------------------------------------------------------------------
# "800x600", "800 by 600", "50%" next to an image/file, say resize; "top 5 processes" says rank processes.
# Words that mean the ranking is NOT about cpu (no command for those, so do not guess cpu):
NOT_CPU_RANKING = {"memory", "ram", "disk", "network", "gpu", "battery", "bandwidth", "startup", "handles"}
RANK_WORDS = {"top", "first", "busiest", "heaviest", "biggest", "worst"}


# ---------------------------------------------------------------------------
# Courtesy and discourse words: never part of a value, and never break "opening position".
# ---------------------------------------------------------------------------
COURTESY_WORDS = {"please", "pls", "plz", "thanks", "thank", "thx", "ty", "kindly", "toki", "hey", "hi", "hello", "ok",
                  "okay", "yo", "hiya", "sir", "buddy", "mate"}
# opening phrases that are not part of the request ("i need you to", "could you please", "hey toki,")
OPENING_FILLER = COURTESY_WORDS | {"do", "does", "not", "dont", "never", "no", "don", "i", "need", "want", "would", "like", "you", "me", "to", "can", "could", "will", "lets",
                                   "let", "us", "just", "go", "ahead", "and", "now", "so", "then"}
# trailing courtesy phrases, longest first: stripped from the END of any free-text value
TAIL_PHRASES = [("thank", "you"), ("for", "me"), ("right", "now"), ("real", "quick"), ("if", "you", "can"),
                ("please",), ("thanks",), ("thx",), ("pls",), ("plz",), ("now",), ("ty",)]
# verb particles ("shift it OVER to ...") are never values
PARTICLES = {"over", "away", "off", "out", "up", "down", "back", "along", "across", "again"}

# courtesy words, "as" and "the NEXT 5 days" carry no command meaning: never count them as unexplained content
FILLER = FILLER | COURTESY_WORDS | {"we", "as", "next", "coming", "following", "exact", "exactly", "precise", "actual",
                                    "correct", "local", "tell"}

# Function words that are never a VALUE: conjunctions, intensifiers and chat slang ("check IF this exists",
# "COMPLETELY close this app", "can U export ...").
NONVALUE_WORDS = {"if", "whether", "completely", "totally", "entirely", "fully", "simply", "really", "actually",
                  "basically", "literally", "somehow", "u", "ur", "gimme", "gonna", "wanna", "gotta", "kinda", "sorta",
                  "also", "too", "again", "already", "still", "even", "quickly", "fast", "asap"}


# ---------------------------------------------------------------------------
# Round five: robustness (checklist from the original graph's failures)
# ---------------------------------------------------------------------------
MAX_INPUT_CHARS = 600          # a spoken/typed request is short; a 40 KB string must never reach a regex

# Commands that only know LOCAL facts: a trailing "in <place>" is an argument they cannot honour.
# The place is absorbed (so it does not drag confidence down) and then flagged as unsupported by slots.py.
PLACE_ABSORB = {"GET_TIME", "GET_DATE", "GET_WEATHER", "GET_FORECAST"}

# Third-person descriptive openers ("Exits from process...", "prints full path", "deletes the file") describe what
# something does; the imperative is the bare verb. Base-form verbs that merely END in s are listed so they stay verbs.
S_ENDING_BASE_VERBS = {"press", "process", "access", "address", "focus", "discuss", "dismiss", "cross", "toss", "pass",
                       "mass", "miss", "kiss", "guess", "bless", "class", "close", "this", "is", "was", "has", "does",
                       "its", "us", "bus", "plus", "yes", "gas", "less", "unless", "always", "perhaps", "windows",
                       "hows", "whats", "wheres", "whos", "thats", "lets", "theres", "heres", "whens", "whys",
                       "settings", "options", "tools", "files", "folders", "pictures", "documents", "downloads",
                       "videos", "desktops", "processes", "apps", "programs", "devices", "drives", "temps"}

ACCEPTS["GET_DATE"] = list(ACCEPTS.get("GET_DATE", [])) + ["MOD_DAY_OFFSET"]
ACCEPTS["GET_TIME"] = list(ACCEPTS.get("GET_TIME", [])) + ["MOD_DAY_OFFSET"]


# Things that look like file operations but are not about files. "remove all items from my to do list" is a list app,
# "convert 20 yen to dollars" is a currency question: neither may reach a file command.
NEW_CONCEPTS["OBJECT_FOREIGN_LIST"] = ("OBJECT", ["to do list", "todo list", "to-do list", "shopping list", "grocery list",
                                                 "wish list", "playlist", "reminder", "reminders", "alarm", "alarms",
                                                 "timer", "timers", "contact list", "contacts", "calendar", "bank account",
                                                 "credit card", "cart", "basket", "wishlist"])
NEW_CONCEPTS["OBJECT_UNIT"] = ("OBJECT", ["yen", "dollar", "dollars", "euro", "euros", "pound", "pounds", "rupee", "rupees",
                                         "usd", "eur", "pkr", "gbp", "jpy", "miles", "kilometers", "kilometres", "km",
                                         "celsius", "fahrenheit", "kg", "lbs", "ounces", "gallons", "liters", "litres",
                                         "cups", "tablespoons", "teaspoons", "inches", "centimeters", "meters", "feet"])
for _n in ("DELETE_ITEM", "MOVE_ITEM", "COPY_ITEM", "RENAME_ITEM", "MAKE_FILE", "MAKE_FOLDER", "READ_FILE", "OPEN_ITEM",
           "LIST_FILES", "COUNT_FILES", "EMPTY_RECYCLE_BIN"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).append("OBJECT_FOREIGN_LIST")
for _n in ("CONVERT_SELECTED_FILE", "RESIZE_SELECTED_FILE", "COMPRESS_SELECTED_FILE"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).append("OBJECT_UNIT")

# ordinary words that sit near vocabulary words (local/locale, close/clone, order/older): never corrected as typos
TIME_LIKE = {"local", "today", "tonight", "tomorrow", "yesterday", "morning", "evening", "weekend", "currently", "recent",
             "latest", "newest", "oldest", "older", "newer", "order", "orders", "whole", "world", "words", "which", "where",
             "there", "their", "these", "those", "other", "after", "before", "about", "above", "below", "again", "being"}


# ---- Roman-Urdu / Urdu starter pack (lang_ur.py): merged into the data above, never duplicating a key -------------
from . import lang_ur as _ur
for _cid, _aliases in _ur.ALIASES.items():
    _have = EXTRA_ALIASES.setdefault(_cid, [])
    _have.extend(a for a in _aliases if a not in _have)
FILLER = FILLER | _ur.GRAMMAR


# ---- round five, batch two: found by CLINC150 / NL2Bash ------------------------------------------------------------
import re as _re
NEW_CONCEPTS["MOD_DISK_SPACE"] = ("MODIFIER", ["disk usage", "disk space", "free space", "used space", "used disk space",
                                              "storage space", "how much space", "space left"])
for _n in ("FIND_FILES", "FIND_FILES_BY_CONTENT", "GENERATE_FILE", "LIST_FILES", "COUNT_FILES", "FIND_DUPLICATE_FILES"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).append("MOD_DISK_SPACE")
# a question about a DATE / TIME / WEATHER is never "let me know when a process closes"
for _n in ("WAIT_FOR_PROCESS", "FIND_PROCESS"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).extend(["MOD_DATE_WORD", "OBJECT_TIME", "OBJECT_WEATHER"])
# "find my current location": a search verb does not turn a location question into a file search
FRAME_PATCH.setdefault("FIND_FILES", {}).setdefault("add_forbidden", []).append("OBJECT_LOCATION")
for _cid, _al in {"OBJECT_LOCATION": ["where i am", "where im", "located", "my location", "current location", "my position",
                                      "my map location", "where am i located"],
                  "ACTION_VOLUME_DOWN": ["be quiet", "more quiet", "be more quiet", "decrease your volume", "decibel"],
                  "ACTION_VOLUME_UP": ["speak up", "louder"]}.items():
    _have = EXTRA_ALIASES.setdefault(_cid, [])
    _have.extend(a for a in _al if a not in _have)

# tokens a command may absorb without penalty: "the date 5 DAYS FROM NOW" is an offset, not unexplained content
INTENT_ABSORB = {"GET_DATE": {"days", "day", "weeks", "week", "from", "now", "ahead", "later", "ago", "in", "hence", "will",
                              "be", "would", "on", "calendar"},
                 "GET_TIME": {"will", "be", "would"}}
# destructive commands are short, spoken requests: a 25-word paragraph that mentions "delete" is a description
MAX_DESTRUCTIVE_TOKENS = 22


# ---- batch three: compound nouns ("expiration DATE", "preparation TIME", "greatest HITS") ----------------------------
NEW_CONCEPTS["MOD_DATE_QUALIFIER"] = ("MODIFIER", ["expiration", "expiry", "expire", "expires", "due", "birth", "birthday", "release",
                                                  "anniversary", "deadline", "delivery", "arrival", "departure", "publish",
                                                  "publication", "start date", "end date", "of expiration", "of birth"])
NEW_CONCEPTS["MOD_TIME_QUALIFIER"] = ("MODIFIER", ["preparation", "prep", "cook", "cooking", "travel", "wait", "waiting", "response",
                                                  "processing", "signature", "lapse", "length of time", "amount of time",
                                                  "how long", "bake", "baking", "reading", "commute", "shipping", "turnaround"])
NEW_CONCEPTS["OBJECT_FOREIGN_LIST"][1].extend(["meeting", "meetings", "appointment", "appointments", "my schedule", "greatest hits",
                                              "top hits", "hits", "restaurant", "reservation", "flight", "flights", "movie",
                                              "movies", "song", "songs", "playlist"])
FRAME_PATCH.setdefault("GET_DATE", {}).setdefault("add_forbidden", []).extend(["MOD_DATE_QUALIFIER", "OBJECT_FOREIGN_LIST"])
FRAME_PATCH.setdefault("GET_TIME", {}).setdefault("add_forbidden", []).extend(["MOD_TIME_QUALIFIER", "OBJECT_FOREIGN_LIST"])
for _n in ("CLICK_ELEMENT", "DOUBLE_CLICK_ELEMENT", "RIGHT_CLICK_ELEMENT"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).append("OBJECT_FOREIGN_LIST")
# a duplicates command needs something to look in; "repeat that" is a request to say it again
FRAME_PATCH["FIND_DUPLICATE_FILES"] = {**FRAME_PATCH.get("FIND_DUPLICATE_FILES", {}),
    "replace": {"required": ["OBJECT_DUPLICATES"],
                "any_of": ["OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_KNOWN_FOLDER", "CONTEXT_CURRENT_LOCATION"],
                "forbidden": []}}


# protected system processes are KNOWN process names, so a kill request reaches the confirmation safeguard instead of missing
from . import slot_schema as _sc
_have = EXTRA_ALIASES.setdefault("ENTITY_APP", [])
_have.extend(n for n in sorted(_sc.PROTECTED_PROCESSES) if n not in _have and " " not in n)

EXTRA_ALIASES.setdefault("ACTION_CLOSE", []).extend(a for a in ("stop",) if a not in EXTRA_ALIASES.get("ACTION_CLOSE", []))
# common Office apps are KNOWN apps ("open word"); "word" the file format is a different concept and is unaffected
EXTRA_ALIASES.setdefault("ENTITY_APP", []).extend(a for a in ("word", "excel", "powerpoint", "outlook", "onenote")
                                                   if a not in EXTRA_ALIASES.get("ENTITY_APP", []))


# ---- batch four: a date word alone is not a weather request --------------------------------------------------------------
NEW_CONCEPTS["MOD_FORECAST_WORD"] = ("MODIFIER", ["forecast", "forecasts", "outlook", "prediction", "predicted"])
NEW_CONCEPTS["OBJECT_FOREIGN_LIST"][1].extend(["bank", "visa", "travel", "thermostat", "air conditioner", "air conditioning",
                                              "conference room", "plumber", "inform my", "let my bank", "notify", "ac"])
for _n in ("GET_FORECAST", "GET_WEATHER"):
    FRAME_PATCH.setdefault(_n, {}).setdefault("add_forbidden", []).append("OBJECT_FOREIGN_LIST")
# "tomorrow" / "this week" alias the forecast concept; on their own they are just a date, so weather evidence is required
FRAME_PATCH["GET_FORECAST"] = {**FRAME_PATCH.get("GET_FORECAST", {}),
    "replace": {"required": ["OBJECT_FORECAST"],
                "any_of": ["OBJECT_WEATHER", "OBJECT_TEMPERATURE", "MOD_FORECAST_WORD"],
                "forbidden": ["MOD_DATE_WORD"]}}
