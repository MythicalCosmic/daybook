"""Owner endpoints, mounted at `/api/v1/owner/companies/<int:company_id>/`."""

from django.urls import path

from apps.live.owner_api import LiveView

urlpatterns = [
    path("live/", LiveView.as_view(), name="live-day"),
]
