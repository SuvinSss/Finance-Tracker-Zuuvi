from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import TrackerProfile
from .verification import consume_token, issue_token, normalize_email, valid_token


class VerificationTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create(username="pending", is_active=False)
        self.profile = TrackerProfile.objects.create(
            user=user, pending_verification=True, normalized_email=normalize_email(" Pending@Example.com ")
        )

    def test_confirmation_lookup_does_not_consume_token(self):
        token = issue_token(self.profile)
        self.assertTrue(valid_token(self.profile.pk, token).exists())
        self.assertTrue(valid_token(self.profile.pk, token).exists())
        self.assertTrue(consume_token(self.profile.pk, token))
        self.assertFalse(consume_token(self.profile.pk, token))
        self.profile.user.refresh_from_db()
        self.assertTrue(self.profile.user.is_active)

    def test_rotated_and_expired_tokens_cannot_activate_account(self):
        previous = issue_token(self.profile)
        current = issue_token(self.profile)
        self.assertFalse(consume_token(self.profile.pk, previous))
        TrackerProfile.objects.filter(pk=self.profile.pk).update(
            verification_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertFalse(consume_token(self.profile.pk, current))
        self.profile.user.refresh_from_db()
        self.assertFalse(self.profile.user.is_active)
