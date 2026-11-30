import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import TrackerProfile


def normalize_email(email):
    return email.strip().casefold()


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(profile):
    token = secrets.token_urlsafe(32)
    updated = TrackerProfile.objects.filter(
        pk=profile.pk, pending_verification=True, user__is_active=False,
    ).update(
        verification_digest=token_digest(token),
        verification_expires_at=timezone.now() + timedelta(hours=24),
    )
    return token if updated else None


def valid_token(profile_id, token):
    return TrackerProfile.objects.filter(
        pk=profile_id,
        pending_verification=True,
        user__is_active=False,
        verification_digest=token_digest(token),
        verification_expires_at__gt=timezone.now(),
    )


@transaction.atomic
def consume_token(profile_id, token):
    updated = valid_token(profile_id, token).update(
        pending_verification=False, verification_digest="", verification_expires_at=None,
    )
    if not updated:
        return False
    get_user_model().objects.filter(tracker_profile__pk=profile_id).update(is_active=True)
    return True
