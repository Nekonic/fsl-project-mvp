from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from training import urls as training

urlpatterns = [
    path("api/", include("users.urls")),
    path("api/", include("telemetry.urls")),
    path("api/", include(training.content_urls)),
    path("api/", include(training.defence_urls)),
    path("api/", include(training.attack_urls)),
    path("api/", include(training.round_urls)),
    path("", include(training.gate)),
    path("", include(training.site)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
]

handler400 = "cr.handler.bad_request"
handler403 = "cr.handler.denied"
handler404 = "cr.handler.not_found"
handler500 = "cr.handler.server_error"
