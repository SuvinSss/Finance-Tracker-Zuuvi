import logging
from datetime import timedelta
from functools import wraps
from smtplib import SMTPException
from time import sleep

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import F
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .management.commands.seed_defaults import seed_categories
from .models import RegistrationRateLimit, TrackerProfile
from .ownership import finance_owner
from .verification import consume_token, issue_token, normalize_email, token_digest, valid_token


logger = logging.getLogger(__name__)
User = get_user_model()


class SignupForm(UserCreationForm):
    name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)
    dashboard = forms.ChoiceField(
        choices=[("personal", "Personal only"), ("both", "Personal + Business")],
        initial="personal",
    )

    class Meta(UserCreationForm.Meta):
        fields = ("name", "email", "username", "dashboard")

    def clean_email(self):
        email = normalize_email(self.cleaned_data["email"])
        if len(email) > 254:
            raise forms.ValidationError("Enter a shorter email address.")
        return email


class ResendForm(forms.Form):
    email = forms.EmailField(max_length=254)


def retry_sqlite_contention(operation):
    @wraps(operation)
    def run(*args, **kwargs):
        for delay in (0.01, 0.02, 0.04, 0.08):
            try:
                return operation(*args, **kwargs)
            except OperationalError as error:
                if connection.vendor != "sqlite" or "locked" not in str(error):
                    raise
                sleep(delay)
        return operation(*args, **kwargs)
    return run


@retry_sqlite_contention
@transaction.atomic
def allow_attempt(request, action, email):
    window = timezone.now().replace(minute=0, second=0, microsecond=0)
    RegistrationRateLimit.objects.filter(window_start__lt=window - timedelta(days=1)).delete()
    allowed = True
    for kind, value, limit in (("client", request.META.get("REMOTE_ADDR", ""), 20), ("email", email, 3)):
        key = token_digest(f"{action}:{kind}:{value}")
        row, _ = RegistrationRateLimit.objects.get_or_create(key=key, window_start=window)
        incremented = RegistrationRateLimit.objects.filter(pk=row.pk, attempts__lt=limit).update(
            attempts=F("attempts") + 1
        )
        allowed = bool(incremented) and allowed
    return allowed


def send_verification(profile, token):
    if not settings.TRACKER_PUBLIC_URL:
        raise ValueError("Set TRACKER_PUBLIC_URL before sending verification email.")
    link = settings.TRACKER_PUBLIC_URL.rstrip("/") + reverse("verify_signup", args=[profile.pk, token])
    sent = send_mail(
        "Verify your Zuuvi Finance Tracker account",
        f"Open this link and confirm your email within 24 hours:\n\n{link}",
        settings.DEFAULT_FROM_EMAIL,
        [profile.normalized_email],
    )
    if sent != 1:
        raise OSError("The mailer did not accept the activation email.")


def try_send_verification(profile, token):
    try:
        send_verification(profile, token)
    except (OSError, SMTPException, ValueError):
        logger.warning("Could not deliver verification for tracker profile %s", profile.pk)
        return False
    return True


@retry_sqlite_contention
@transaction.atomic
def provision_account(form):
    data = form.cleaned_data
    user = form.save(commit=False)
    user.pk = None
    user._state.adding = True
    user.first_name = data["name"]
    user.email = data["email"]
    user.is_active = False
    user.save()
    profile = TrackerProfile.objects.create(
        user=user, normalized_email=data["email"], business_enabled=data["dashboard"] == "both",
        pending_verification=True,
    )
    with finance_owner(user.pk):
        seed_categories(business_enabled=profile.business_enabled)
    return profile, issue_token(profile)


def registration_page(request, title, form=None, message=None, button=None):
    response = render(request, "registration/account.html", {
        "title": title, "form": form, "message": message, "button": button,
    })
    response["Referrer-Policy"] = "no-referrer"
    return response


def confirmation(request):
    return registration_page(
        request, "Check your email",
        message="If an activation email can be sent, it will arrive shortly. You can request another link from sign-in.",
    )


@never_cache
@require_http_methods(["GET", "POST"])
def signup(request):
    if not settings.TRACKER_PUBLIC_SIGNUP:
        raise Http404
    form = SignupForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        email = normalize_email(request.POST.get("email", ""))[:254]
        if not allow_attempt(request, "signup", email):
            return confirmation(request)
        if TrackerProfile.objects.filter(normalized_email=email).exists():
            return confirmation(request)
        if form.is_valid():
            try:
                profile, token = provision_account(form)
            except IntegrityError:
                if not (TrackerProfile.objects.filter(normalized_email=email).exists()
                        or User.objects.filter(username=form.cleaned_data["username"]).exists()):
                    raise
            else:
                transaction.on_commit(lambda: try_send_verification(profile, token))
            return confirmation(request)
    return registration_page(request, "Create account", form, button="Create account")


@never_cache
@require_http_methods(["GET", "POST"])
def resend(request):
    form = ResendForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        email = normalize_email(form.cleaned_data["email"])
        if allow_attempt(request, "resend", email):
            profile = TrackerProfile.objects.filter(normalized_email=email, pending_verification=True, user__is_active=False).first()
            if profile and (token := issue_token(profile)):
                transaction.on_commit(lambda: try_send_verification(profile, token))
        return confirmation(request)
    return registration_page(request, "Resend activation email", form, button="Send activation email")


@never_cache
@require_http_methods(["GET", "POST"])
def verify(request, profile_id, token):
    if request.method == "POST" and consume_token(profile_id, token):
        return registration_page(request, "Email verified", message="Your account is ready. Sign in to continue.")
    if request.method == "GET" and valid_token(profile_id, token).exists():
        return registration_page(request, "Verify email", forms.Form(), button="Confirm email")
    return registration_page(request, "Activation link unavailable", message="Request a new activation email from sign-in.")


@login_required
@require_http_methods(["GET", "POST"])
def account_preferences(request):
    profile = getattr(request.user, "tracker_profile", None)
    if profile is None:
        raise Http404
    if request.method == "POST":
        with transaction.atomic():
            TrackerProfile.objects.filter(pk=profile.pk).update(business_enabled=True)
            seed_categories(business_enabled=True)
        return redirect("finance:personal_dashboard")
    return render(request, "finance/account_preferences.html", {"profile": profile})
