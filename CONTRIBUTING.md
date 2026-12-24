# Reporting a problem

First try to reproduce it with `python3 desk.py --demo` and synthetic clips only. If the app never opens, report the last step that worked (extract, Python, dependency check, sample creation or local page). You do not need to get past that step.

In a repository issue, include only:

- macOS, Python, FFmpeg and browser versions if available;
- the failing step, what you expected, and what happened;
- the name of any missing dependency reported by `python3 desk.py --check`;
- for render issues, the selected resolution, approximate duration, range count and whether retrying worked.

Do **not** attach media, screenshots, logs, terminal output, local addresses, workspaces, file paths, filenames, plans, credentials or personal information. Paraphrase the error without identifying details. If you cannot reproduce it with the demo, say so without sharing the original project.
