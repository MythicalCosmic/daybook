"""The first run, for someone who is not a programmer: ``koz-agent`` with no arguments, as the
Windows installer's “Daybook Ko‘z” shortcut starts it (contract §10).

- A box that is not paired yet, or has no cameras, gets a short setup in the console, in Uzbek
  with English in brackets: pair with Daybook (paste the command the dashboard shows, or its
  address and the code), the NVR's address and login (``nvr set``: the password is typed, never
  shown, and kept only in the secret store), and on Windows “start with Windows” (a Task
  Scheduler task at log on, no admin needed). Then it runs.
- A paired box with cameras just runs and says where its status page is; when one already runs,
  its status page opens instead.
- ``koz-agent setup`` asks it all again (the Start menu's “Ko‘z sozlash”).

The window stays open at the end until Enter, so a double-click never flashes an error away.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "Daybook Koz"  # the Task Scheduler task (ASCII: schtasks quoting stays simple)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXAMPLE_SERVER = "https://daybook.example"
EXAMPLE_CODE = "KOZ-7F3K-92QD"
YES = {"h", "ha", "yes", "1", "+"}
NO = {"n", "no", "yo‘q", "yo'q", "yo`q", "yoq", "2", "-"}

_CODE = re.compile(r"(?:KOZ[-_]?)?([0-9A-Z]{4})[-_]?([0-9A-Z]{4})", re.IGNORECASE)
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")
_SKIP = {"koz-agent", "koz-agent.exe", "pair", "uv", "run", "./koz-gpu", "koz-gpu.cmd"}


class Abort(Exception):
    """The console closed its input (Ctrl+Z, Ctrl+D): the setup stops."""


# --- what the person types --------------------------------------------------------------------


def _address(token: str) -> bool:
    low = token.lower()
    return (
        low.startswith(("http://", "https://"))
        or "." in token
        or ":" in token
        or low == "localhost"
    )


def parse_pair_line(text: str) -> tuple[str | None, str | None]:
    """The Daybook address and the pairing code in what was pasted: the dashboard's whole command
    (``koz-agent pair https://… KOZ-…``), the address and the code, or either alone. The code may
    be typed apart after ``KOZ`` (``KOZ 7F3K 92QD``)."""
    tokens = [raw.strip("\"'`“”‘’<>,;()[]") for raw in text.replace(" ", " ").split()]
    tokens = [token for token in tokens if token and token.lower() not in _SKIP]
    server = code = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if _address(token):
            server = server or token.rstrip("/")
        elif code is None:
            prefix = token.upper() == "KOZ"
            after = tokens[index + 1 : index + 3]
            tries = ["".join(after[:1]), "".join(after)] if prefix else [token]
            for extra, candidate in enumerate(tries, start=1 if prefix else 0):
                match = _CODE.fullmatch(candidate)
                if match:
                    code = f"KOZ-{match.group(1)}-{match.group(2)}".upper()
                    index += extra
                    break
        index += 1
    return server, code


def parse_nvr_address(text: str) -> tuple[str, int] | None:
    """``192.168.1.64``, ``192.168.1.64:8080`` or ``http://nvr.local/`` → (host, ISAPI port)."""
    text = text.strip().strip("\"'")
    text = re.sub(r"^[a-z]+://", "", text, flags=re.IGNORECASE).split("/", 1)[0]
    if "@" in text:  # never a login in the address: it would end up in the settings
        return None
    host, _, port = text.partition(":")
    if not _HOST.match(host) or (port and not port.isdigit()):
        return None
    number = int(port) if port else 80
    return (host, number) if 0 < number < 65536 else None


# --- the console ------------------------------------------------------------------------------


def _say(text: str = "") -> None:
    from .cli import _print

    _print(text)


def _ask(prompt: str) -> str:
    try:
        return input(f"{prompt}: ").strip()
    except EOFError as exc:
        raise Abort from exc


def _yes(question: str, *, default: bool) -> bool:
    hint = "[Enter = ha (yes), n = yo‘q (no)]" if default else "[h = ha (yes), Enter = yo‘q (no)]"
    while True:
        answer = _ask(f"{question} {hint}").lower()
        if not answer:
            return default
        if answer in YES:
            return True
        if answer in NO:
            return False
        _say("Ha (h) yoki yo‘q (n)? (Yes or no?)")


def _step(number: int, total: int, uz: str, en: str) -> None:
    _say()
    _say(f"{number}/{total}  {uz} ({en})")


def _interactive() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _pause() -> None:
    if not _interactive():
        return
    with contextlib.suppress(EOFError, KeyboardInterrupt):
        input("\nOynani yopish uchun Enter bosing (press Enter to close)… ")


# --- the steps --------------------------------------------------------------------------------


def _settings():
    from .cli import _paths
    from .settings import Settings

    return Settings.load(_paths()["settings"])


def _paired(settings) -> bool:
    from .cli import _store

    return bool(settings.server and _store().get("token"))


def has_cameras(settings) -> bool:
    """Whether this box has cameras to read: an NVR's channels (its login not refused) or a
    source of its own."""
    return any(n.channels and not n.auth_failed_at for n in settings.nvrs) or bool(settings.sources)


_has_cameras = has_cameras


def _pair_step(again: bool, total: int) -> None:
    from .cli import pair_box
    from .client import DaybookError, OfflineError

    settings = _settings()
    _step(1, total, "Daybook bilan ulash", "pair with Daybook")
    if _paired(settings):
        name = (settings.agent or {}).get("name")
        _say(f"Ulangan (paired): {settings.server}" + (f" · {name}" if name else ""))
        if not again or not _yes("Qayta ulaysizmi? (Pair it again?)", default=False):
            return
    _say("Daybook’da: Ko‘z → Kameralar va qutilar → Qutini ulash. U ko‘rsatgan buyruqni nusxalang")
    _say("va shu yerga qo‘ying. (In Daybook: Ko‘z → Cameras and boxes → Pair a box. Copy the")
    _say("command it shows and paste it here.) Bo‘sh qoldirsangiz, Daybook’siz davom etadi")
    _say("(leave it empty to go on without Daybook).")
    while True:
        line = _ask("Buyruq yoki kod (command or code)")
        if not line:
            _say("Daybook’siz davom etamiz (going on without Daybook).")
            return
        server, code = parse_pair_line(line)
        if code and not server:
            known = settings.server
            hint = f" [{known}]" if known else f", masalan (e.g.) {EXAMPLE_SERVER}"
            server = _ask(f"Daybook manzili (Daybook’s address){hint}") or known
        if server and not code:
            _, code = parse_pair_line(_ask(f"Ulash kodi (pairing code), masalan {EXAMPLE_CODE}"))
        if not server or not code:
            _say("Manzil ham, kod ham kerak (both the address and the code are needed).")
            continue
        try:
            agent = pair_box(server, code)
        except OfflineError as exc:
            _say(f"Daybook’ga ulanib bo‘lmadi (could not reach Daybook): {exc.detail or exc}.")
            _say("Internetni va manzilni tekshiring (check the internet and the address).")
            continue
        except DaybookError as exc:
            if exc.code == "bad_code":
                _say(
                    "Bu kod noma’lum, ishlatilgan yoki muddati o‘tgan: Daybook’da yangi kod oling."
                )
                _say("(This code is unknown, used or expired: get a new one in Daybook.)")
            else:
                _say(f"Ulanmadi (pairing failed): {exc}")
            continue
        except Exception as exc:  # an address httpx cannot use
            _say(f"Ulanmadi (pairing failed): {exc}")
            continue
        company = (agent.get("company") or {}).get("name", "")
        branch = (agent.get("branch") or {}).get("name", "")
        where = f" · {branch}" + (f" ({company})" if company else "") if branch else ""
        _say(f"Ulandi (paired): {agent.get('name', 'Ko‘z qutisi')}{where}")
        return


def _nvr_step(again: bool, total: int) -> None:
    from .cli import cmd_nvr

    settings = _settings()
    _step(2, total, "Registrator", "the NVR")
    if settings.nvrs:
        for nvr in settings.nvrs:
            state = " — login noto‘g‘ri (wrong login)" if nvr.auth_failed_at else ""
            _say(f"Saqlangan (saved): {nvr.host}, {len(nvr.channels)} ta kamera (cameras){state}")
        wrong = any(nvr.auth_failed_at for nvr in settings.nvrs)
        if not wrong and not (
            again
            and _yes(
                "Registratorni qo‘shasizmi yoki o‘zgartirasizmi? (Add or change one?)",
                default=False,
            )
        ):
            return
    _say("Kameralar ulangan registratorning manzili, masalan 192.168.1.64. Bo‘sh qoldirsangiz,")
    _say("o‘tkazib yuboriladi. (The address of the NVR the cameras are on, e.g. 192.168.1.64;")
    _say("leave it empty to skip.)")
    while True:
        text = _ask("Manzil (address)")
        if not text:
            return
        parsed = parse_nvr_address(text)
        if parsed is not None:
            break
        _say("Bu manzilga o‘xshamaydi (that does not look like an address), masalan 192.168.1.64")
    host, port = parsed
    known = settings.nvr(host)
    default_user = known.user if known else "admin"
    user = _ask(f"Foydalanuvchi (user) [{default_user}]") or default_user
    for attempt in range(3):
        password = getpass.getpass("Parol (password; ko‘rinmaydi, not shown): ")
        if not password:
            _say("Parol kiritilmadi: registrator saqlanmadi (no password: the NVR was not saved).")
            return
        args = argparse.Namespace(
            nvr_cmd="set",
            host=host,
            port=port,
            rtsp_port=None,
            user=user,
            time="auto",
            channels=None,
            stream="sub",
            password=password,
        )
        if cmd_nvr(args) == 0:
            saved = _settings().nvr(host)
            count = len(saved.channels) if saved else 0
            _say(f"Registrator saqlandi (NVR saved): {count} ta kamera ({count} cameras).")
            return
        _say(
            "Hikvision bir necha xato urinishdan keyin hisobni bloklaydi: avval parolni tekshiring."
        )
        _say("(Hikvision locks the account after a few wrong tries: check the password first.)")
        if attempt == 2 or not _yes("Parolni qayta kiritasizmi? (Type it again?)", default=False):
            _say("Keyinroq Start menyusidagi «Ko‘z sozlash» bilan qayta urining")
            _say("(try again later with “Ko‘z sozlash” in the Start menu).")
            return


def _autostart_step(total: int) -> None:
    _step(3, total, "Windows bilan ishga tushirish", "start with Windows")
    installed = autostart_installed()
    if installed:
        _say("Yoqilgan (on): Ko‘z siz kompyuterga kirganingizda o‘zi ishga tushadi.")
    else:
        _say("Ko‘z siz kompyuterga kirganingizda o‘zi ishga tushadi (Ko‘z starts by itself when")
        _say("you log on to this PC).")
    if _yes("Yoqilsinmi? (Turn it on?)", default=True):
        ok, said = install_autostart()
        if ok:
            _say(f"Yoqildi (on): Vazifalar rejalashtiruvchisida «{TASK_NAME}» (Task Scheduler).")
        else:
            _say(f"Yoqib bo‘lmadi (could not turn it on): {said}")
    elif installed:
        ok, said = remove_autostart()
        _say("O‘chirildi (off)." if ok else f"O‘chirib bo‘lmadi (could not turn it off): {said}")


def _running(url: str) -> bool:
    import httpx

    try:
        return httpx.get(f"{url}/api/status", timeout=1.5).status_code == 200
    except Exception:  # nothing there
        return False


def _run(settings) -> int:
    from .cli import build_parser, cmd_run

    url = f"http://127.0.0.1:{settings.status_port}"
    if _running(url):
        _say(f"Ko‘z allaqachon ishlayapti (Ko‘z is already running): {url}")
        _say("Yangi sozlamalar uchun uning oynasini yoping va «Daybook Ko‘z»ni qayta oching")
        _say("(for new settings close its window and open Daybook Ko‘z again).")
        with contextlib.suppress(Exception):  # no browser: the address is printed above
            webbrowser.open(url)
        return 0
    _say()
    _say("Ko‘z ishga tushmoqda (Ko‘z is starting).")
    _say(f"Holat sahifasi (status page): {url}")
    _say(
        "Bu oynani yopmang: yopilsa, Ko‘z to‘xtaydi (keep this window open: closing it stops Ko‘z)."
    )
    _say()
    return cmd_run(build_parser().parse_args(["run"]))


def setup(*, again: bool = True) -> int:
    """The setup steps, then ``run``."""
    from . import __version__

    total = 3 if sys.platform == "win32" else 2
    _say(f"Daybook Ko‘z {__version__}: sozlash (setup)")
    _say("Bu kompyuter dorixona kameralarini tahlil qiladi va natijani Daybook’ga yuboradi.")
    _say("(This PC analyses the pharmacy’s cameras and sends the results to Daybook.)")
    _pair_step(again, total)
    _nvr_step(again, total)
    if sys.platform == "win32":
        _autostart_step(total)
    settings = _settings()
    if not _has_cameras(settings):
        _say()
        _say("Hali kamera yo‘q: registratorni «Ko‘z sozlash» bilan qo‘shing.")
        _say("(No cameras yet: add the NVR with “Ko‘z sozlash”.)")
        return 2
    return _run(settings)


def _guarded(work) -> int:
    try:
        code = work()
    except (Abort, KeyboardInterrupt):
        _say()
        _say("To‘xtatildi (stopped).")
        code = 1
    _pause()
    return code


def first_run() -> int:
    """``koz-agent`` with no arguments: set up what is missing, then run."""

    def work() -> int:
        settings = _settings()
        if _paired(settings) and _has_cameras(settings):
            return _run(settings)
        if not _interactive():
            _say("Not set up yet: run `koz-agent setup` in a console, or see `koz-agent --help`.")
            return 2
        return setup(again=False)

    return _guarded(work)


def run_setup() -> int:
    """``koz-agent setup``: every step again."""
    return _guarded(lambda: setup(again=True))


# --- start with Windows (Task Scheduler, no admin) ----------------------------------------------


def autostart_command() -> tuple[str, str, str]:
    """(program, arguments, working folder) for the log-on task: the installed exe, or this
    Python with the agent's module when it runs from source."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), "run", str(exe.parent)
    return str(Path(sys.executable).resolve()), "-m koz_agent run", str(Path.cwd())


def windows_user() -> str:
    domain, user = os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")
    return f"{domain}\\{user}" if domain and user else getpass.getuser()


def task_xml(program: str, arguments: str, folder: str, user: str) -> str:
    """A task that starts Ko‘z 30 s after this user logs on, as this user without a password
    (``InteractiveToken``, least privilege), never stopped for the battery or after 72 hours,
    started again a minute after it fails. A log-on trigger limited to one's own user is what a
    user without admin rights may register."""
    user = escape(user)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Daybook Ko‘z: the camera analysis of this pharmacy (koz-agent run).</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
      <Delay>PT30S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(folder)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args: str) -> tuple[int, str]:
    try:
        result = subprocess.run(
            ["schtasks", *args], capture_output=True, timeout=30, creationflags=NO_WINDOW
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    encoding = "utf-8"
    if sys.platform == "win32":
        import ctypes

        encoding = f"cp{ctypes.windll.kernel32.GetOEMCP()}"  # type: ignore[attr-defined]
    output = (result.stdout or b"") + (result.stderr or b"")
    return result.returncode, " ".join(output.decode(encoding, errors="replace").split())


def install_autostart() -> tuple[bool, str]:
    from .paths import data_dir

    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "autostart-task.xml"
    path.write_text(task_xml(*autostart_command(), windows_user()), encoding="utf-16")
    try:
        code, said = _schtasks("/Create", "/TN", TASK_NAME, "/XML", str(path), "/F")
    finally:
        path.unlink(missing_ok=True)
    return code == 0, said


def remove_autostart() -> tuple[bool, str]:
    code, said = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    return code == 0, said


def autostart_installed() -> bool:
    return _schtasks("/Query", "/TN", TASK_NAME)[0] == 0
