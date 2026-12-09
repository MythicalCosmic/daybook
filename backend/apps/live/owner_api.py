"""`GET live/`: the live day of the dashboard's live board (`apps.live.services`).

The attendance Today board's permission (`attendance.view`) and branch scope: a branch manager
sees only their branches, and each section the module and permission of its own pages. `date`
is a company-local day, today by default; a future one or one more than `MAX_DAYS_BACK` days
ago is a 400. `branch` narrows to one branch; another company's, an inactive one or one outside
the caller's scope is a 404.
"""

from datetime import date, timedelta

from django.utils import timezone
from django.utils.translation import gettext as _
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.attendance import clock
from apps.companies.models import Branch
from apps.console.base import OwnerAPIView
from apps.live import services
from apps.live.serializers import LiveDaySerializer
from apps.members import scope
from apps.members.permissions import Perm


class LiveView(OwnerAPIView):
    """The whole day of the company (or of one branch), to draw live or replay."""

    perm = Perm.ATTENDANCE_VIEW

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "date", str, description="YYYY-MM-DD in the company's time zone; today by default."
            ),
            OpenApiParameter("branch", int, description="One branch (within your scope)."),
        ],
        responses=LiveDaySerializer,
    )
    def get(self, request, company_id):
        now = timezone.now()
        day = self.day(request.query_params.get("date"), clock.today(self.company, now))
        branch = self.branch(request.query_params.get("branch"))
        return Response(
            services.live_day(self.company, day, membership=self.membership, branch=branch, now=now)
        )

    def day(self, value: str | None, today: date) -> date:
        if not value:
            return today
        try:
            day = date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError({"date": [_("Give a day as YYYY-MM-DD.")]}) from exc
        if day > today:
            raise ValidationError({"date": [_("The day can't be in the future.")]})
        if day < today - timedelta(days=services.MAX_DAYS_BACK):
            raise ValidationError(
                {
                    "date": [
                        _("Only the last %(days)s days can be shown.")
                        % {"days": services.MAX_DAYS_BACK}
                    ]
                }
            )
        return day

    def branch(self, value: str | None) -> Branch | None:
        if value in (None, ""):
            return None
        try:
            branch_id = int(value)
        except ValueError as exc:
            raise ValidationError({"branch": [_("Give a number.")]}) from exc
        branch = Branch.objects.filter(company=self.company, pk=branch_id, is_active=True).first()
        if branch is None or not scope.allows(self.branch_scope, branch.pk):
            raise NotFound
        return branch
