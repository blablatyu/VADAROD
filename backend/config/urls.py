from django.urls import include, path

urlpatterns = [
    path("api/", include("banking.urls")),
    path("api/", include("payments.urls")),
    path("api/", include("agent.urls")),
]
