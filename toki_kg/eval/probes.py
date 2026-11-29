"""probes.py -- hand-written probe sentences that exercise every marker cue, every required slot, and every checklist
failure from the original graph. Shared by the mutation tester (so surviving mutants show what is STILL untested)."""
PROBES = (
    [f"move notes.txt {m} documents" for m in ("to", "into", "onto", "inside", "under", "within", "over to")]
    + [f"move report.pdf {m} downloads to documents" for m in ("from", "out of")]
    + [f"make a folder {m} taxes" for m in ("called", "named", "titled")]
    + [f"rename a.txt {m} b.txt" for m in ("to", "as", "into")]
    + ["rename a.txt to ideas", "copy a.txt to b.txt", "to documents move a.txt", "move music to videos", "move videos to music",
       "move notes.txt", "copy notes.txt", "rename notes.txt", "delete the file", "make a folder", "convert this file",
       "download the video from this link", "kill the process", "google", "resize this image", "make a qr code",
       "find the file called budget in documents", "find budget in documents", "list files in documents", "count files in downloads",
       "search my documents for the word invoice", "find files containing hello in downloads",
       "put the pdf and json files in a new folder named rezero", "weather in new york", "forecast for paris for the next 5 days",
       "7 day forecast for karachi", "top 5 processes by cpu", "resize this image to 800x600", "shrink this image to 50%",
       "convert this to png", "download https://youtu.be/abc as audio", "type hello into the search box", "click the save button",
       "double click the recycle bin icon", "copy hello to my clipboard", "set my clipboard to hello world", "save my clipboard as markdown",
       "kill spotify", "is chrome running", "wait for notepad to close", "open notepad", "launch chrome", "fire up spotify",
       "what time is it in dallas", "whats the exact time", "what day are we in", "tomorrows date", "tell me the date 5 days from now",
       "the time is what", "today is what day of the week", "let me know the date tomorrow",
       "remove all items from my to do list", "convert 20 yen to dollars", "your new name is joe", "are you a person thats real",
       "what do you do on off days", "Exits from process with exit code 255", "prints full path", "deletes the file", "repeat that",
       "play ludacris hits", "whats the expiration date", "whats the preparation time", "tell me how to get rid of a spirit",
       "kill all processes", "delete all files in documents", "kill explorer.exe", "kill csrss", "open cmd /c del C:\\*",
       "create a file called test|calc.exe", "make a file called con", "delete C:\\Windows\\notes.txt", "move notes.txt to my desktop",
       "lock kro mera pc", "notepad kholo", "screenshot lo", "whats the wether in paris", "what is my ip adress", "delte notes.txt",
       "hey toki, what time is it", "double um click this icon", "uh open notepad", "should i delete song.mp3", "can i move a.txt to documents",
       "do not delete a.txt", "i deleted a.txt yesterday", "where is notes.txt", "what is in my downloads", "check if this exists",
       "completely close this app", "export this folder listing to csv", "put the pdfs in a folder named papers", "find disk usage of all files",
       "make a copy of resume.docx in downloads", "relocate report.pdf to documents", "get rid of old.txt", "terminate chrome",
       "how many files are in here", "show me the top 5 processes", "make this image 800x600", "where am i", "where am i in the file system",
       "i need an empty file named todo.txt", "is there a new folder", "what is a hostname", "write me a story", "write a python script"]
)
PLANS = ["make a folder called taxes in documents, then move receipt.pdf into it and open it", "copy a.txt to backup, then delete the original",
         "move todo.md to documents then rename it to plan", "open notepad then close it", "open chrome and search cats",
         "delete notes.txt and report.docx", "create a folder called stuff then make a file called notes.txt in it"]
