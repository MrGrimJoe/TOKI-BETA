"""
lang_ur.py -- a STARTER pack of Roman-Urdu and Urdu-script vocabulary (data only, merged by ontology_extension).

Scope, honestly: this maps the most common spoken command words onto concepts the graph already has, plus the
light grammar words ("kro", "mera", "hai") that must not count as unexplained content. It is NOT a translation
layer and will miss most real Urdu; it exists so that "lock kro mera pc" and "notepad kholo" work, and so there is
a place (and a test) to grow from. Extend by adding lines; every entry is reviewable.   Author: MrMIB
"""
# concept -> aliases (Roman Urdu first, then Urdu script)
ALIASES = {
    "ACTION_OPEN": ["kholo", "kholain", "kholein", "khol do", "khol", "\u06a9\u06be\u0648\u0644\u0648", "\u06a9\u06be\u0648\u0644\u06cc\u06ba", "\u06a9\u06be\u0648\u0644"],
    "ACTION_START_PROGRAM": ["chalao", "chalain", "chala do", "shuru karo", "\u0686\u0644\u0627\u0624", "\u0686\u0644\u0627\u0626\u06cc\u06ba"],
    "ACTION_CLOSE": ["band karo", "band kro", "band kar do", "band", "\u0628\u0646\u062f \u06a9\u0631\u0648", "\u0628\u0646\u062f"],
    "ACTION_LOCK": ["\u0644\u0627\u06a9"],
    "ACTION_SCREENSHOT": ["screenshot lo", "\u0627\u0633\u06a9\u0631\u06cc\u0646 \u0634\u0627\u0679"],
    "ACTION_QUERY_GENERIC": ["dikhao", "dikha do", "batao", "bata do", "\u062f\u06a9\u06be\u0627\u0624", "\u0628\u062a\u0627\u0624"],
    "ACTION_DELETE": ["mita do", "mitao", "hata do", "hatao", "\u0645\u0679\u0627\u0624", "\u06c1\u0679\u0627\u0624"],
    "ACTION_VOLUME_UP": ["awaaz barhao", "awaz barhao", "volume barhao", "\u0622\u0648\u0627\u0632 \u0628\u0691\u06be\u0627\u0624"],
    "ACTION_VOLUME_DOWN": ["awaaz kam karo", "awaz kam karo", "volume kam karo", "\u0622\u0648\u0627\u0632 \u06a9\u0645 \u06a9\u0631\u0648"],
    "ACTION_MUTE": ["khamosh", "\u062e\u0627\u0645\u0648\u0634"],
    "OBJECT_BATTERY": ["\u0628\u06cc\u0679\u0631\u06cc"],
    "OBJECT_TIME": ["waqt", "\u0648\u0642\u062a"],
    "OBJECT_DATE": ["tareekh", "taarikh", "\u062a\u0627\u0631\u06cc\u062e"],
    "OBJECT_WEATHER": ["mausam", "\u0645\u0648\u0633\u0645"],
    "OBJECT_VOLUME": ["awaaz", "awaz", "\u0622\u0648\u0627\u0632"],
    "OBJECT_SCREEN": ["\u0627\u0633\u06a9\u0631\u06cc\u0646"],
    "OBJECT_FILE": ["\u0641\u0627\u0626\u0644"],
    "OBJECT_FOLDER": ["\u0641\u0648\u0644\u0688\u0631"],
    "CONTEXT_HARDWARE": ["\u06a9\u0645\u067e\u06cc\u0648\u0679\u0631", "\u0644\u06cc\u067e \u0679\u0627\u067e"],
    "CONTEXT_WH_QUESTION": ["kitna", "kitni", "kitne", "kya", "\u06a9\u062a\u0646\u0627", "\u06a9\u06cc\u0627"],
}
# grammar words: possessives, light verbs, copulas, politeness. They explain nothing and must not count against a command.
GRAMMAR = {"kro", "karo", "karein", "karen", "kar", "do", "dein", "den", "mera", "meri", "mere", "meray", "hamara", "hamari",
           "apna", "apni", "mujhe", "mujhay", "hai", "hain", "hay", "ho", "he", "ka", "ki", "ke", "ko", "se", "mein", "men", "par",
           "zara", "yaar", "bhai", "plz", "pls", "jaldi", "abhi", "ab", "lo", "lein", "ji", "toh", "to", "kia", "bhi", "wala", "wali",
           "\u06a9\u0631\u0648", "\u06a9\u0631\u06cc\u06ba", "\u0645\u06cc\u0631\u0627", "\u0645\u06cc\u0631\u06cc", "\u0645\u06cc\u0631\u06d2",
           "\u06c1\u06d2", "\u06c1\u06cc\u06ba", "\u06a9\u0627", "\u06a9\u06cc", "\u06a9\u06d2", "\u06a9\u0648", "\u0633\u06d2",
           "\u0645\u06cc\u06ba", "\u0630\u0631\u0627", "\u0627\u0628\u06be\u06cc"}
