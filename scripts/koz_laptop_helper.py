"""Small readers for scripts/koz-laptop.sh (standard library only).

    koz_laptop_helper.py get '<expression over d>'   < json      e.g. 'd["company"]'
    koz_laptop_helper.py paired <agent.json>                     → "<server>|<box id>"
    koz_laptop_helper.py status <status.json>                    → a few lines about the box
"""

import json
import sys


def get(expression: str) -> None:
    data = json.load(sys.stdin)
    value = data
    for part in expression.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    print(value)


def paired(path: str) -> None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        print("|")
        return
    print(f"{data.get('server')}|{(data.get('agent') or {}).get('id')}")


def status(path: str) -> None:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    cameras = data.get("cameras") or []
    online = sum(1 for c in cameras if c.get("online"))
    analysed = [c.get("fps") or 0 for c in cameras if c.get("enabled")]
    average = sum(analysed) / len(analysed) if analysed else 0.0
    server = (data.get("server") or {}).get("state")
    print(
        f"  ✓ the box: {online}/{len(cameras)} cameras online, {average:.1f} analysed fps each, "
        f"detector {data.get('detector')}, Daybook {server}"
    )
    for camera in cameras:
        if camera.get("error"):
            print(f"    ! {camera['key']} {camera['name']}: {camera['error']}")


def count(kind: str) -> None:
    data = json.load(sys.stdin)
    cameras = data.get("cameras") or []
    if kind == "all":
        print(len(cameras))
    else:
        print(sum(1 for c in cameras if c.get("enabled")))


if __name__ == "__main__":
    command, *rest = sys.argv[1:]
    {"get": get, "paired": paired, "status": status, "count": count}[command](*rest)
