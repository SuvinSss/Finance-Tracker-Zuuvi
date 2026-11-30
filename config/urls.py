from django.contrib import admin
from django.urls import include, path

from finance import registration
from finance.views import OwnerLoginView, OwnerLogoutView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("signup/", registration.signup, name="signup"),
    path("activate/resend/", registration.resend, name="resend_signup"),
    path("activate/<int:profile_id>/<str:token>/", registration.verify, name="verify_signup"),
    path("login/", OwnerLoginView.as_view(), name="login"),
    path("logout/", OwnerLogoutView.as_view(), name="logout"),
    path("", include("finance.urls")),
]
