"""Serializers of the Face ID owner endpoints (`faceid/…`): inputs are validated here, outputs
are the dicts `owner_api` builds, described for the OpenAPI schema."""

from django.db import models
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from apps.attendance.serializers import BranchRefSerializer, PersonCardSerializer, RefSerializer
from apps.faceid.models import FaceDevice, FaceEvent, FaceIdSettings
from apps.faceid.services import SETTINGS_FIELDS


class DeviceStatus(models.TextChoices):
    ONLINE = "online", _("Online")
    QUIET = "quiet", _("Quiet")
    NEVER = "never", _("Never connected")
    DISABLED = "disabled", _("Switched off")


STATUSES = DeviceStatus.choices


class SettingsSerializer(serializers.ModelSerializer):
    class Meta:
        ref_name = "FaceIdSettings"
        model = FaceIdSettings
        fields = SETTINGS_FIELDS


class DeviceInSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    branch_id = serializers.IntegerField()
    direction = serializers.ChoiceField(
        choices=FaceDevice.Direction.choices, default=FaceDevice.Direction.TOGGLE
    )


class DevicePatchSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, required=False)
    branch_id = serializers.IntegerField(required=False)
    direction = serializers.ChoiceField(choices=FaceDevice.Direction.choices, required=False)
    enabled = serializers.BooleanField(required=False)


class LastScanSerializer(serializers.Serializer):
    at = serializers.DateTimeField()
    name = serializers.CharField()
    action = serializers.ChoiceField(choices=FaceEvent.Action.choices)


class HistorySerializer(serializers.Serializer):
    skipped = serializers.IntegerField(help_text="Old scans the terminal sent that were skipped.")
    until = serializers.DateTimeField(allow_null=True, help_text="The newest skipped one's time.")
    active = serializers.BooleanField(help_text="Still coming: live scans start after it.")
    clock_hides = serializers.BooleanField(
        help_text="The terminal's clock is so far behind that its live scans look old too."
    )

    class Meta:
        ref_name = "FaceIdHistory"


class DeviceOutSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    branch = BranchRefSerializer()
    direction = serializers.ChoiceField(choices=FaceDevice.Direction.choices)
    enabled = serializers.BooleanField()
    vendor = serializers.CharField()
    model = serializers.CharField()
    ip = serializers.CharField()
    mac = serializers.CharField()
    status = serializers.ChoiceField(choices=STATUSES)
    last_seen_at = serializers.DateTimeField(allow_null=True)
    last_event_at = serializers.DateTimeField(allow_null=True)
    heartbeats = serializers.BooleanField()
    clock_offset_s = serializers.IntegerField(allow_null=True)
    clock_off = serializers.BooleanField()
    scans_today = serializers.IntegerField()
    hourly = serializers.ListField(child=serializers.IntegerField())
    last_scan = LastScanSerializer(allow_null=True)
    history = HistorySerializer()
    created_at = serializers.DateTimeField()

    class Meta:
        ref_name = "FaceIdDevice"


class ProtocolSerializer(serializers.Serializer):
    port = serializers.IntegerField()
    url = serializers.CharField()

    class Meta:
        ref_name = "FaceIdProtocol"


class SetupSerializer(serializers.Serializer):
    host = serializers.CharField()
    addressing = serializers.ChoiceField(choices=["hostname", "ipaddress"])
    path = serializers.CharField()
    recommended = serializers.ChoiceField(choices=["https", "http"])
    heartbeat_minutes = serializers.IntegerField()
    http = ProtocolSerializer()
    https = ProtocolSerializer()
    ip = serializers.CharField(help_text="The terminal's address in its own network, as it says.")
    last_event_at = serializers.DateTimeField(allow_null=True)
    last_seen_at = serializers.DateTimeField(allow_null=True)
    last_test_at = serializers.DateTimeField(allow_null=True)
    history = HistorySerializer()

    class Meta:
        ref_name = "FaceIdSetup"


class RecordBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.CharField()
    check_in_at = serializers.DateTimeField(allow_null=True)
    check_out_at = serializers.DateTimeField(allow_null=True)
    is_late = serializers.BooleanField()
    late_minutes = serializers.IntegerField()
    worked_minutes = serializers.IntegerField()

    class Meta:
        ref_name = "FaceIdRecordBrief"


class EventOutSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    event_at = serializers.DateTimeField()
    received_at = serializers.DateTimeField()
    device = RefSerializer()
    branch = BranchRefSerializer()
    kind = serializers.ChoiceField(choices=FaceEvent.Kind.choices)
    action = serializers.ChoiceField(choices=FaceEvent.Action.choices)
    method = serializers.CharField()
    verify_mode = serializers.CharField()
    employee_no = serializers.CharField()
    name_on_device = serializers.CharField()
    member = PersonCardSerializer(allow_null=True)
    record = RecordBriefSerializer(allow_null=True)
    flags = serializers.ListField(child=serializers.ChoiceField(choices=FaceEvent.Flag.choices))
    photo_url = serializers.CharField(allow_null=True)

    class Meta:
        ref_name = "FaceIdEvent"


