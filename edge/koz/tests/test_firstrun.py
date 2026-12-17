"""The first run for someone who is not a programmer (``koz-agent`` with no arguments and
``koz-agent setup``), the log-on task, and ``koz-agent speed``."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from koz_agent import cli, control, detectors, firstrun
from koz_agent.detectors import DetectorPlan, DetectorPool
from koz_agent.devserver import FakeDaybook
from koz_agent.settings import NvrSettings, Settings

from .test_speed_nvr import FakeYolox, _fake_nvr


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "koz-agent pair https://daybook.example KOZ-7F3K-92QD",
            ("https://daybook.example", "KOZ-7F3K-92QD"),
        ),
        (
            ' "koz-agent" pair https://daybook.example/  koz-7f3k-92qd ',
            ("https://daybook.example", "KOZ-7F3K-92QD"),
        ),
        ("daybook.example:8443 7F3K92QD", ("daybook.example:8443", "KOZ-7F3K-92QD")),
        ("http://127.0.0.1:8780 KOZ 7F3K 92QD", ("http://127.0.0.1:8780", "KOZ-7F3K-92QD")),
        ("KOZ 7F3K-92QD", (None, "KOZ-7F3K-92QD")),
        ("KOZ-7F3K-92QD", (None, "KOZ-7F3K-92QD")),
        ("https://daybook.example", ("https://daybook.example", None)),
        ("pair it now please", (None, None)),
        ("", (None, None)),
    ],
)
def test_the_pairing_line_is_read_however_it_was_pasted(text, expected):
    assert firstrun.parse_pair_line(text) == expected


def test_the_nvr_address_is_read_without_a_login_in_it():
    assert firstrun.parse_nvr_address("192.168.1.64") == ("192.168.1.64", 80)
    assert firstrun.parse_nvr_address(" 192.168.1.64:8080 ") == ("192.168.1.64", 8080)
    assert firstrun.parse_nvr_address("http://nvr.local/doc/page/login.asp") == ("nvr.local", 80)
    for bad in ("admin:secret@192.168.1.64", "not an address", "192.168.1.64:99999", ":80"):
        assert firstrun.parse_nvr_address(bad) is None


def test_the_task_starts_the_box_at_log_on_every_5_minutes_and_on_unlock():
    """§14.3: no admin, never stopped by itself, started again by Windows."""
    program = r"C:\Users\Kassa\AppData\Local\Programs\Daybook Ko‘z\koz-box.exe"
    xml = firstrun.task_xml(program, "run", program.rsplit("\\", 1)[0], r"KASSA-PC\Kassa & Co")
    root = ET.fromstring(xml.encode("utf-16"))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    triggers = root.find("t:Triggers", ns)
    assert [child.tag.split("}")[1] for child in triggers] == [
        "LogonTrigger",
        "TimeTrigger",
        "SessionStateChangeTrigger",
    ]
    assert triggers.find("t:LogonTrigger/t:UserId", ns).text == r"KASSA-PC\Kassa & Co"
    assert triggers.find("t:LogonTrigger/t:Delay", ns).text == "PT30S"
    every = triggers.find("t:TimeTrigger", ns)
    assert every.find("t:Repetition/t:Interval", ns).text == "PT5M"
    assert every.find("t:Repetition/t:Duration", ns) is None  # indefinitely
    assert every.find("t:Repetition/t:StopAtDurationEnd", ns).text == "false"
    assert every.find("t:StartBoundary", ns).text == firstrun.TASK_START
    unlock = triggers.find("t:SessionStateChangeTrigger", ns)
    assert unlock.find("t:StateChange", ns).text == "SessionUnlock"
    assert unlock.find("t:UserId", ns).text == r"KASSA-PC\Kassa & Co"
    without = ET.fromstring(firstrun.task_xml(program, "run", "C:\\", "u", unlock=False))
    assert without.find("t:Triggers/t:SessionStateChangeTrigger", ns) is None
    principal = root.find("t:Principals/t:Principal", ns)
    assert principal.find("t:LogonType", ns).text == "InteractiveToken"
    assert principal.find("t:RunLevel", ns).text == "LeastPrivilege"
    settings = root.find("t:Settings", ns)
    assert settings.find("t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert settings.find("t:DisallowStartIfOnBatteries", ns).text == "false"
    assert settings.find("t:StopIfGoingOnBatteries", ns).text == "false"
    assert settings.find("t:ExecutionTimeLimit", ns).text == "PT0S"
    action = root.find("t:Actions/t:Exec", ns)
    assert action.find("t:Command", ns).text == program
    assert action.find("t:Arguments", ns).text == "run"


@pytest.fixture
def console(monkeypatch, capsys):
    """Scripted answers for ``input`` and ``getpass``; what was printed."""
    answers: list[str] = []
    passwords: list[str] = []

    def fake_input(prompt=""):
        if not answers:
            raise AssertionError(f"an unexpected question: {prompt}")
        return answers.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(firstrun.getpass, "getpass", lambda _prompt="": passwords.pop(0))
    monkeypatch.setattr(firstrun, "_interactive", lambda: True)
    up = [False]  # the status page answers once the box was started in the background
    monkeypatch.setattr(firstrun, "_running", lambda _url: up[0])
    opened: list = []
    monkeypatch.setattr(firstrun.webbrowser, "open", opened.append)
    started: list = []

    def start() -> int:
        started.append(True)
        up[0] = True
        return 4321

    monkeypatch.setattr(control, "start_background", start)
    monkeypatch.setattr(cli, "cmd_run", lambda _args: pytest.fail("the box in the console"))
    return answers, passwords, (started, opened, up), capsys


def test_first_run_pairs_takes_the_nvr_login_and_runs(console, tmp_path):
    answers, passwords, runs, capsys = console
    fake = FakeDaybook()
    server = fake.serve(port=0)
    daybook = f"http://127.0.0.1:{server.server_address[1]}"
    nvr = _fake_nvr()
    isapi = nvr.FakeIsapi(4, {"1": "Kassa 1"}, "admin", "fake-pass-3", listing=True, dead=set())
    isapi.rtsp_port = 8554
    nvr_server = nvr.serve_isapi(isapi, tmp_path, 0)
    try:
        answers += [
            "KOZ-0000-0000",  # a code alone: the address is asked
            daybook,  # Daybook answers that the code is unknown: asked again
            f"koz-agent pair {daybook} {fake.new_code()}",
            f"127.0.0.1:{nvr_server.server_address[1]}",
            "",  # the user: admin
            "h",  # the wrong password: type it again
            "",  # Enter to close
        ]
        if firstrun.sys.platform == "win32":
            answers.insert(-1, "n")  # not now: start with Windows
        passwords += ["wrong-one", "fake-pass-3"]
        assert cli.main([]) == 0
    finally:
        server.shutdown()
        nvr_server.shutdown()
    out = capsys.readouterr().out
    started, opened, _up = runs
    assert "noma’lum" in out and "Ulandi (paired): Asosiy qutisi" in out
    assert "Wrong NVR login" in out and "4 ta kamera (4 cameras)" in out
    assert "Ko‘z now runs in the background" in out and "you can close this window" in out
    assert started == [True] and opened == ["http://127.0.0.1:8737"]
    settings = Settings.load(cli._paths()["settings"])
    assert settings.server == daybook and cli._store().get("token").startswith("koz_")
    assert settings.nvrs[0].user == "admin" and len(settings.nvrs[0].channels) == 4
    assert cli._store().get("nvr:127.0.0.1:password") == "fake-pass-3"
    assert "fake-pass-3" not in cli._paths()["settings"].read_text(encoding="utf-8")
    assert answers == [] and passwords == []


def test_a_box_set_up_starts_in_the_background_and_one_running_opens_its_page(console):
    answers, _passwords, (started, opened, _up), capsys = console
    paths = cli._paths()
    settings = Settings(server="http://127.0.0.1:9", nvrs=[NvrSettings("192.168.1.64")])
    settings.nvrs[0].channels = [{"id": 1, "name": "Kassa 1"}]
    settings.save(paths["settings"])
    cli._store().set("token", "koz_" + "x" * 40)
    answers.append("")  # Enter to close
    assert cli.main([]) == 0 and started == [True]
    out = capsys.readouterr().out
    assert "Holat sahifasi (status page): http://127.0.0.1:8737" in out
    assert "Ko‘z now runs in the background" in out and opened == ["http://127.0.0.1:8737"]
    answers.append("")  # it runs now: its page opens, nothing starts twice
    assert cli.main([]) == 0 and started == [True] and len(opened) == 2
    assert "allaqachon ishlayapti" in capsys.readouterr().out


def test_a_box_that_does_not_answer_in_20_s_is_still_left_to_start(console, monkeypatch):
    answers, _passwords, (started, opened, _up), capsys = console
    settings = Settings(server="http://127.0.0.1:9", sources=[])
    settings.nvrs = [NvrSettings("192.168.1.64", channels=[{"id": 1, "name": "Kassa"}])]
    settings.save(cli._paths()["settings"])
    cli._store().set("token", "koz_" + "x" * 40)
    monkeypatch.setattr(control, "start_background", lambda: started.append(True) or 1)
    monkeypatch.setattr(control, "wait", lambda _check, _timeout, every=0.25: False)
    answers.append("")
    assert cli.main([]) == 0 and started == [True]
    out = capsys.readouterr().out
    assert "its status page opens in a moment" in out and opened == ["http://127.0.0.1:8737"]


def test_without_a_console_an_unpaired_box_says_how_to_set_it_up(monkeypatch, capsys):
    monkeypatch.setattr(firstrun, "_interactive", lambda: False)
    assert cli.main([]) == 2
    assert "koz-agent setup" in capsys.readouterr().out


def test_closing_the_input_stops_the_setup_politely(console, monkeypatch):
    _answers, _passwords, (started, _opened, _up), capsys = console

    def closed(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    assert cli.main(["setup"]) == 1
    assert "To‘xtatildi (stopped)" in capsys.readouterr().out and started == []


def test_speed_reports_the_pc_and_what_run_chooses(monkeypatch, capsys):
    def fake_plan(model_for, **kwargs):
        def pool(name):
            return DetectorPool([FakeYolox(name, device="cuda", label=f"YOLOX-{name}")])

        measured = {"cuda-tiny": 40.0, "cuda-s": 12.0, "cuda-m": 6.0}
        return DetectorPlan(
            pool("tiny"),
            32.0,
            measured,
            "YOLOX-tiny on CUDA, YOLOX-s for the counters",
            pool("s"),
            40 / 12,
            engine="cuda",
            adapter="NVIDIA GeForce MX450",
            cameras=kwargs["cameras"],
        )

    monkeypatch.setattr(detectors, "plan_detectors", fake_plan)
    assert cli.main(["speed", "--cameras", "25"]) == 0
    out = capsys.readouterr().out
    assert "PC: " in out and "Graphics: " in out
    assert "Engine: CUDA on NVIDIA GeForce MX450" in out
    assert "Measured: YOLOX-tiny 40/s, YOLOX-s 12/s, YOLOX-m 6/s" in out
    assert "Models: YOLOX-tiny on every camera, YOLOX-s at the counters (25 cameras" in out
    assert "Analyses a second for all cameras: 32" in out
    assert "   4 cameras: YOLOX-s on every camera, YOLOX-m at the counters" in out
    assert "  32 cameras: YOLOX-tiny on every camera, YOLOX-s at the counters" in out


def test_speed_without_the_models_says_so(capsys):
    assert cli.main(["speed", "--no-download", "--device", "cpu"]) == 1
    out = capsys.readouterr().out
    assert "PC: " in out and "The detector cannot start: the model is missing" in out
