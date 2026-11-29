"""Ko‘z on one laptop: Daybook and the Ko‘z box on the same PC, for showing Ko‘z on site
(scripts/koz-laptop.sh drives it). Development only: it refuses to run unless DEBUG is on.

    manage.py koz_laptop setup --company "911 Dorixona" --owner-tg 1001 [--pair] [--json]
        The company (Ko‘z switched on), its first branch and its box, made once and reused.
        --pair prints a fresh pairing code for the box (valid 15 minutes, once).
        --close-open closes the box's open alerts before it starts again: without the scheduled
        jobs of a server, they would stay open from the last run.
    manage.py koz_laptop cameras --company "911 Dorixona" [--enable-all] [--roles] [--json]
        The box's cameras. --enable-all switches every camera on (the agent analyses only
        enabled cameras); --roles gives cameras still marked `other` a role read from their
        name (Kassa → counter, Kirish → entrance, Zal → floor, Ombor → storeroom).
        --apply FILE takes {"<key>": {"role": …, "zones": […]}} (what `koz-agent sources
        --suggest-zones` prints) for cameras that have no zones yet and are still `other`.

Changes go through the same services as the dashboard, so they are validated and audited.
"""

import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User
from apps.companies import services as companies
from apps.companies.models import Company, Feature
from apps.vision import conf, services
from apps.vision.models import Agent, Camera

# Words in a camera's name (as the NVR or the scene names it) and the role they suggest.
ROLE_WORDS = (
    (
        Camera.Role.COUNTER,
        ("kassa", "касса", "counter", "till", "peshtaxta", "prilavka", "прилавок"),
    ),
    (Camera.Role.ENTRANCE, ("kirish", "eshik", "вход", "дверь", "entrance", "door", "entry")),
    (Camera.Role.STOREROOM, ("ombor", "склад", "storeroom", "storage", "sklad")),
    (Camera.Role.FLOOR, ("zal", "зал", "floor", "hall", "savdo")),
)


def role_from_name(name: str) -> str | None:
    lowered = (name or "").lower()
    for role, words in ROLE_WORDS:
        if any(word in lowered for word in words):
            return role
    return None


class Command(BaseCommand):
    help = "Ko‘z on one laptop: the company, its box and its cameras (development only)."

    def add_arguments(self, parser):
        commands = parser.add_subparsers(dest="action", required=True)
        setup = commands.add_parser("setup", help="The company, branch and box; --pair for a code.")
        setup.add_argument("--company", required=True, help="The company's name (or id).")
        setup.add_argument("--branch", default="Asosiy", help="The branch for a new company.")
        setup.add_argument("--box", default="Asosiy qutisi", help="The box's name.")
        setup.add_argument("--owner-tg", type=int, required=True, help="The owner's Telegram id.")
        setup.add_argument("--pair", action="store_true", help="Print a fresh pairing code.")
        setup.add_argument(
            "--close-open", action="store_true", help="Close the box's open alerts (a restart)."
        )
        setup.add_argument("--json", action="store_true", dest="as_json")
        cameras = commands.add_parser("cameras", help="The box's cameras.")
        cameras.add_argument("--company", required=True, help="The company's name (or id).")
        cameras.add_argument("--enable-all", action="store_true")
        cameras.add_argument("--roles", action="store_true")
        cameras.add_argument("--apply", help="A JSON file of roles and zones by camera key.")
        cameras.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, action, **options):
        if not settings.DEBUG:
            raise CommandError("koz_laptop is for a laptop or a development machine (DEBUG on).")
        if action == "setup":
            self.setup(**options)
        else:
            self.cameras(**options)

    # --- setup ------------------------------------------------------------------------------

    def setup(self, *, company, branch, box, owner_tg, pair, close_open, as_json: bool, **_options):
        owner = User.objects.filter(telegram_id=owner_tg).first()
        if owner is None:
            raise CommandError(f"No user with Telegram id {owner_tg} (run `make demo` first).")
        with transaction.atomic():
            found = self.find_company(company)
            created = found is None
            if found is None:
                found = companies.create_company(name=company, owner=owner)
                first = found.branches.order_by("pk").first()
                if first is not None and first.name != branch:
                    first.name = branch[:100]
                    first.save(update_fields=["name"])
            if not conf.is_on(found):
                companies.set_features(found, by=None, features=[*found.features, Feature.VISION])
            agent = (
                Agent.objects.filter(company=found, name=box, removed_at__isnull=True)
                .order_by("pk")
                .first()
            )
            code = None
            if agent is None:
                agent, code = services.create_agent(
                    found, by=None, name=box, branch=found.branches.order_by("pk").first()
                )
        if pair and code is None:
            code = services.new_pairing(agent, by=None)
        closed = services.close_open_alerts(agent) if close_open else 0
        result = {
            "company": found.pk,
            "company_name": found.name,
            "company_created": created,
            "branch": agent.branch_id,
            "box": agent.pk,
            "box_name": agent.name,
            "paired": agent.paired,
            "cameras": agent.cameras.count(),
            "code": code.code if pair and code else None,
            "alerts_closed": closed,
        }
        self.out(result, as_json)

    # --- cameras ----------------------------------------------------------------------------

    def cameras(self, *, company, enable_all, roles, apply, as_json: bool, **_options):
        found = self.find_company(company)
        if found is None:
            raise CommandError(f"No company {company!r}.")
        suggested = {}
        if apply:
            try:
                with open(apply, encoding="utf-8") as fh:
                    suggested = json.load(fh)
            except (OSError, ValueError) as exc:
                raise CommandError(f"Cannot read {apply}: {exc}") from exc
            if not isinstance(suggested, dict):
                raise CommandError(f"{apply} must map camera keys to roles and zones.")
        rows = []
        cameras = Camera.objects.filter(company=found, agent__removed_at__isnull=True)
        for camera in cameras.order_by("channel", "key"):
            changes = {}
            if enable_all and not camera.enabled:
                changes["enabled"] = True
            suggestion = suggested.get(camera.key) or {}
            guess = suggestion.get("role") or (role_from_name(camera.name) if roles else None)
            if guess and camera.role == Camera.Role.OTHER and guess in Camera.Role.values:
                changes["role"] = guess
            if suggestion.get("zones") and not camera.zones:
                changes["zones"] = suggestion["zones"]
            if changes:
                camera = services.update_camera(camera, by=None, changes=changes)
            rows.append(
                {
                    "id": camera.pk,
                    "key": camera.key,
                    "name": camera.name,
                    "role": camera.role,
                    "enabled": camera.enabled,
                    "online": camera.online,
                    "zones": len(camera.zones or []),
                }
            )
        self.out({"company": found.pk, "cameras": rows}, as_json)

    # --- helpers ----------------------------------------------------------------------------

    def find_company(self, value) -> Company | None:
        value = str(value).strip()
        if value.isdigit():
            return Company.objects.filter(pk=int(value)).first()
        return Company.objects.filter(name__iexact=value).order_by("pk").first()

    def out(self, data: dict, as_json: bool) -> None:
        if as_json:
            self.stdout.write(json.dumps(data, ensure_ascii=False))
            return
        for key, value in data.items():
            if key == "cameras" and isinstance(value, list):
                for row in value:
                    state = "on " if row["enabled"] else "off"
                    online = "online " if row["online"] else "offline"
                    self.stdout.write(
                        f"  {state} {online} {row['key']:<16} {row['role']:<9} {row['name']}"
                    )
            else:
                self.stdout.write(f"{key}: {value}")
