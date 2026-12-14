"""A stand-in for ``koz-agent worker`` in the supervisor's tests (python tests/fake_worker.py).

``KOZ_FAKE`` says what each worker does, comma-separated in the order they are started (the last
one again for any later worker): ``crash`` (tells its error, exits 1), ``die`` (exits 3 without a
word), ``stop`` (beats a little, exits 0), ``restart`` (exits 75), ``hang`` (beats, says its
control loop stopped, then never beats again), ``beat`` (beats until told to stop). Each worker
writes what it was told into ``KOZ_FAKE_LOG``, one JSON line a message.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

from koz_agent.heartbeat import WorkerLink


def main() -> int:
    link = WorkerLink.from_env()
    assert link is not None, "no supervisor"
    modes = os.environ["KOZ_FAKE"].split(",")
    number = int(link.info.get("worker") or 1)
    mode = modes[min(number - 1, len(modes) - 1)]
    out = os.environ["KOZ_FAKE_LOG"]
    lock = threading.Lock()

    def note(**entry) -> None:
        with lock, open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"worker": number, "t": time.time(), **entry}) + "\n")

    note(started=True, info=link.info, pid=os.getpid())
    stop = threading.Event()

    def heard(message: dict) -> None:
        note(heard=message)
        if message.get("stop") or message.get("eof"):
            stop.set()
        if message.get("pause"):  # as a worker does after a live/ 200
            link.send(sent=[message["pause"]["from"]])

    link.listen(heard)
    if mode == "crash":
        link.send(crash="MemoryError: in C:\\Users\\Kassa\\box.py at 0x00007FFD4E3A1234")
        return 1
    if mode == "die":
        return 3
    if mode == "restart":
        link.send(beat=1)
        return 75
    if mode == "stop":
        for _ in range(3):
            link.send(beat=1)
            time.sleep(0.05)
        return 0
    if mode == "hang":
        for _ in range(3):
            link.send(beat=1)
            time.sleep(0.05)
        link.send(stuck="control")
        time.sleep(60)
        return 0
    while not stop.wait(0.05):  # beat
        link.send(beat=1)
    note(stopped=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
