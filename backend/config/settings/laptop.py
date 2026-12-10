"""Ko‘z on one laptop (scripts/koz-laptop.sh): the development settings (DEBUG, the development
sign-in), plus WhiteNoise for the built dashboard and the static files, so gunicorn serves the
whole app on one address without the Vite dev server."""

from .dev import *

MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
    "apps.core.spa.SpaWhiteNoiseMiddleware",
)
# Static files straight from the apps (no collectstatic), and a rebuilt dashboard is seen at once.
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True
