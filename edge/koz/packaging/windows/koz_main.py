"""The entry point of the Windows build (PyInstaller): ``koz-agent.exe``. With no arguments it sets
up what is missing and runs (koz_agent.firstrun); with a command it is ``koz-agent <command>``."""

import sys

from koz_agent.cli import main

if __name__ == "__main__":
    sys.exit(main())
