"""The entry point of the Windows build (PyInstaller), for both programs:

- ``koz-agent.exe``, a console program: with no arguments it sets up what is missing and starts
  the box in the background (koz_agent.firstrun); with a command it is ``koz-agent <command>``.
- ``koz-box.exe``, the same without a window: ``koz-box.exe run`` is the box in the background
  (docs/KOZ.md §14.1), as the Task Scheduler and the setup start it. It has no console, so its
  output goes nowhere (the log is ``logs\\koz.log`` in the data folder).
"""

import os
import sys

if sys.stdout is None:  # a program without a console: print into nothing, never fail on it
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

from koz_agent.cli import main

if __name__ == "__main__":
    sys.exit(main())
