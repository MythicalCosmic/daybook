"""The shape of `GET live/` for drf-spectacular. The view answers `services.live_day` as it is
(already JSON); these serializers describe it. See `apps.live.services` for what each row means,
in particular `TaskSerializer.done` (the moment a task counts as finished)."""

from rest_framework import serializers

from apps.attendance.models import AttendanceRecord
from apps.companies.models import BranchKind
from apps.tasks.models import Task

PROOF_KINDS = ("photo", "text", "file", "reading")
STAY_STATUSES = ("open", "closed", "auto_closed")
AWAY_STATUSES = ("absent", "excused")


class WindowSerializer(serializers.Serializer):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()

    class Meta:
        ref_name = "LiveWindow"


class CompanySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()

    class Meta:
        ref_name = "LiveCompany"


class BranchSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    code = serializers.CharField(allow_blank=True)
    kind = serializers.ChoiceField(choices=BranchKind.choices)
    opens_at = serializers.CharField(allow_null=True, help_text="HH:MM, company time.")
    closes_at = serializers.CharField(allow_null=True, help_text="HH:MM, company time.")
    open_24h = serializers.BooleanField()
    open_today = serializers.BooleanField(
        help_text="Open around the clock, or the day's weekday is one of its open weekdays."
    )
    address = serializers.CharField(allow_blank=True)
    lat = serializers.FloatField(allow_null=True)
    lng = serializers.FloatField(allow_null=True)

    class Meta:
        ref_name = "LiveBranch"


class PersonSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Membership id.")
    name = serializers.CharField()
    short = serializers.CharField(help_text='First name and the last name\'s initial: "Ali V."')
    initials = serializers.CharField()
    position = serializers.CharField(allow_null=True)
    pharmacist = serializers.BooleanField(
        help_text="Counts as a qualified pharmacist on duty under HR's coverage rule (false "
        "while the rule doesn't run)."
    )
    avatar = serializers.CharField(allow_null=True, help_text="Photo URL, or null.")

    class Meta:
        ref_name = "LivePerson"


class ExpectedSerializer(serializers.Serializer):
    person = serializers.IntegerField()
    branch = serializers.IntegerField(allow_null=True)
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()

    class Meta:
        ref_name = "LiveExpected"


# A check-in. Its field "in" is a Python keyword, so the class is made with `type()`.
StaySerializer = type(
    "StaySerializer",
    (serializers.Serializer,),
    {
        "__module__": __name__,
        "id": serializers.IntegerField(help_text="Attendance record id."),
        "person": serializers.IntegerField(),
        "branch": serializers.IntegerField(allow_null=True),
        "in": serializers.DateTimeField(help_text="Check-in moment."),
        "out": serializers.DateTimeField(allow_null=True, help_text="Null: still there."),
        "source": serializers.ChoiceField(
            choices=AttendanceRecord.Source.choices,
            allow_null=True,
            help_text="How they checked in.",
        ),
        "late_min": serializers.IntegerField(help_text="Minutes late, as attendance counted them."),
        "status": serializers.ChoiceField(choices=STAY_STATUSES),
        "Meta": type("Meta", (), {"ref_name": "LiveStay"}),
    },
)


class AbsentSerializer(serializers.Serializer):
    person = serializers.IntegerField()
    branch = serializers.IntegerField(allow_null=True)
    status = serializers.ChoiceField(choices=AWAY_STATUSES)

    class Meta:
        ref_name = "LiveAbsent"


class AttendanceSerializer(serializers.Serializer):
    expected = ExpectedSerializer(many=True, help_text="Planned shifts of the day.")
    stays = StaySerializer(many=True, help_text="Check-ins, by check-in time.")
    absent = AbsentSerializer(many=True)

    class Meta:
        ref_name = "LiveAttendance"


class TaskSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    branch = serializers.IntegerField(allow_null=True)
    person = serializers.IntegerField(help_text="The assignee.")
    due = serializers.DateTimeField(allow_null=True)
    done = serializers.DateTimeField(
        allow_null=True,
        help_text="When it was finished: completed_at while the task is done or handed in "
        "for a check; null while it is open (a task sent back is open again).",
    )
    status = serializers.ChoiceField(choices=Task.Status.choices)
    late = serializers.BooleanField(
        help_text="Finished after its due moment, or still open past it now."
    )
    proof = serializers.ChoiceField(choices=PROOF_KINDS, allow_null=True)

    class Meta:
        ref_name = "LiveTask"


class TasksSerializer(serializers.Serializer):
    items = TaskSerializer(many=True)

    class Meta:
        ref_name = "LiveTasks"


class PointSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Stable per branch, label and unit.")
    name = serializers.CharField()
    branch = serializers.IntegerField(allow_null=True)
    unit = serializers.CharField(allow_blank=True)
    min = serializers.FloatField(allow_null=True)
    max = serializers.FloatField(allow_null=True)

    class Meta:
        ref_name = "LivePoint"


class ReadingSerializer(serializers.Serializer):
    point = serializers.IntegerField()
    at = serializers.DateTimeField()
    value = serializers.FloatField()
    ok = serializers.BooleanField(help_text="Within the allowed range.")
    person = serializers.IntegerField(allow_null=True)

    class Meta:
        ref_name = "LiveReading"


class ReadingsSerializer(serializers.Serializer):
    points = PointSerializer(many=True)
    items = ReadingSerializer(many=True)

    class Meta:
        ref_name = "LiveReadings"


class SalesBucketSerializer(serializers.Serializer):
    branch = serializers.IntegerField()
    at = serializers.DateTimeField(help_text="The quarter hour's start.")
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    count = serializers.IntegerField()

    class Meta:
        ref_name = "LiveSalesBucket"


class SalesSerializer(serializers.Serializer):
    currency = serializers.CharField()
    buckets = SalesBucketSerializer(many=True)

    class Meta:
        ref_name = "LiveSales"


class LiveDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    is_today = serializers.BooleanField()
    now = serializers.DateTimeField()
    timezone = serializers.CharField()
    window = WindowSerializer()
    company = CompanySerializer()
    branches = BranchSerializer(many=True)
    people = PersonSerializer(many=True, help_text="Everyone the sections mention, once.")
    attendance = AttendanceSerializer(
        allow_null=True, help_text="Null while attendance is off or not yours to see."
    )
    tasks = TasksSerializer(allow_null=True, help_text="Null without tasks.view_all.")
    readings = ReadingsSerializer(
        allow_null=True,
        help_text="Null without tasks.view_all, or while nothing is measured at all.",
    )
    sales = SalesSerializer(
        allow_null=True, help_text="Null while sales is off or not yours to see."
    )

    class Meta:
        ref_name = "LiveDay"
