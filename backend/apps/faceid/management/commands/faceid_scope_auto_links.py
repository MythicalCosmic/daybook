"""Move the automatic Face ID links made before links had terminals to the terminal whose scan
made them:

    manage.py faceid_scope_auto_links                  (dry run: prints what it would do)
    manage.py faceid_scope_auto_links --apply          (writes, in one transaction)
    manage.py faceid_scope_auto_links --company 1 [--apply]

Every Hikvision terminal numbers its people on its own: number 4 on one terminal may be someone
else on another. Until links had terminals (`FaceLink.device`), a number linked automatically by
name (`auto`) held on every terminal of the company, so another terminal's number 4 was counted as
that person. Automatic links now hold on the terminal whose scan matched the name; this command
gives the older ones (auto, no terminal) that terminal: the terminal of the scan of the number,
flagged "linked automatically", that counted for the link's person and arrived no later than the
link was made (the latest such; else the earliest such at all). A link whose scan can't be found
(the terminal was removed) or whose terminal already has a link for the number stays as it is and
is listed. Links made by hand are never touched. Safe to run again: a moved link has a terminal
and is skipped.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.faceid.models import FaceDevice, FaceEvent, FaceLink

# The scan is stored a moment after its link is made (one request): allow for it.
MADE_WITH = timedelta(minutes=1)


def scan_that_made(link: FaceLink) -> FaceEvent | None:
    """The scan whose name made `link` automatically (see the module docstring)."""
    scans = FaceEvent.objects.filter(
        company_id=link.company_id,
        number_key=link.number_key,
        membership_id=link.membership_id,
        flags__contains=[FaceEvent.Flag.AUTO_LINKED],
    ).select_related("device")
    made = scans.filter(received_at__lte=link.created_at + MADE_WITH)
    return made.order_by("-received_at", "-pk").first() or scans.order_by("received_at").first()


def terminal_for(link: FaceLink) -> FaceDevice | None:
    scan = scan_that_made(link)
    return scan.device if scan is not None else None


class Command(BaseCommand):
    help = (
        "Move automatic Face ID links (made by name, for every terminal) to the terminal whose "
        "scan made them. Dry run unless --apply."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true", help="Write the changes (default: only show them)."
        )
        parser.add_argument("--company", type=int, help="Only this company's links.")

    def handle(self, *args, **options):
        apply, company = options["apply"], options.get("company")
        links = (
            FaceLink.objects.filter(auto=True, device__isnull=True, membership__isnull=False)
            .select_related("membership")
            .order_by("company_id", "number_key", "pk")
        )
        if company:
            links = links.filter(company_id=company)
        moved, left = 0, 0
        with transaction.atomic():
            for link in links.select_for_update(of=("self",)):
                device = terminal_for(link)
                where = f"company {link.company_id} · number {link.employee_no} · {link.membership}"
                if device is None:
                    left += 1
                    self.stdout.write(f"{where}: no scan made it; left for every terminal")
                    continue
                taken = FaceLink.objects.filter(
                    company_id=link.company_id, device=device, number_key=link.number_key
                ).exists()
                if taken:
                    left += 1
                    self.stdout.write(
                        f"{where}: terminal {device.pk} {device.name!r} already has a link for "
                        "the number; left for every terminal"
                    )
                    continue
                moved += 1
                self.stdout.write(f"{where} -> terminal {device.pk} {device.name!r}")
                if apply:
                    FaceLink.objects.filter(pk=link.pk).update(device=device)
        verb = "moved" if apply else "to move"
        summary = f"{moved} automatic link(s) {verb}, {left} left as they are."
        if not apply:
            summary += " Dry run: nothing written (add --apply)."
        self.stdout.write(self.style.SUCCESS(summary))
