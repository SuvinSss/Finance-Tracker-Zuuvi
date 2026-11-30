from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import IntegrityError, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from .models import Account, Category, PersonalCategory, Reminder, TrackerProfile, Transaction
from .ownership import finance_owner


User = get_user_model()
PASSWORD = "Strong_test_passphrase_123!"


@override_settings(TRACKER_PUBLIC_URL="https://tracker.example")
class RegistrationTests(TestCase):
    def register(self, username="alice", dashboard="personal", email="Alice@example.com"):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("signup"), {
                "name": "Alice", "email": email, "username": username, "dashboard": dashboard,
                "password1": PASSWORD, "password2": PASSWORD,
            })

    def link(self):
        return re.search(r"https://tracker.example(\S+)", mail.outbox[-1].body)[1]

    def test_disabled_and_operator_can_send(self):
        self.assertNotContains(self.client.get(reverse("login")), "Create account")
        self.assertEqual(self.register().status_code, 404)
        with patch("finance.management.commands.create_pending_tracker_account.getpass", return_value=PASSWORD):
            call_command("create_pending_tracker_account", username="operator_test", name="Test User",
                         email="operator@example.com")
        self.assertContains(self.client.post(self.link()), "Email verified")

    @override_settings(TRACKER_PUBLIC_SIGNUP=True)
    def test_activation_and_dashboard_selection(self):
        for username, dashboard in (("alice", "personal"), ("bob", "both")):
            response = self.register(username, dashboard, email=f"{username}@example.com")
            self.assertContains(response, "Check your email")
            user = User.objects.get(username=username)
            self.assertFalse(user.is_active)
            self.assertFalse(self.client.login(username=username, password=PASSWORD))
            activation = self.link()
            self.assertContains(self.client.get(activation), "Confirm email")
            self.assertContains(self.client.get(activation), "Confirm email")
            self.assertContains(self.client.post(activation), "Email verified")
            self.assertContains(self.client.post(activation), "Activation link unavailable")
            login = self.client.post(reverse("login"), {"username": username, "password": PASSWORD})
            self.assertRedirects(login, reverse("finance:personal_dashboard"))
            self.assertEqual(self.client.get(reverse("finance:dashboard")).status_code,
                             200 if dashboard == "both" else 404)
            with finance_owner(user.pk):
                self.assertTrue(PersonalCategory.objects.filter(name="Groceries").exists())
                self.assertEqual(Category.objects.exists(), dashboard == "both")
                self.assertFalse(Transaction.objects.exists())
            self.client.logout()

    @override_settings(TRACKER_PUBLIC_SIGNUP=True)
    def test_duplicate_and_resend_after_delivery_failure(self):
        with patch("finance.registration.send_verification", side_effect=OSError):
            original = self.register()
        duplicate = self.register("different", email="alice@EXAMPLE.com")
        self.assertEqual(original.content, duplicate.content)
        self.assertEqual(User.objects.count(), 1)
        for _ in range(4):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(reverse("resend_signup"), {"email": "Alice@example.com"})
        self.assertEqual(len(mail.outbox), 3)
        oldest = re.search(r"https://tracker.example(\S+)", mail.outbox[0].body)[1]
        self.assertContains(self.client.post(oldest), "Activation link unavailable")
        self.assertContains(self.client.post(self.link()), "Email verified")