class SuggestionSerializer(serializers.Serializer):
    member = PersonCardSerializer()
    score = serializers.IntegerField(help_text=_("How close the names are, 0 to 100."))
    has_number = serializers.BooleanField()

    class Meta:
        ref_name = "FaceIdSuggestion"


class LinkBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    auto = serializers.BooleanField()
    ignored = serializers.BooleanField()
    device = RefSerializer(
        allow_null=True, help_text=_("The terminal the link holds on; null: every terminal.")
    )

    class Meta:
        ref_name = "FaceIdLinkBrief"


class PersonRowSerializer(serializers.Serializer):
    employee_no = serializers.CharField()
    name_on_device = serializers.CharField()
    first_at = serializers.DateTimeField()
    last_at = serializers.DateTimeField()
    scans = serializers.IntegerField()
    device = RefSerializer()
    photo_url = serializers.CharField(allow_null=True)
    member = PersonCardSerializer(allow_null=True)
    link = LinkBriefSerializer(allow_null=True)
    mismatch = PersonCardSerializer(
        allow_null=True,
        help_text=_(
            "Whom the number is linked to on every terminal, when the name this terminal sends "
            "is clearly someone else's: the number needs a link on this terminal."
        ),
    )
    suggestions = SuggestionSerializer(many=True)

    class Meta:
        ref_name = "FaceIdPerson"


class NumberSerializer(serializers.Serializer):
    employee_no = serializers.CharField(max_length=32)


class LinkInSerializer(NumberSerializer):
    member_id = serializers.IntegerField()
    device_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text=_("Link on this terminal only; empty: on every terminal."),
    )


class LinkOutSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee_no = serializers.CharField()
    member = PersonCardSerializer(allow_null=True)
    auto = serializers.BooleanField()
    ignored = serializers.BooleanField()
    device = RefSerializer(
        allow_null=True, help_text=_("The terminal the link holds on; null: every terminal.")
    )
    created_at = serializers.DateTimeField()

    class Meta:
        ref_name = "FaceIdLink"


class LinkCreatedSerializer(LinkOutSerializer):
    replayed = serializers.IntegerField(
        help_text=_("How many of the number's earlier scans became attendance.")
    )

    class Meta:
        ref_name = "FaceIdLinkCreated"


class StatusDeviceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    branch = BranchRefSerializer()
    status = serializers.ChoiceField(choices=STATUSES)
    last_event_at = serializers.DateTimeField(allow_null=True)
    scans_today = serializers.IntegerField()

    class Meta:
        ref_name = "FaceIdStatusDevice"


class StatusSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    online = serializers.IntegerField()
    quiet = serializers.IntegerField()
    never = serializers.IntegerField()
    unlinked = serializers.IntegerField(allow_null=True)
    devices = StatusDeviceSerializer(many=True)

    class Meta:
        ref_name = "FaceIdStatus"


# The Face ID bot -----------------------------------------------------------------------------


class BotTokenSerializer(serializers.Serializer):
    token = serializers.CharField(write_only=True, max_length=200, help_text="From BotFather.")

    class Meta:
        ref_name = "FaceIdBotToken"


class BotPersonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    role = serializers.ChoiceField(
        choices=[("manager", "manager"), ("employee", "employee")],
        help_text="manager: scans and unknown faces; employee: their own check-ins.",
    )
    state = serializers.ChoiceField(
        choices=[("waiting", "waiting"), ("refused", "refused")],
        help_text="waiting: hasn't pressed Start yet; refused: Telegram said no (403).",
    )

    class Meta:
        ref_name = "FaceIdBotPerson"


class BotSerializer(serializers.Serializer):
    """The Face ID bot as the dashboard shows it: never the token."""

    configured = serializers.BooleanField()
    bot_username = serializers.CharField(allow_null=True)
    bot_name = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(FaceIdSettings.BotStatus.choices)
    checked_at = serializers.DateTimeField(allow_null=True)
    start_url = serializers.CharField(allow_null=True, help_text="t.me link with ?start.")
    started = serializers.IntegerField(help_text="Recipients who pressed Start.")
    pending = BotPersonSerializer(many=True, help_text="Recipients who still have to.")

    class Meta:
        ref_name = "FaceIdBot"


class BotSentSerializer(serializers.Serializer):
    sent = serializers.BooleanField()

    class Meta:
        ref_name = "FaceIdBotSent"
