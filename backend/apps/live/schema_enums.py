"""drf-spectacular enum names of the live day, merged into `ENUM_NAME_OVERRIDES`.

Read by file path when the settings load: lists of values (the choices live in
`apps.live.serializers`)."""

ENUM_NAME_OVERRIDES = {
    "LiveStayStatusEnum": ["open", "closed", "auto_closed"],
    "LiveAbsenceStatusEnum": ["absent", "excused"],
    "LiveProofEnum": ["photo", "text", "file", "reading"],
}