class AccountPrivacyTests(TestCase):
    def setUp(self):
        from django.conf import settings

        self.enterContext(override_settings(STORAGES={
            **settings.STORAGES,
            "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        }))
        self.alice = User.objects.create_user("alice", password=PASSWORD)
        self.bob = User.objects.create_user("bob", password=PASSWORD)
        for user in (self.alice, self.bob):
            TrackerProfile.objects.create(user=user, business_enabled=True)
        self.first = self.make_records(self.alice)
        self.second = self.make_records(self.bob)

    def make_records(self, user):
        with finance_owner(user.pk):
            account = Account.objects.create(name="Cash", account_type=Account.CASH,
                                             opening_balance_date="2026-11-01")
            category = Category.objects.create(name=f"{user.username} Food", category_type=Category.EXPENSE)
            entry = Transaction.objects.create(
                account=account, category=category, entry_type=Transaction.DEBIT, amount=12,
                date="2026-11-30", description=f"{user.username} private expense",
                receipt=ContentFile(user.username.encode(), name="sample.pdf"),
            )
            Reminder.objects.create(title=f"{user.username} private reminder", due_date=date(2026, 11, 30))
            return entry

    def test_bidirectional_isolation(self):
        for user, own, foreign in ((self.alice, self.first, self.second), (self.bob, self.second, self.first)):
            self.client.force_login(user)
            for route in ("transaction_detail", "transaction_edit", "transaction_delete", "receipt_download"):
                self.assertEqual(self.client.get(reverse(f"finance:{route}", args=[foreign.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse("finance:transaction_delete", args=[foreign.pk])).status_code, 404)
            detail = self.client.get(reverse("finance:transaction_detail", args=[own.pk]))
            self.assertContains(detail, own.description)
            receipt = self.client.get(reverse("finance:receipt_download", args=[own.pk]))
            self.assertEqual(b"".join(receipt.streaming_content), user.username.encode())
            self.assertEqual(self.client.get("/media/" + own.receipt.name).status_code, 404)
            rows = self.client.get(reverse("finance:reports") + "?export=csv&range=custom&start=2026-11-01&end=2026-11-30")
            self.assertContains(rows, own.category.name)
            self.assertNotContains(rows, foreign.category.name)
            reminders = self.client.get(reverse("finance:reminder_list") + "?scope=business")
            self.assertContains(reminders, f"{user.username} private reminder")
            forged = self.client.post(reverse("finance:transaction_create"), {
                "date": "2026-11-30", "entry_type": Transaction.DEBIT, "amount": "12",
                "account": foreign.account_id, "category": foreign.category_id,
                "description": "forged expense",
            })
            self.assertEqual(forged.status_code, 200)
            self.assertIn("account", forged.context["form"].errors)
            self.assertIn("category", forged.context["form"].errors)
            with finance_owner(user.pk):
                self.assertEqual(Transaction.objects.count(), 1)

    def test_protected_return_checks(self):
        for target, result in (
            (reverse("finance:transaction_detail", args=[self.first.pk]), "finance:transaction_detail"),
            (reverse("finance:transaction_detail", args=[self.second.pk]), "finance:personal_dashboard"),
            ("https://example.org/", "finance:personal_dashboard"),
        ):
            self.client.logout()
            response = self.client.post(reverse("login"), {
                "username": self.alice.username, "password": PASSWORD, "next": target,
            })
            expected = target if result == "finance:transaction_detail" else reverse(result)
            self.assertEqual(response.url, expected)

    def test_personal_only_business_access_and_reminder_scope(self):
        TrackerProfile.objects.filter(user=self.alice).update(business_enabled=False)
        business = reverse("finance:dashboard")
        redirect = self.client.post(reverse("login"), {
            "username": self.alice.username, "password": PASSWORD, "next": business,
        })
        self.assertRedirects(redirect, reverse("finance:personal_dashboard"))
        self.assertEqual(self.client.get(business).status_code, 404)
        self.assertEqual(self.client.get(reverse("finance:receipt_download", args=[self.first.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("finance:reminder_list") + "?scope=business").status_code, 404)
        personal_create = reverse("finance:reminder_create") + "?scope=personal"
        data = {"title": "Personal due date", "due_date": "2026-11-30", "scope": Reminder.BUSINESS,
                "repeat": Reminder.REPEAT_NONE}
        self.assertEqual(self.client.post(personal_create, data).status_code, 404)
        data["scope"] = Reminder.PERSONAL
        self.assertEqual(self.client.post(personal_create, data).status_code, 302)
        self.assertEqual(self.client.post(reverse("finance:account_preferences")).status_code, 302)
        self.assertEqual(self.client.get(business).status_code, 200)


class ConcurrentSignupTests(TransactionTestCase):
    def test_normalized_email_allows_one_atomic_provision(self):
        from .registration import SignupForm, provision_account

        barrier = Barrier(2)

        def register(username, email):
            try:
                form = SignupForm({
                    "name": username, "email": email, "username": username,
                    "dashboard": "both", "password1": PASSWORD, "password2": PASSWORD,
                })
                self.assertTrue(form.is_valid(), form.errors)
                barrier.wait(timeout=10)
                try:
                    return provision_account(form)[0].pk
                except IntegrityError:
                    return None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(register, "alpha", "Same@example.com")
            second = executor.submit(register, "beta", "same@EXAMPLE.com")
            self.assertEqual(sum(item.result() is not None for item in (first, second)), 1)
        self.assertEqual(User.objects.count(), 1)
        profile = TrackerProfile.objects.get(normalized_email="same@example.com")
        self.assertTrue(profile.pending_verification)
        with finance_owner(profile.user_id):
            self.assertTrue(PersonalCategory.objects.exists())
            self.assertTrue(Category.objects.exists())
