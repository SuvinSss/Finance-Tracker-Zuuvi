from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from finance.models import Category, CompanySettings, PersonalCategory, TrackerProfile
from finance.ownership import finance_owner


EXPENSE_CATEGORIES = [
    ("Salaries", "Staff salaries and wages"),
    ("Office Rent", "Office or shop rent"),
    ("Electricity", "Electricity bills"),
    ("Water", "Water charges"),
    ("Internet and Telephone", "Internet, mobile, and telephone"),
    ("Fuel", "Vehicle and generator fuel"),
    ("Vehicle Maintenance", "Servicing and vehicle repairs"),
    ("Packaging", "Packaging materials"),
    ("Marketing", "Advertising and promotions"),
    ("Website and Hosting", "Website, domain, and hosting"),
    ("Software Subscriptions", "SaaS and software tools"),
    ("Office Supplies", "Stationery and consumables"),
    ("Repairs and Maintenance", "General repairs"),
    ("Bank Charges", "Bank fees and charges"),
    ("Miscellaneous Expenses", "Other operating expenses"),
    ("Loan EMI", "Loan EMI payments (full EMI counted as expense)"),
]

INCOME_CATEGORIES = [
    ("Service Income", "Income from services"),
    ("Sales Income", "Income from sales"),
    ("Delivery Charges", "Delivery fees collected"),
    ("Commission Income", "Commission received"),
    ("Other Income", "Other business income"),
]

PERSONAL_EXPENSE_CATEGORIES = [
    "Food & Dining", "Groceries", "Fuel & Transport", "Rent", "Utilities & Bills", "Shopping",
    "Medical", "Entertainment", "Education", "Travel", "Family", "Miscellaneous",
]

PERSONAL_INCOME_CATEGORIES = ["Salary / Drawings", "Interest", "Gifts", "Other Income"]


def seed_categories(*, business_enabled):
    for names, category_type in (
        (PERSONAL_EXPENSE_CATEGORIES, Category.EXPENSE),
        (PERSONAL_INCOME_CATEGORIES, Category.INCOME),
    ):
        for name in names:
            PersonalCategory.objects.get_or_create(name=name, category_type=category_type)
    if business_enabled:
        CompanySettings.get_solo()
        for categories, category_type in ((EXPENSE_CATEGORIES, Category.EXPENSE), (INCOME_CATEGORIES, Category.INCOME)):
            for name, description in categories:
                Category.objects.get_or_create(
                    name=name, category_type=category_type, defaults={"description": description}
                )


class Command(BaseCommand):
    help = "Seed starter categories for an explicitly named account."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options["username"], is_active=True).first()
        if user is None:
            raise CommandError("Supply the username of an existing active account.")
        profile, _ = TrackerProfile.objects.get_or_create(
            user=user, defaults={"normalized_email": user.email.strip().casefold() or None,
                                 "business_enabled": user.is_superuser},
        )
        with finance_owner(user.pk):
            seed_categories(business_enabled=profile.business_enabled)
        self.stdout.write(self.style.SUCCESS("Starter categories are ready."))
