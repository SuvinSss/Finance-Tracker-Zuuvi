from getpass import getpass

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from finance.registration import SignupForm, provision_account, try_send_verification


class Command(BaseCommand):
    help = "Create a pending test account and send an activation email even when signup is disabled."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--name", required=True)
        parser.add_argument("--email", required=True)
        parser.add_argument("--business", action="store_true")

    def handle(self, *args, **options):
        form = SignupForm({
            "username": options["username"],
            "name": options["name"],
            "email": options["email"],
            "dashboard": "both" if options["business"] else "personal",
            "password1": getpass("Password: "),
            "password2": getpass("Confirm password: "),
        })
        if not form.is_valid():
            raise CommandError(form.errors.as_text())
        try:
            profile, token = provision_account(form)
        except IntegrityError as exc:
            raise CommandError("Account could not be created. Check the username and email.") from exc
        if not try_send_verification(profile, token):
            raise CommandError("Account is pending. Correct delivery settings and use the resend page.")
        self.stdout.write(self.style.SUCCESS("Activation email submitted to the configured mail service."))
