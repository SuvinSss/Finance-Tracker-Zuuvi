from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import (
    Account,
    Budget,
    Category,
    CompanySettings,
    CreditCard,
    CreditCardEntry,
    Loan,
    PersonalCategory,
    PersonalDebt,
    PersonalDebtPayment,
    PersonalTransaction,
    Reminder,
    Transaction,
)
from .services import (
    CARD_NO_DUES,
    LIMIT_NEAR,
    LIMIT_OK,
    LIMIT_OVER,
    DEBT_OPEN,
    DEBT_SETTLED,
    EMI_DUE,
    EMI_OVERDUE,
    EMI_PAID,
    EMI_UPCOMING,
    INSTALLMENT_PARTLY_PAID,
    STATUS_FULL,
    STATUS_NEAR,
    STATUS_OVER,
    STATUS_UNBUDGETED,
    STATUS_WITHIN,
    account_balance,
    budget_vs_actual,
    card_balance,
    card_ledger,
    card_status,
    card_summary,
    create_transfer,
    dashboard_summary,
    debt_status,
    debt_summary,
    ensure_emi_category,
    expenses_by_category,
    income_expense_totals,
    loan_status,
    personal_by_category,
    personal_totals,
    record_emi_payment,
    upcoming_reminders,
)


class FinanceBaseTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="test-pass-123")
        from .models import TrackerProfile
        from .ownership import finance_owner

        TrackerProfile.objects.create(user=self.user, business_enabled=True)
        self.enterContext(finance_owner(self.user.pk))
        self.expense_fuel = Category.objects.create(name="Fuel", category_type=Category.EXPENSE)
        self.expense_salary = Category.objects.create(name="Salaries", category_type=Category.EXPENSE)
        self.expense_rent = Category.objects.create(name="Office Rent", category_type=Category.EXPENSE)
        self.income_sales = Category.objects.create(name="Sales Income", category_type=Category.INCOME)
        self.sbi = Account.objects.create(
            name="SBI Current Account",
            account_type=Account.BANK,
            bank_name="SBI",
            opening_balance=Decimal("100000.00"),
            opening_balance_date=date(2026, 10, 1),
        )
        self.hdfc = Account.objects.create(
            name="HDFC Current Account",
            account_type=Account.BANK,
            bank_name="HDFC",
            opening_balance=Decimal("50000.00"),
            opening_balance_date=date(2026, 10, 1),
        )
        self.cash = Account.objects.create(
            name="Cash",
            account_type=Account.CASH,
            opening_balance=Decimal("0.00"),
            opening_balance_date=date(2026, 10, 1),
        )

    def login(self):
        self.client.login(username="owner", password="test-pass-123")

    def add_txn(self, **kwargs):
        defaults = {
            "date": date(2026, 10, 7),
            "entry_type": Transaction.DEBIT,
            "amount": Decimal("2500.00"),
            "category": self.expense_fuel,
            "account": self.sbi,
            "description": "Delivery vehicle fuel",
            "kind": Transaction.KIND_OPERATING,
        }
        defaults.update(kwargs)
        txn = Transaction(**defaults)
        txn.full_clean()
        txn.save()
        return txn


class AuthTests(FinanceBaseTestCase):
    def test_login_success_and_failure(self):
        response = self.client.post(reverse("login"), {"username": "owner", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "valid username and password")

        response = self.client.post(reverse("login"), {"username": "owner", "password": "test-pass-123"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("finance:personal_dashboard"))

    def test_protected_pages_require_login(self):
        for name in [
            "finance:dashboard",
            "finance:transaction_list",
            "finance:budget_list",
            "finance:account_list",
            "finance:category_list",
            "finance:reports",
            "finance:settings",
        ]:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login/", response.url)


class BudgetTests(FinanceBaseTestCase):
    def test_create_and_edit_budget(self):
        self.login()
        response = self.client.post(
            reverse("finance:budget_create"),
            {
                "year": 2026,
                "month": 10,
                "category": self.expense_fuel.pk,
                "amount": "25000.00",
                "notes": "October fuel",
            },
        )
        self.assertEqual(response.status_code, 302)
        budget = Budget.objects.get()
        self.assertEqual(budget.amount, Decimal("25000.00"))

        response = self.client.post(
            reverse("finance:budget_edit", args=[budget.pk]),
            {
                "year": 2026,
                "month": 10,
                "category": self.expense_fuel.pk,
                "amount": "27000.00",
                "notes": "Revised",
            },
        )
        self.assertEqual(response.status_code, 302)
        budget.refresh_from_db()
        self.assertEqual(budget.amount, Decimal("27000.00"))

    def test_duplicate_category_month_budget_rejected(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("25000"))
        self.login()
        response = self.client.post(
            reverse("finance:budget_create"),
            {
                "year": 2026,
                "month": 10,
                "category": self.expense_fuel.pk,
                "amount": "1000.00",
                "notes": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Budget.objects.count(), 1)
        self.assertContains(response, "already exists")


class TransactionAndBudgetCalcTests(FinanceBaseTestCase):
    def test_debit_and_credit_transactions(self):
        debit = self.add_txn()
        credit = self.add_txn(
            entry_type=Transaction.CREDIT,
            amount=Decimal("15000.00"),
            category=self.income_sales,
            account=self.hdfc,
            description="Customer payment",
        )
        self.assertEqual(debit.entry_type, Transaction.DEBIT)
        self.assertEqual(credit.entry_type, Transaction.CREDIT)
        totals = income_expense_totals(2026, 10)
        self.assertEqual(totals["income"], Decimal("15000.00"))
        self.assertEqual(totals["expenses"], Decimal("2500.00"))
        self.assertEqual(totals["net_cash_flow"], Decimal("12500.00"))

    def test_zero_or_negative_amount_rejected(self):
        txn = Transaction(
            date=date(2026, 10, 7),
            entry_type=Transaction.DEBIT,
            amount=Decimal("0.00"),
            category=self.expense_fuel,
            account=self.sbi,
            description="Invalid",
        )
        with self.assertRaises(ValidationError):
            txn.full_clean()

    def test_budget_remaining_and_statuses(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_salary, amount=Decimal("80000"))
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("25000"))
        Budget.objects.create(year=2026, month=10, category=self.expense_rent, amount=Decimal("20000"))
        marketing = Category.objects.create(name="Marketing", category_type=Category.EXPENSE)
        Budget.objects.create(year=2026, month=10, category=marketing, amount=Decimal("15000"))
        unbudgeted = Category.objects.create(name="Packaging", category_type=Category.EXPENSE)

        self.add_txn(category=self.expense_salary, amount=Decimal("75000"), description="Salary")
        self.add_txn(category=self.expense_fuel, amount=Decimal("27500"), description="Fuel")
        self.add_txn(category=self.expense_rent, amount=Decimal("20000"), description="Rent")
        self.add_txn(category=marketing, amount=Decimal("8000"), description="Ads")
        self.add_txn(category=unbudgeted, amount=Decimal("1200"), description="Boxes")

        CompanySettings.get_solo()
        bva = budget_vs_actual(2026, 10, threshold=90)
        by_name = {row["category"]: row for row in bva["rows"]}
        self.assertEqual(by_name["Salaries"]["status"], STATUS_NEAR)
        self.assertEqual(by_name["Salaries"]["remaining"], Decimal("5000.00"))
        self.assertEqual(by_name["Fuel"]["status"], STATUS_OVER)
        self.assertEqual(by_name["Fuel"]["remaining"], Decimal("-2500.00"))
        self.assertEqual(by_name["Office Rent"]["status"], STATUS_FULL)
        self.assertEqual(by_name["Marketing"]["status"], STATUS_WITHIN)
        self.assertEqual(bva["unbudgeted"][0]["status"], STATUS_UNBUDGETED)
        self.assertEqual(bva["unbudgeted"][0]["actual"], Decimal("1200.00"))

    def test_month_filtering(self):
        self.add_txn(date=date(2026, 10, 5), amount=Decimal("1000"))
        self.add_txn(date=date(2026, 11, 5), amount=Decimal("4000"))
        self.assertEqual(income_expense_totals(2026, 10)["expenses"], Decimal("1000.00"))
        self.assertEqual(income_expense_totals(2026, 11)["expenses"], Decimal("4000.00"))


class AccountAndTransferTests(FinanceBaseTestCase):
    def test_account_balance_formula_and_opening_date(self):
        self.add_txn(amount=Decimal("2500"))
        self.add_txn(
            entry_type=Transaction.CREDIT,
            amount=Decimal("15000"),
            category=self.income_sales,
            description="Sale",
        )
        self.add_txn(
            date=date(2026, 9, 20),
            amount=Decimal("9999"),
            description="Before opening date",
        )
        self.assertEqual(account_balance(self.sbi), Decimal("112500.00"))

    def test_internal_transfer_moves_money_without_affecting_pnl(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("25000"))
        create_transfer(
            date=date(2026, 10, 8),
            amount=Decimal("10000"),
            source=self.sbi,
            destination=self.hdfc,
            description="Move to HDFC",
        )
        self.assertEqual(account_balance(self.sbi), Decimal("90000.00"))
        self.assertEqual(account_balance(self.hdfc), Decimal("60000.00"))
        totals = income_expense_totals(2026, 10)
        self.assertEqual(totals["income"], Decimal("0.00"))
        self.assertEqual(totals["expenses"], Decimal("0.00"))
        bva = budget_vs_actual(2026, 10)
        self.assertEqual(bva["total_actual"], Decimal("0.00"))
        self.assertEqual(Transaction.objects.filter(kind=Transaction.KIND_TRANSFER).count(), 2)

    def test_transfer_same_account_rejected(self):
        with self.assertRaises(ValueError):
            create_transfer(
                date=date(2026, 10, 8),
                amount=Decimal("100"),
                source=self.sbi,
                destination=self.sbi,
                description="Invalid",
            )

    def test_edit_and_delete_transaction_recalculates(self):
        txn = self.add_txn(amount=Decimal("2500"))
        self.assertEqual(account_balance(self.sbi), Decimal("97500.00"))
        txn.amount = Decimal("5000")
        txn.full_clean()
        txn.save()
        self.assertEqual(account_balance(self.sbi), Decimal("95000.00"))
        txn.delete()
        self.assertEqual(account_balance(self.sbi), Decimal("100000.00"))


class CategoryValidationTests(FinanceBaseTestCase):
    def test_income_category_cannot_be_used_for_debit(self):
        txn = Transaction(
            date=date(2026, 10, 7),
            entry_type=Transaction.DEBIT,
            amount=Decimal("100"),
            category=self.income_sales,
            account=self.sbi,
            description="Wrong type",
        )
        with self.assertRaises(ValidationError):
            txn.full_clean()

    def test_expense_category_cannot_be_used_for_credit(self):
        txn = Transaction(
            date=date(2026, 10, 7),
            entry_type=Transaction.CREDIT,
            amount=Decimal("100"),
            category=self.expense_fuel,
            account=self.sbi,
            description="Wrong type",
        )
        with self.assertRaises(ValidationError):
            txn.full_clean()

    def test_referenced_category_is_deactivated_not_deleted(self):
        self.login()
        self.add_txn()
        response = self.client.post(reverse("finance:category_delete", args=[self.expense_fuel.pk]))
        self.assertEqual(response.status_code, 302)
        self.expense_fuel.refresh_from_db()
        self.assertFalse(self.expense_fuel.is_active)
        self.assertTrue(Category.objects.filter(pk=self.expense_fuel.pk).exists())


class CategoryAndAccountTests(FinanceBaseTestCase):
    def category_data(self, **overrides):
        data = {"name": "Packaging", "category_type": Category.EXPENSE, "description": "", "is_active": "on"}
        data.update(overrides)
        return data

    def test_create_category_and_duplicate_rules(self):
        self.login()
        response = self.client.post(reverse("finance:category_create"), self.category_data())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Category.objects.filter(name="Packaging", category_type=Category.EXPENSE).exists())

        response = self.client.post(reverse("finance:category_create"), self.category_data())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Category.objects.filter(name="Packaging").count(), 1)

        response = self.client.post(
            reverse("finance:category_create"), self.category_data(category_type=Category.INCOME)
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Category.objects.filter(name="Packaging").count(), 2)

    def test_type_change_blocked_when_category_in_use(self):
        self.login()
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("5000"))
        response = self.client.post(
            reverse("finance:category_edit", args=[self.expense_fuel.pk]),
            self.category_data(name="Fuel", category_type=Category.INCOME),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "type can&#x27;t be changed")
        self.expense_fuel.refresh_from_db()
        self.assertEqual(self.expense_fuel.category_type, Category.EXPENSE)

        response = self.client.post(
            reverse("finance:category_edit", args=[self.expense_rent.pk]),
            self.category_data(name="Office Rent", category_type=Category.INCOME),
        )
        self.assertEqual(response.status_code, 302)
        self.expense_rent.refresh_from_db()
        self.assertEqual(self.expense_rent.category_type, Category.INCOME)

    def test_category_with_only_budget_is_deactivated_not_deleted(self):
        self.login()
        Budget.objects.create(year=2026, month=10, category=self.expense_salary, amount=Decimal("5000"))
        response = self.client.post(reverse("finance:category_delete", args=[self.expense_salary.pk]))
        self.assertEqual(response.status_code, 302)
        self.expense_salary.refresh_from_db()
        self.assertFalse(self.expense_salary.is_active)

    def test_unused_category_is_deleted(self):
        self.login()
        response = self.client.post(reverse("finance:category_delete", args=[self.expense_rent.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Category.objects.filter(pk=self.expense_rent.pk).exists())

    def test_create_account_shows_opening_balance(self):
        self.login()
        response = self.client.post(
            reverse("finance:account_create"),
            {
                "name": "Petty Cash",
                "account_type": Account.PETTY_CASH,
                "bank_name": "",
                "account_number": "",
                "opening_balance": "2500.00",
                "opening_balance_date": "2026-10-01",
                "notes": "",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        account = Account.objects.get(name="Petty Cash")
        self.assertEqual(account_balance(account), Decimal("2500.00"))
        response = self.client.get(reverse("finance:account_list"))
        self.assertContains(response, "Petty Cash")
        self.assertContains(response, "₹2,500.00")

    def test_account_with_transactions_is_deactivated_unused_is_deleted(self):
        self.login()
        self.add_txn(account=self.sbi)
        self.client.post(reverse("finance:account_delete", args=[self.sbi.pk]))
        self.sbi.refresh_from_db()
        self.assertFalse(self.sbi.is_active)

        self.client.post(reverse("finance:account_delete", args=[self.cash.pk]))
        self.assertFalse(Account.objects.filter(pk=self.cash.pk).exists())

    def test_logout_ends_session(self):
        self.login()
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        response = self.client.get(reverse("finance:dashboard"))
        self.assertEqual(response.status_code, 302)


class LoanTests(FinanceBaseTestCase):
    def setUp(self):
        super().setUp()
        self.loan = Loan.objects.create(
            name="Delivery van loan",
            lender="SBI",
            loan_amount=Decimal("500000"),
            emi_amount=Decimal("12000"),
            emi_day=5,
            first_emi_month=date(2026, 9, 1),
            tenure_months=24,
            repayment_account=self.sbi,
        )

    def pay(self, emi_month, **kwargs):
        defaults = {
            "loan": self.loan,
            "emi_month": emi_month,
            "date": emi_month.replace(day=5),
            "amount": Decimal("12000"),
            "account": self.sbi,
        }
        defaults.update(kwargs)
        return record_emi_payment(**defaults)

    def test_create_loan_via_view(self):
        self.login()
        response = self.client.post(
            reverse("finance:loan_create"),
            {
                "name": "Office loan",
                "lender": "HDFC",
                "loan_amount": "100000",
                "emi_amount": "5000",
                "emi_day": "10",
                "first_emi_month": "2026-10",
                "tenure_months": "20",
                "repayment_account": self.hdfc.pk,
                "notes": "",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        loan = Loan.objects.get(name="Office loan")
        self.assertEqual(loan.first_emi_month, date(2026, 10, 1))
        self.assertEqual(loan_status(loan, date(2026, 10, 1))["remaining_payable"], Decimal("100000.00"))

    def test_emi_payment_counts_as_expense_and_reduces_balance(self):
        Budget.objects.create(year=2026, month=10, category=ensure_emi_category(), amount=Decimal("12000"))
        self.pay(date(2026, 10, 1))
        self.assertEqual(account_balance(self.sbi), Decimal("88000.00"))
        self.assertEqual(income_expense_totals(2026, 10)["expenses"], Decimal("12000.00"))
        row = budget_vs_actual(2026, 10)["rows"][0]
        self.assertEqual(row["category"], "Loan EMI")
        self.assertEqual(row["status"], STATUS_FULL)

    def test_pay_via_view_and_duplicate_month_rejected(self):
        self.login()
        data = {"emi_month": "2026-10-01", "date": "2026-10-05", "amount": "12000", "account": self.sbi.pk}
        response = self.client.post(reverse("finance:emi_pay", args=[self.loan.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.loan.emi_payments.count(), 1)

        response = self.client.post(reverse("finance:emi_pay", args=[self.loan.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.loan.emi_payments.count(), 1)

        with self.assertRaises(ValidationError):
            self.pay(date(2026, 10, 1))

    def test_month_outside_tenure_rejected(self):
        self.login()
        response = self.client.post(
            reverse("finance:emi_pay", args=[self.loan.pk]),
            {"emi_month": "2026-08-01", "date": "2026-08-05", "amount": "12000", "account": self.sbi.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.loan.emi_payments.exists())

    def test_status_overdue_and_due(self):
        today = date(2026, 10, 10)
        status = loan_status(self.loan, today)
        self.assertEqual(status["paid_count"], 0)
        self.assertEqual([row["emi_month"] for row in status["overdue"]], [date(2026, 9, 1), date(2026, 10, 1)])
        self.assertEqual(status["remaining_payable"], Decimal("288000.00"))

        self.pay(date(2026, 9, 1))
        status = loan_status(self.loan, today)
        self.assertEqual(status["paid_count"], 1)
        self.assertEqual(status["remaining_payable"], Decimal("276000.00"))
        self.assertEqual(status["next_due"]["emi_month"], date(2026, 10, 1))
        self.assertEqual(len(status["overdue"]), 1)

        status = loan_status(self.loan, date(2026, 10, 3))
        self.assertEqual(status["overdue"], [])
        self.assertEqual(status["next_due"]["state"], EMI_DUE)

    def test_deleting_emi_transaction_reopens_month(self):
        txn = self.pay(date(2026, 9, 1))
        txn.delete()
        self.assertEqual(account_balance(self.sbi), Decimal("100000.00"))
        self.assertEqual(loan_status(self.loan, date(2026, 10, 10))["paid_count"], 0)

    def test_loan_with_payments_is_closed_not_deleted(self):
        self.login()
        self.pay(date(2026, 9, 1))
        self.client.post(reverse("finance:loan_delete", args=[self.loan.pk]))
        self.loan.refresh_from_db()
        self.assertFalse(self.loan.is_active)

        other = Loan.objects.create(
            name="Unused", lender="X", loan_amount=1, emi_amount=1, emi_day=1,
            first_emi_month=date(2026, 10, 1), tenure_months=1, repayment_account=self.hdfc,
        )
        self.client.post(reverse("finance:loan_delete", args=[other.pk]))
        self.assertFalse(Loan.objects.filter(pk=other.pk).exists())

    def test_dashboard_shows_emi_reminders_and_empty_state(self):
        self.login()
        response = self.client.get(reverse("finance:dashboard") + "?year=2026&month=10")
        self.assertContains(response, "EMI reminders")
        self.assertContains(response, "Delivery van loan")
        self.loan.delete()
        response = self.client.get(reverse("finance:dashboard"))
        self.assertContains(response, "No loans yet.")
        self.assertContains(self.client.get(reverse("finance:loan_list")), "No loans yet.")


class ReportConsistencyTests(FinanceBaseTestCase):
    def test_reports_match_underlying_transactions_and_dashboard(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("25000"))
        self.add_txn(amount=Decimal("2500"))
        self.add_txn(
            entry_type=Transaction.CREDIT,
            amount=Decimal("15000"),
            category=self.income_sales,
            description="Sale",
        )
        create_transfer(
            date=date(2026, 10, 8),
            amount=Decimal("10000"),
            source=self.sbi,
            destination=self.hdfc,
            description="Internal",
        )
        dash = dashboard_summary(2026, 10)
        ie = income_expense_totals(2026, 10)
        bva = budget_vs_actual(2026, 10)
        self.assertEqual(dash["total_income"], ie["income"])
        self.assertEqual(dash["total_expenses"], ie["expenses"])
        self.assertEqual(dash["net_cash_flow"], ie["net_cash_flow"])
        self.assertEqual(dash["total_expense_budget"], bva["total_budget"])
        self.assertEqual(dash["actual_expenses"], Decimal("2500.00"))
        self.assertEqual(expenses_by_category(2026, 10)[0]["actual"], Decimal("2500.00"))
        self.assertEqual(ie["income"], Decimal("15000.00"))

        self.login()
        self.client.get(reverse("finance:dashboard") + "?year=2026&month=10")
        response = self.client.get(reverse("finance:reports") + "?year=2026&month=10")
        self.assertContains(response, "₹15,000.00")
        self.assertContains(response, "₹2,500.00")
        csv_response = self.client.get(reverse("finance:reports") + "?year=2026&month=10&export=csv&report=income")
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn(b"15000", csv_response.content)


class PersonalTests(FinanceBaseTestCase):
    def setUp(self):
        super().setUp()
        self.p_food, _ = PersonalCategory.objects.get_or_create(name="Food & Dining", category_type=Category.EXPENSE)
        self.p_medical, _ = PersonalCategory.objects.get_or_create(name="Medical", category_type=Category.EXPENSE)
        self.p_salary, _ = PersonalCategory.objects.get_or_create(
            name="Salary / Drawings", category_type=Category.INCOME
        )

    def add_personal(self, **kwargs):
        defaults = {
            "date": date(2026, 10, 7),
            "entry_type": Transaction.DEBIT,
            "amount": Decimal("500.00"),
            "category": self.p_food,
            "payment_mode": PersonalTransaction.UPI,
            "description": "Dinner",
        }
        defaults.update(kwargs)
        txn = PersonalTransaction(**defaults)
        txn.full_clean()
        txn.save()
        return txn

    def test_default_categories_seeded_for_account(self):
        from .management.commands.seed_defaults import seed_categories

        seed_categories(business_enabled=False)
        self.assertTrue(PersonalCategory.objects.filter(name="Groceries", category_type=Category.EXPENSE).exists())

    def test_category_must_match_entry_type(self):
        with self.assertRaises(ValidationError):
            self.add_personal(category=self.p_salary)
        with self.assertRaises(ValidationError):
            self.add_personal(entry_type=Transaction.CREDIT, category=self.p_food)
        with self.assertRaises(ValidationError):
            self.add_personal(amount=Decimal("0"))

    def test_totals_and_by_category(self):
        self.add_personal(amount=Decimal("500"))
        self.add_personal(amount=Decimal("1500"), category=self.p_medical)
        self.add_personal(entry_type=Transaction.CREDIT, amount=Decimal("40000"), category=self.p_salary)
        self.add_personal(amount=Decimal("999"), date=date(2026, 9, 30))
        totals = personal_totals(2026, 10)
        self.assertEqual(totals["income"], Decimal("40000.00"))
        self.assertEqual(totals["expenses"], Decimal("2000.00"))
        self.assertEqual(totals["net"], Decimal("38000.00"))
        rows = personal_by_category(2026, 10)
        self.assertEqual([r["category"] for r in rows], ["Medical", "Food & Dining"])
        self.assertEqual(rows[0]["share"], Decimal("75.0"))

    def test_personal_entries_do_not_touch_company_figures(self):
        self.add_txn(amount=Decimal("2500"))
        before = (income_expense_totals(2026, 10), account_balance(self.sbi), budget_vs_actual(2026, 10)["total_actual"])
        self.add_personal(amount=Decimal("5000"))
        self.add_personal(entry_type=Transaction.CREDIT, amount=Decimal("40000"), category=self.p_salary)
        after = (income_expense_totals(2026, 10), account_balance(self.sbi), budget_vs_actual(2026, 10)["total_actual"])
        self.assertEqual(before, after)

    def test_views_require_login(self):
        response = self.client.get(reverse("finance:personal_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_crud_views(self):
        self.login()
        self.client.get(reverse("finance:dashboard") + "?year=2026&month=10")
        response = self.client.post(
            reverse("finance:personal_transaction_create"),
            {
                "date": "2026-10-10",
                "entry_type": Transaction.DEBIT,
                "amount": "750",
                "category": self.p_food.pk,
                "payment_mode": PersonalTransaction.CASH,
                "description": "Groceries run",
            },
        )
        self.assertRedirects(response, reverse("finance:personal_transaction_list"))
        txn = PersonalTransaction.objects.get(description="Groceries run")

        bad = self.client.post(
            reverse("finance:personal_transaction_create"),
            {
                "date": "2026-10-10",
                "entry_type": Transaction.CREDIT,
                "amount": "750",
                "category": self.p_food.pk,
                "payment_mode": PersonalTransaction.CASH,
                "description": "Wrong",
            },
        )
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(PersonalTransaction.objects.filter(description="Wrong").exists())

        dash = self.client.get(reverse("finance:personal_dashboard"))
        self.assertContains(dash, "₹750.00")
        listing = self.client.get(reverse("finance:personal_transaction_list"))
        self.assertContains(listing, "Groceries run")
        csv_response = self.client.get(reverse("finance:personal_transaction_list") + "?export=csv")
        self.assertIn(b"Groceries run", csv_response.content)

        self.client.post(
            reverse("finance:personal_transaction_edit", args=[txn.pk]),
            {
                "date": "2026-10-10",
                "entry_type": Transaction.DEBIT,
                "amount": "800",
                "category": self.p_food.pk,
                "payment_mode": PersonalTransaction.CARD,
                "description": "Groceries run",
            },
        )
        txn.refresh_from_db()
        self.assertEqual(txn.amount, Decimal("800.00"))

        self.client.post(reverse("finance:personal_category_delete", args=[self.p_food.pk]))
        self.p_food.refresh_from_db()
        self.assertFalse(self.p_food.is_active)

        self.client.post(reverse("finance:personal_transaction_delete", args=[txn.pk]))
        self.assertFalse(PersonalTransaction.objects.filter(pk=txn.pk).exists())

        self.client.post(reverse("finance:personal_category_delete", args=[self.p_medical.pk]))
        self.assertFalse(PersonalCategory.objects.filter(pk=self.p_medical.pk).exists())

        for name in ["personal_category_list", "personal_category_create", "personal_transaction_create"]:
            self.assertEqual(self.client.get(reverse(f"finance:{name}")).status_code, 200)


class PersonalDebtTests(FinanceBaseTestCase):
    TODAY = date(2026, 11, 3)

    def setUp(self):
        super().setUp()
        self.login()

    def make_debt(self, **kwargs):
        defaults = {
            "direction": PersonalDebt.LENT,
            "counterparty": "Ravi",
            "amount": Decimal("10000.00"),
            "start_date": date(2026, 8, 1),
        }
        defaults.update(kwargs)
        debt = PersonalDebt(**defaults)
        debt.full_clean()
        debt.save()
        return debt

    def pay(self, debt, amount, when=date(2026, 10, 1)):
        return PersonalDebtPayment.objects.create(debt=debt, amount=Decimal(amount), date=when)

    def make_emi_debt(self, **kwargs):
        defaults = {
            "amount": Decimal("12000.00"),
            "has_emi_plan": True,
            "installment_amount": Decimal("2000.00"),
            "installment_day": 5,
            "first_installment_month": date(2026, 9, 15),
            "tenure_months": 6,
        }
        defaults.update(kwargs)
        return self.make_debt(**defaults)

    def test_partial_payments_reduce_outstanding_both_directions(self):
        lent = self.make_debt()
        borrowed = self.make_debt(direction=PersonalDebt.BORROWED, counterparty="HDFC", amount=Decimal("4000"))
        self.pay(lent, "2500")
        self.pay(lent, "1500")
        self.pay(borrowed, "1000")
        status = debt_status(lent, self.TODAY)
        self.assertEqual(status["total_paid"], Decimal("4000.00"))
        self.assertEqual(status["outstanding"], Decimal("6000.00"))
        self.assertEqual(status["state"], DEBT_OPEN)
        summary = debt_summary(self.TODAY)
        self.assertEqual(summary["receivable"], Decimal("6000.00"))
        self.assertEqual(summary["payable"], Decimal("3000.00"))

        self.pay(borrowed, "3000")
        self.assertEqual(debt_status(borrowed, self.TODAY)["state"], DEBT_SETTLED)
        self.assertEqual(debt_summary(self.TODAY)["payable"], Decimal("0.00"))

    def test_emi_schedule_allocates_payments_oldest_first(self):
        debt = self.make_emi_debt()
        self.assertEqual(debt.first_installment_month, date(2026, 9, 1))
        self.pay(debt, "3000")
        status = debt_status(debt, self.TODAY)
        states = [row["state"] for row in status["schedule"]]
        # Sep paid, Oct partly paid (and overdue), Nov due this month, rest upcoming.
        self.assertEqual(states, [EMI_PAID, INSTALLMENT_PARTLY_PAID, EMI_DUE, EMI_UPCOMING, EMI_UPCOMING, EMI_UPCOMING])
        self.assertTrue(status["schedule"][1]["overdue"])
        self.assertEqual(status["state"], EMI_OVERDUE)
        self.assertEqual(status["overdue_amount"], Decimal("1000.00"))
        self.assertEqual(status["outstanding"], Decimal("9000.00"))
        self.assertEqual(status["next_due_date"], date(2026, 10, 5))
        self.assertEqual(status["next_amount"], Decimal("1000.00"))

        # A lump sum covers several months.
        self.pay(debt, "5000")
        status = debt_status(debt, self.TODAY)
        self.assertEqual(status["paid_installments"], 4)
        self.assertEqual(status["state"], DEBT_OPEN)

    def test_total_due_uses_installments(self):
        debt = self.make_emi_debt(amount=Decimal("11000.00"))
        self.assertEqual(debt_status(debt, self.TODAY)["total_due"], Decimal("12000.00"))

    def test_one_time_due_date_overdue(self):
        debt = self.make_debt(due_date=date(2026, 10, 31))
        status = debt_status(debt, self.TODAY)
        self.assertEqual(status["state"], EMI_OVERDUE)
        self.assertEqual(status["overdue_amount"], Decimal("10000.00"))
        self.pay(debt, "10000")
        self.assertEqual(debt_status(debt, self.TODAY)["state"], DEBT_SETTLED)

    def test_emi_fields_required_when_plan_enabled(self):
        with self.assertRaises(ValidationError):
            self.make_debt(has_emi_plan=True)
        response = self.client.post(
            reverse("finance:personal_lent_create"),
            {
                "counterparty": "Ravi",
                "counterparty_type": PersonalDebt.PERSON,
                "amount": "5000",
                "start_date": "2026-10-01",
                "payment_mode": PersonalTransaction.UPI,
                "has_emi_plan": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PersonalDebt.objects.exists())

    def test_create_with_emi_plan_and_record_payment_via_views(self):
        response = self.client.post(
            reverse("finance:personal_lent_create"),
            {
                "counterparty": "Ravi",
                "counterparty_type": PersonalDebt.PERSON,
                "amount": "6000",
                "start_date": "2026-10-01",
                "payment_mode": PersonalTransaction.UPI,
                "has_emi_plan": "on",
                "installment_amount": "1000",
                "installment_day": "10",
                "first_installment_month": "2026-11",
                "tenure_months": "6",
            },
        )
        debt = PersonalDebt.objects.get()
        self.assertRedirects(response, reverse("finance:personal_debt_detail", args=[debt.pk]))
        self.assertEqual(debt.first_installment_month, date(2026, 11, 1))

        self.client.post(
            reverse("finance:personal_debt_payment_create", args=[debt.pk]),
            {"date": "2026-11-10", "amount": "1000", "payment_mode": PersonalTransaction.CASH},
        )
        payment = debt.payments.get()
        self.assertEqual(debt_status(debt)["total_paid"], Decimal("1000.00"))

        self.client.post(reverse("finance:personal_debt_payment_delete", args=[payment.pk]))
        self.assertEqual(debt_status(debt)["outstanding"], Decimal("6000.00"))

    def test_pages_render_and_personal_totals_untouched(self):
        debt = self.make_emi_debt()
        self.pay(debt, "3000")
        self.make_debt(direction=PersonalDebt.BORROWED, counterparty="SBI", counterparty_type=PersonalDebt.BANK)
        for name, args in [
            ("personal_lent_list", []),
            ("personal_borrowed_list", []),
            ("personal_lent_create", []),
            ("personal_borrowed_create", []),
            ("personal_debt_detail", [debt.pk]),
            ("personal_debt_edit", [debt.pk]),
            ("personal_debt_payment_create", [debt.pk]),
            ("personal_debt_delete", [debt.pk]),
        ]:
            self.assertEqual(self.client.get(reverse(f"finance:{name}", args=args)).status_code, 200, name)
        lent_csv = self.client.get(reverse("finance:personal_lent_list") + "?status=all&export=csv")
        self.assertIn(b"Ravi", lent_csv.content)
        self.assertNotIn(b"SBI", lent_csv.content)
        borrowed_csv = self.client.get(reverse("finance:personal_borrowed_list") + "?status=all&export=csv")
        self.assertIn(b"SBI", borrowed_csv.content)
        self.assertNotIn(b"Ravi", borrowed_csv.content)
        dash = self.client.get(reverse("finance:personal_dashboard"))
        self.assertContains(dash, "Money lent &amp; borrowed")
        self.assertEqual(personal_totals(2026, 10)["expenses"], Decimal("0.00"))
        self.assertEqual(personal_totals(2026, 10)["income"], Decimal("0.00"))

    def test_delete_removes_payments(self):
        debt = self.make_debt()
        self.pay(debt, "100")
        self.client.post(reverse("finance:personal_debt_delete", args=[debt.pk]))
        self.assertFalse(PersonalDebt.objects.exists())
        self.assertFalse(PersonalDebtPayment.objects.exists())

    def test_separate_sections_and_sidebar_highlight(self):
        lent = self.make_debt(counterparty="Ravi")
        borrowed = self.make_debt(direction=PersonalDebt.BORROWED, counterparty="Meena")
        lent_page = self.client.get(reverse("finance:personal_lent_list"))
        self.assertContains(lent_page, "Ravi")
        self.assertNotContains(lent_page, "Meena")
        borrowed_page = self.client.get(reverse("finance:personal_borrowed_list"))
        self.assertContains(borrowed_page, "Meena")
        self.assertNotContains(borrowed_page, "Ravi")

        active_lent = f'active" href="{reverse("finance:personal_lent_list")}"'
        active_borrowed = f'active" href="{reverse("finance:personal_borrowed_list")}"'
        detail = self.client.get(reverse("finance:personal_debt_detail", args=[borrowed.pk]))
        self.assertContains(detail, active_borrowed)
        self.assertNotContains(detail, active_lent)
        detail = self.client.get(reverse("finance:personal_debt_detail", args=[lent.pk]))
        self.assertContains(detail, active_lent)

    def test_create_from_borrowed_section_sets_direction(self):
        self.client.post(
            reverse("finance:personal_borrowed_create"),
            {
                "counterparty": "SBI",
                "counterparty_type": PersonalDebt.BANK,
                "amount": "50000",
                "start_date": "2026-10-01",
                "payment_mode": PersonalTransaction.BANK,
            },
        )
        debt = PersonalDebt.objects.get()
        self.assertEqual(debt.direction, PersonalDebt.BORROWED)
        self.client.post(reverse("finance:personal_debt_delete", args=[debt.pk]))
        self.assertFalse(PersonalDebt.objects.exists())


class CreditCardTests(FinanceBaseTestCase):
    TODAY = date(2026, 11, 20)

    def setUp(self):
        super().setUp()
        self.login()
        self.p_shopping, _ = PersonalCategory.objects.get_or_create(name="Shopping", category_type=Category.EXPENSE)
        self.card = CreditCard.objects.create(
            name="HDFC Millennia",
            issuer="HDFC",
            last_four="1234",
            credit_limit=Decimal("100000.00"),
            bill_day=15,
            due_day=5,
            opening_balance=Decimal("0.00"),
            opening_balance_date=date(2026, 9, 1),
        )

    def spend(self, amount, when=date(2026, 10, 10), card=None):
        return PersonalTransaction.objects.create(
            date=when,
            entry_type=Transaction.DEBIT,
            amount=Decimal(amount),
            category=self.p_shopping,
            payment_mode=PersonalTransaction.CARD,
            credit_card=card or self.card,
            description="Purchase",
        )

    def entry(self, amount, when, kind=CreditCardEntry.PAYMENT):
        return CreditCardEntry.objects.create(card=self.card, kind=kind, date=when, amount=Decimal(amount))

    def test_statement_and_due_dates(self):
        self.assertEqual(self.card.statement_date(2026, 11), date(2026, 11, 15))
        # Due day before bill day → due next month.
        self.assertEqual(self.card.due_date_for(date(2026, 11, 15)), date(2026, 12, 5))
        self.assertEqual(self.card.due_date_for(date(2026, 12, 15)), date(2027, 1, 5))
        self.card.due_day = 28
        self.assertEqual(self.card.due_date_for(date(2026, 11, 15)), date(2026, 11, 28))
        # Day 31 clamps to the end of short months.
        self.card.bill_day, self.card.due_day = 31, 20
        self.assertEqual(self.card.statement_date(2027, 2), date(2027, 2, 28))
        self.assertEqual(self.card.last_statement_date(date(2027, 3, 10)), date(2027, 2, 28))
        self.assertEqual(self.card.due_date_for(date(2027, 2, 28)), date(2027, 3, 20))
        self.card.bill_day = 15
        self.assertEqual(self.card.last_statement_date(date(2026, 11, 14)), date(2026, 10, 15))
        self.assertEqual(self.card.last_statement_date(date(2026, 11, 15)), date(2026, 11, 15))

    def test_balance_math_and_opening_date_cutoff(self):
        self.card.opening_balance = Decimal("5000.00")
        self.card.save()
        self.spend("3000", date(2026, 10, 10))
        self.spend("999", date(2026, 8, 30))  # before opening date: ignored
        self.entry("2000", date(2026, 10, 20))
        self.entry("500", date(2026, 10, 21), kind=CreditCardEntry.REFUND)
        self.assertEqual(card_balance(self.card), Decimal("5500.00"))
        self.assertEqual(card_balance(self.card, date(2026, 10, 15)), Decimal("8000.00"))
        status = card_status(self.card, self.TODAY, threshold=90)
        self.assertEqual(status["available"], Decimal("94500.00"))
        self.assertEqual(status["limit_state"], LIMIT_OK)

    def test_bill_due_paid_and_overdue_states(self):
        self.spend("10000", date(2026, 10, 10))  # billed on 15 Oct, due 5 Nov
        self.spend("4000", date(2026, 11, 1))  # billed on 15 Nov, due 5 Dec
        self.spend("700", date(2026, 11, 18))  # unbilled

        status = card_status(self.card, date(2026, 11, 3), threshold=90)
        self.assertEqual(status["last_statement"], date(2026, 10, 15))
        self.assertEqual(status["amount_due"], Decimal("10000.00"))
        self.assertEqual(status["due_date"], date(2026, 11, 5))
        self.assertEqual(status["due_state"], EMI_DUE)

        status = card_status(self.card, self.TODAY, threshold=90)
        self.assertEqual(status["statement_balance"], Decimal("14000.00"))
        self.assertEqual(status["amount_due"], Decimal("14000.00"))
        self.assertEqual(status["due_date"], date(2026, 12, 5))
        self.assertEqual(status["unbilled"], Decimal("700.00"))

        overdue = card_status(self.card, date(2026, 12, 6), threshold=90)
        self.assertEqual(overdue["due_state"], EMI_OVERDUE)

        self.entry("14000", date(2026, 11, 25))
        paid = card_status(self.card, date(2026, 11, 26), threshold=90)
        self.assertEqual(paid["amount_due"], Decimal("0.00"))
        self.assertEqual(paid["due_state"], EMI_PAID)
        self.assertEqual(paid["outstanding"], Decimal("700.00"))

        summary = card_summary(date(2026, 12, 6))
        self.assertEqual(summary["overdue_count"], 0)

    def test_no_bill_before_first_statement(self):
        card = CreditCard.objects.create(
            name="New card", credit_limit=Decimal("50000"), bill_day=15, due_day=5,
            opening_balance_date=date(2026, 11, 16),
        )
        status = card_status(card, self.TODAY, threshold=90)
        self.assertIsNone(status["last_statement"])
        self.assertEqual(status["due_state"], CARD_NO_DUES)

    def test_utilization_near_and_over_limit(self):
        self.spend("95000")
        self.assertEqual(card_status(self.card, self.TODAY, threshold=90)["limit_state"], LIMIT_NEAR)
        self.spend("10000")
        status = card_status(self.card, self.TODAY, threshold=90)
        self.assertEqual(status["limit_state"], LIMIT_OVER)
        self.assertEqual(status["available"], Decimal("-5000.00"))
        self.assertEqual(status["utilization_bar"], Decimal("100"))

    def test_spends_count_as_personal_expenses_but_payments_do_not(self):
        self.spend("3000", date(2026, 10, 10))
        self.entry("3000", date(2026, 10, 20))
        totals = personal_totals(2026, 10)
        self.assertEqual(totals["expenses"], Decimal("3000.00"))
        self.assertEqual(totals["income"], Decimal("0.00"))
        by_cat = personal_by_category(2026, 10)
        self.assertEqual(by_cat[0]["category"], "Shopping")

    def test_constraint_rejects_card_on_non_card_or_income(self):
        from django.db import IntegrityError, transaction as db_transaction

        with self.assertRaises(IntegrityError), db_transaction.atomic():
            PersonalTransaction.objects.create(
                date=date(2026, 10, 10), entry_type=Transaction.DEBIT, amount=Decimal("10"),
                category=self.p_shopping, payment_mode=PersonalTransaction.UPI,
                credit_card=self.card, description="x",
            )

    def test_ledger_running_balance(self):
        self.spend("1000", date(2026, 10, 1))
        self.entry("400", date(2026, 10, 5))
        self.spend("200", date(2026, 10, 7))
        self.assertEqual([r["balance"] for r in card_ledger(self.card)],
                         [Decimal("1000.00"), Decimal("600.00"), Decimal("800.00")])

    def test_create_card_and_add_each_transaction_kind(self):
        response = self.client.post(
            reverse("finance:personal_card_create"),
            {
                "name": "SBI SimplySave", "issuer": "SBI", "last_four": "9876",
                "credit_limit": "50000", "bill_day": "20", "due_day": "10",
                "opening_balance": "0", "opening_balance_date": "2026-10-01", "is_active": "on",
            },
        )
        card = CreditCard.objects.get(name="SBI SimplySave")
        self.assertRedirects(response, reverse("finance:personal_card_detail", args=[card.pk]))
        url = reverse("finance:personal_card_txn_create", args=[card.pk])

        self.client.post(url, {"kind": "spend", "date": "2026-10-05", "amount": "2500",
                               "category": self.p_shopping.pk, "description": "Shoes"})
        spend = PersonalTransaction.objects.get(credit_card=card)
        self.assertEqual(spend.payment_mode, PersonalTransaction.CARD)
        self.assertEqual(spend.entry_type, Transaction.DEBIT)

        self.client.post(url, {"kind": "payment", "date": "2026-10-25", "amount": "2000"})
        self.client.post(url, {"kind": "refund", "date": "2026-10-26", "amount": "100"})
        self.assertEqual(card.entries.count(), 2)
        self.assertEqual(card_balance(card), Decimal("400.00"))

        # Spend without category is rejected.
        response = self.client.post(url, {"kind": "spend", "date": "2026-10-05", "amount": "10", "description": "x"})
        self.assertContains(response, "Pick an expense category")

        for name in ["personal_card_list", "personal_dashboard"]:
            page = self.client.get(reverse(f"finance:{name}"))
            self.assertContains(page, "SBI SimplySave")
        detail = self.client.get(reverse("finance:personal_card_detail", args=[card.pk]))
        self.assertContains(detail, "Shoes")
        self.assertContains(detail, f'active" href="{reverse("finance:personal_card_list")}"')

    def test_personal_transaction_form_links_card(self):
        self.client.post(
            reverse("finance:personal_transaction_create"),
            {"date": "2026-10-10", "entry_type": "debit", "amount": "800", "category": self.p_shopping.pk,
             "payment_mode": "card", "credit_card": self.card.pk, "description": "Groceries"},
        )
        self.assertEqual(self.card.spends.get().description, "Groceries")
        # A stale card selection on a UPI entry is dropped rather than saved.
        self.client.post(
            reverse("finance:personal_transaction_create"),
            {"date": "2026-10-10", "entry_type": "debit", "amount": "50", "category": self.p_shopping.pk,
             "payment_mode": "upi", "credit_card": self.card.pk, "description": "Tea"},
        )
        self.assertIsNone(PersonalTransaction.objects.get(description="Tea").credit_card)

    def test_delete_blocked_when_in_use_and_entry_delete(self):
        entry = self.entry("100", date(2026, 10, 1))
        response = self.client.post(reverse("finance:personal_card_delete", args=[self.card.pk]))
        self.assertTrue(CreditCard.objects.filter(pk=self.card.pk).exists())
        self.assertRedirects(response, reverse("finance:personal_card_detail", args=[self.card.pk]))
        self.client.post(reverse("finance:personal_card_entry_delete", args=[entry.pk]))
        self.client.post(reverse("finance:personal_card_delete", args=[self.card.pk]))
        self.assertFalse(CreditCard.objects.exists())

    def test_spend_edit_returns_to_card(self):
        spend = self.spend("100")
        detail = reverse("finance:personal_card_detail", args=[self.card.pk])
        response = self.client.post(
            f"{reverse('finance:personal_transaction_edit', args=[spend.pk])}?next={detail}",
            {"date": "2026-10-10", "entry_type": "debit", "amount": "150", "category": self.p_shopping.pk,
             "payment_mode": "card", "credit_card": self.card.pk, "description": "Purchase", "next": detail},
        )
        self.assertRedirects(response, detail)
        response = self.client.post(
            reverse("finance:personal_transaction_delete", args=[spend.pk]), {"next": "https://evil.example/"}
        )
        self.assertRedirects(response, reverse("finance:personal_transaction_list"))

    def test_back_dated_entries_move_zero_opening_date(self):
        self.card.opening_balance_date = date(2026, 11, 1)
        self.card.save()
        url = reverse("finance:personal_card_txn_create", args=[self.card.pk])
        response = self.client.post(url, {"kind": "spend", "date": "2026-10-05", "amount": "2500",
                                          "category": self.p_shopping.pk, "description": "October shopping"})
        self.assertRedirects(response, reverse("finance:personal_card_detail", args=[self.card.pk]))
        self.card.refresh_from_db()
        self.assertEqual(self.card.opening_balance_date, date(2026, 10, 5))
        self.assertEqual(card_balance(self.card), Decimal("2500.00"))

        # Same through the personal entry form and the payment entry edit form.
        self.client.post(
            reverse("finance:personal_transaction_create"),
            {"date": "2026-10-02", "entry_type": "debit", "amount": "500", "category": self.p_shopping.pk,
             "payment_mode": "card", "credit_card": self.card.pk, "description": "Fuel"},
        )
        entry = self.entry("100", date(2026, 10, 20))
        self.client.post(reverse("finance:personal_card_entry_edit", args=[entry.pk]),
                         {"kind": "payment", "date": "2026-10-01", "amount": "100"})
        self.card.refresh_from_db()
        self.assertEqual(self.card.opening_balance_date, date(2026, 10, 1))
        self.assertEqual(card_balance(self.card), Decimal("2900.00"))

    def test_back_dated_entry_rejected_when_opening_outstanding(self):
        self.card.opening_balance = Decimal("5000.00")
        self.card.opening_balance_date = date(2026, 11, 1)
        self.card.save()
        url = reverse("finance:personal_card_txn_create", args=[self.card.pk])
        response = self.client.post(url, {"kind": "payment", "date": "2026-10-05", "amount": "10"})
        self.assertContains(response, "move its opening date")
        self.card.refresh_from_db()
        self.assertEqual(self.card.opening_balance_date, date(2026, 11, 1))
        self.assertFalse(self.card.entries.exists())

    def test_month_end_bill_day(self):
        self.card.bill_day, self.card.due_day = 31, 21
        self.card.save()
        self.assertEqual(self.card.bill_day_label, "last day of month")
        self.assertEqual(self.card.due_day_label, "day 21 of next month")
        self.spend("1500", date(2026, 10, 1))
        self.spend("400", date(2026, 11, 2))
        status = card_status(self.card, date(2026, 11, 5), threshold=90)
        self.assertEqual(status["last_statement"], date(2026, 10, 31))
        self.assertEqual(status["due_date"], date(2026, 11, 21))
        self.assertEqual(status["amount_due"], Decimal("1500.00"))
        self.assertEqual(status["due_state"], EMI_DUE)
        self.assertEqual(status["unbilled"], Decimal("400.00"))
        page = self.client.get(reverse("finance:personal_card_list"))
        self.assertContains(page, "last day of month")


class RedesignedUiTests(FinanceBaseTestCase):
    """Data the redesigned pages show must come from the existing services, never be invented."""

    def test_dashboard_has_no_cash_flow_trend_and_keeps_emi_reminders(self):
        self.login()
        response = self.client.get(reverse("finance:dashboard"))
        self.assertNotIn("trend", response.context)
        self.assertNotContains(response, "Cash Flow Trend")
        self.assertContains(response, "EMI reminders")
        self.assertContains(response, "Budget Overview")

    def test_dashboard_month_comparison_only_when_previous_month_has_data(self):
        self.add_txn(date=date(2026, 10, 5), entry_type=Transaction.CREDIT, category=self.income_sales, amount=Decimal("2000.00"))
        self.login()
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 10, 20)):
            response = self.client.get(reverse("finance:dashboard"), {"range": "month"})
        self.assertIsNone(response.context["changes"]["income"])

        self.add_txn(date=date(2026, 11, 5), entry_type=Transaction.CREDIT, category=self.income_sales, amount=Decimal("3000.00"))
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 11, 20)):
            response = self.client.get(reverse("finance:dashboard"), {"range": "month"})
        self.assertEqual(response.context["changes"]["income"], 50.0)
        self.assertIsNone(response.context["changes"]["expenses"])  # neither month had expenses

    def test_quick_action_preselects_transaction_type(self):
        self.login()
        response = self.client.get(reverse("finance:transaction_create"), {"entry_type": "credit"})
        self.assertEqual(response.context["form"].initial.get("entry_type"), "credit")
        response = self.client.get(reverse("finance:transaction_create"), {"entry_type": "bogus"})
        self.assertNotIn("entry_type", response.context["form"].initial)

    def test_notifications_list_budget_warnings(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("2000.00"))
        self.add_txn(amount=Decimal("2500.00"))
        self.login()
        response = self.client.get(reverse("finance:transaction_list"), {"year": 2026, "month": 10})
        alerts = response.context["alerts"]
        self.assertEqual(alerts.count, 1)
        self.assertEqual(alerts.items[0]["title"], "Fuel: Overspent")
        self.assertTrue(alerts.budget["over"])
        self.assertContains(response, "Fuel: Overspent")

    def test_transaction_pagination_keeps_filters(self):
        for day in range(1, 23):
            self.add_txn(date=date(2026, 10, day), description=f"Fuel {day}")
        self.login()
        response = self.client.get(reverse("finance:transaction_list"), {"year": 2026, "month": 10, "q": "Fuel"})
        self.assertContains(response, "page=2")
        self.assertContains(response, "q=Fuel")

    def test_budget_status_display_classes(self):
        from finance.templatetags.money_tags import bar_width, budget_bar

        self.assertEqual(budget_bar(STATUS_WITHIN), "bar-success")
        self.assertEqual(budget_bar(STATUS_NEAR), "bar-warning")
        self.assertEqual(budget_bar(STATUS_FULL), "bar-full")
        self.assertEqual(budget_bar(STATUS_OVER), "bar-danger")
        self.assertEqual(bar_width(Decimal("120.00")), 100)
        self.assertEqual(bar_width(Decimal("-5")), 0)
        self.assertEqual(bar_width(None), 0)

    def test_all_main_pages_render(self):
        self.login()
        for name in [
            "dashboard", "transaction_list", "transaction_create", "transfer_create", "budget_list",
            "budget_create", "account_list", "account_create", "category_list", "category_create",
            "reports", "settings", "loan_list", "personal_dashboard", "personal_card_list",
        ]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(f"finance:{name}")).status_code, 200)


class BudgetPeriodTests(FinanceBaseTestCase):
    """Weekly, monthly and yearly budgets are independent records."""

    def post_budget(self, **data):
        payload = {"category": self.expense_fuel.pk, "amount": "1000.00", "notes": ""}
        payload.update(data)
        return self.client.post(reverse("finance:budget_create"), payload)

    def test_weekly_budget_stores_the_monday_of_the_chosen_week(self):
        self.login()
        response = self.post_budget(period="weekly", week_of="2026-10-15")  # a Thursday
        self.assertEqual(response.status_code, 302)
        budget = Budget.objects.get()
        self.assertEqual(budget.period, Budget.WEEKLY)
        self.assertEqual(budget.week_start, date(2026, 10, 12))
        self.assertEqual(budget.year, 2026)
        self.assertIsNone(budget.month)
        self.assertEqual(budget.period_bounds(), (date(2026, 10, 12), date(2026, 10, 18)))

    def test_yearly_budget_has_no_month(self):
        self.login()
        response = self.post_budget(period="yearly", year=2026, month=5)
        self.assertEqual(response.status_code, 302)
        budget = Budget.objects.get()
        self.assertEqual((budget.period, budget.year, budget.month, budget.week_start), (Budget.YEARLY, 2026, None, None))

    def test_existing_monthly_form_without_period_still_creates_monthly_budget(self):
        self.login()
        self.post_budget(year=2026, month=10)
        self.assertEqual(Budget.objects.get().period, Budget.MONTHLY)

    def test_duplicates_rejected_per_period_but_periods_coexist(self):
        self.login()
        self.assertEqual(self.post_budget(period="monthly", year=2026, month=10).status_code, 302)
        self.assertEqual(self.post_budget(period="weekly", week_of="2026-10-12").status_code, 302)
        self.assertEqual(self.post_budget(period="yearly", year=2026).status_code, 302)
        self.assertEqual(Budget.objects.count(), 3)
        for data, message in [
            ({"period": "monthly", "year": 2026, "month": 10}, "monthly budget for this category already exists"),
            ({"period": "weekly", "week_of": "2026-10-18"}, "weekly budget for this category already exists"),
            ({"period": "yearly", "year": 2026}, "yearly budget for this category already exists"),
        ]:
            with self.subTest(period=data["period"]):
                response = self.post_budget(**data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, message)
        self.assertEqual(Budget.objects.count(), 3)

    def test_weekly_budget_must_start_on_monday(self):
        budget = Budget(period=Budget.WEEKLY, week_start=date(2026, 10, 14), year=2026, category=self.expense_fuel, amount=Decimal("100"))
        with self.assertRaises(ValidationError):
            budget.full_clean()

    def test_database_rejects_inconsistent_period_fields(self):
        from django.db import IntegrityError, transaction as db_transaction

        with self.assertRaises(IntegrityError), db_transaction.atomic():
            Budget.objects.create(period=Budget.YEARLY, year=2026, month=3, category=self.expense_fuel, amount=Decimal("100"))

    def test_monthly_budget_vs_actual_ignores_weekly_and_yearly_budgets(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("5000"))
        Budget.objects.create(period=Budget.WEEKLY, week_start=date(2026, 10, 12), year=2026, category=self.expense_fuel, amount=Decimal("700"))
        Budget.objects.create(period=Budget.YEARLY, year=2026, category=self.expense_fuel, amount=Decimal("60000"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("1000"))
        bva = budget_vs_actual(2026, 10)
        self.assertEqual(len(bva["rows"]), 1)
        self.assertEqual(bva["total_budget"], Decimal("5000.00"))
        self.assertEqual(bva["rows"][0]["utilization"], Decimal("20.00"))

    def test_budget_page_tabs_compare_each_budget_with_its_own_period(self):
        Budget.objects.create(period=Budget.WEEKLY, week_start=date(2026, 10, 12), year=2026, category=self.expense_fuel, amount=Decimal("2000"))
        Budget.objects.create(period=Budget.YEARLY, year=2026, category=self.expense_rent, amount=Decimal("30000"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("1500"))              # inside the week
        self.add_txn(date=date(2026, 10, 20), amount=Decimal("900"))               # next week
        self.add_txn(date=date(2026, 3, 2), category=self.expense_rent, amount=Decimal("31000"))
        self.login()
        weekly = self.client.get(reverse("finance:budget_list"), {"period": "weekly", "week": "2026-10-16"})
        row = weekly.context["bva"]["rows"][0]
        self.assertEqual((row["actual"], row["utilization"], row["status"]), (Decimal("1500.00"), Decimal("75.00"), STATUS_WITHIN))
        yearly = self.client.get(reverse("finance:budget_list"), {"period": "yearly", "filter_year": 2026})
        row = yearly.context["bva"]["rows"][0]
        self.assertEqual((row["actual"], row["status"]), (Decimal("31000.00"), STATUS_OVER))
        self.assertEqual(row["remaining"], Decimal("-1000.00"))


class BudgetComparisonTests(FinanceBaseTestCase):
    """Dashboard comparisons: actuals for the chosen dates vs ONE budget, never converted or summed."""

    def setUp(self):
        super().setUp()
        self.equipment = Category.objects.create(name="Equipment", category_type=Category.EXPENSE)
        self.today = date(2026, 10, 14)  # Wednesday; week is 12–18 Oct 2026

    def compare(self, kind, start, end, **kwargs):
        from .services import budget_comparison

        return budget_comparison(kind, start, end, today=self.today, threshold=90, **kwargs)

    def row(self, result, category):
        return next(r for r in result["rows"] if r["category_id"] == category.pk)

    def test_weekly_expenses_against_monthly_budget(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        self.add_txn(date=date(2026, 10, 5), amount=Decimal("2000"))   # earlier week: not counted
        self.add_txn(date=date(2026, 10, 12), amount=Decimal("1000"))  # Monday
        self.add_txn(date=date(2026, 10, 18), amount=Decimal("2000"))  # Sunday
        result = self.compare("week", date(2026, 10, 12), date(2026, 10, 18))
        row = self.row(result, self.expense_fuel)
        self.assertEqual(row["actual"], Decimal("3000.00"))
        self.assertEqual(row["budget_amount"], Decimal("12000.00"))  # not converted to a weekly figure
        self.assertEqual(row["budget_period"], Budget.MONTHLY)
        self.assertTrue(row["cross_period"])
        self.assertEqual(row["pct"], Decimal("25.00"))
        self.assertEqual(row["difference"], Decimal("9000.00"))
        self.assertEqual(row["status"], "Within budget")

    def test_monthly_expenses_against_monthly_budget(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        self.add_txn(date=date(2026, 10, 1), amount=Decimal("5000"))
        self.add_txn(date=date(2026, 10, 31), amount=Decimal("6000"))
        self.add_txn(date=date(2026, 11, 1), amount=Decimal("9999"))  # next month
        row = self.row(self.compare("month", date(2026, 10, 1), date(2026, 10, 31)), self.expense_fuel)
        self.assertEqual((row["actual"], row["pct"], row["cross_period"]), (Decimal("11000.00"), Decimal("91.67"), False))
        self.assertEqual(row["status"], "Near limit")

    def test_yearly_expenses_against_yearly_budget_over_budget_not_capped(self):
        Budget.objects.create(period=Budget.YEARLY, year=2026, category=self.equipment, amount=Decimal("30000"))
        self.add_txn(date=date(2026, 1, 1), category=self.equipment, amount=Decimal("20000"))
        self.add_txn(date=date(2026, 12, 31), category=self.equipment, amount=Decimal("15000"))
        result = self.compare("year", date(2026, 1, 1), date(2026, 12, 31))
        row = self.row(result, self.equipment)
        self.assertEqual(row["actual"], Decimal("35000.00"))
        self.assertEqual(row["pct"], Decimal("116.67"))
        self.assertEqual(row["difference"], Decimal("-5000.00"))
        self.assertEqual(row["status"], "Over budget")
        self.assertEqual(result["rows"][0]["category_id"], self.equipment.pk)  # over-budget first

    def test_selection_prefers_matching_period_then_longer_never_shorter(self):
        Budget.objects.create(period=Budget.WEEKLY, week_start=date(2026, 10, 12), year=2026, category=self.expense_fuel, amount=Decimal("2000"))
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        Budget.objects.create(period=Budget.YEARLY, year=2026, category=self.expense_fuel, amount=Decimal("100000"))
        Budget.objects.create(year=2026, month=10, category=self.expense_rent, amount=Decimal("15000"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("500"))
        week = self.compare("week", date(2026, 10, 12), date(2026, 10, 18))
        self.assertEqual(self.row(week, self.expense_fuel)["budget_amount"], Decimal("2000.00"))
        self.assertEqual(self.row(week, self.expense_rent)["budget_period"], Budget.MONTHLY)
        month = self.compare("month", date(2026, 10, 1), date(2026, 10, 31))
        self.assertEqual(self.row(month, self.expense_fuel)["budget_amount"], Decimal("12000.00"))
        year = self.compare("year", date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(self.row(year, self.expense_fuel)["budget_amount"], Decimal("100000.00"))
        # Rent only has a monthly budget: never summed into a yearly figure.
        self.assertFalse(any(r["category_id"] == self.expense_rent.pk for r in year["rows"]))
        # One budget per category, so the applied total is not a sum of fuel's three budgets.
        self.assertEqual(week["applied_total"], Decimal("17000.00"))
        self.assertEqual(week["mix"], [("Weekly", 1), ("Monthly", 1)])

    def test_year_view_with_only_monthly_budget_shows_budget_not_set(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("500"))
        row = self.row(self.compare("year", date(2026, 1, 1), date(2026, 12, 31)), self.expense_fuel)
        self.assertIsNone(row["budget"])
        self.assertIsNone(row["pct"])
        self.assertEqual(row["status"], "Budget not set")

    def test_category_without_budget_and_unbudgeted_total(self):
        self.add_txn(date=date(2026, 10, 13), category=self.expense_rent, amount=Decimal("800"))
        result = self.compare("week", date(2026, 10, 12), date(2026, 10, 18))
        row = self.row(result, self.expense_rent)
        self.assertEqual((row["status"], row["pct"], row["difference"]), ("Budget not set", None, None))
        self.assertFalse(result["has_budgets"])
        self.assertEqual(result["unbudgeted_actual"], Decimal("800.00"))

    def test_status_thresholds(self):
        from .services import compare_status

        budget = Decimal("1000")
        self.assertEqual(compare_status(budget, Decimal("899.99"), 90)[1], "Within budget")
        self.assertEqual(compare_status(budget, Decimal("900"), 90)[1], "Near limit")
        self.assertEqual(compare_status(budget, Decimal("1000"), 90)[1], "Near limit")
        self.assertEqual(compare_status(budget, Decimal("1000.01"), 90)[1], "Over budget")
        self.assertEqual(compare_status(None, Decimal("10"), 90), (None, "Budget not set"))
        self.assertEqual(compare_status(budget, Decimal("750"), 70)[1], "Near limit")  # threshold from Settings

    def test_all_time_has_no_budget_comparison(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        self.add_txn(date=date(2025, 3, 1), amount=Decimal("400"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("600"))
        result = self.compare("all", None, None)
        self.assertIsNone(result["view_period"])
        row = self.row(result, self.expense_fuel)
        self.assertIsNone(row["budget"])
        self.assertEqual(row["actual"], Decimal("1000.00"))

    def test_custom_range_includes_both_dates_and_picks_period_by_length(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("10000"))
        self.add_txn(date=date(2026, 10, 9), amount=Decimal("100"))   # before
        self.add_txn(date=date(2026, 10, 10), amount=Decimal("200"))  # start date
        self.add_txn(date=date(2026, 10, 20), amount=Decimal("300"))  # end date
        self.add_txn(date=date(2026, 10, 21), amount=Decimal("400"))  # after
        result = self.compare("custom", date(2026, 10, 10), date(2026, 10, 20))
        self.assertEqual(result["view_period"], Budget.MONTHLY)
        row = self.row(result, self.expense_fuel)
        self.assertEqual((row["actual"], row["pct"]), (Decimal("500.00"), Decimal("5.00")))
        self.assertTrue(row["cross_period"])  # 11 chosen days vs a monthly budget is labelled as such

    def test_transfers_do_not_count_as_expenses(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("1000"))
        self.add_txn(date=date(2026, 10, 13), amount=Decimal("250"))
        create_transfer(date=date(2026, 10, 13), amount=Decimal("50000"), source=self.sbi, destination=self.cash, description="Move")
        result = self.compare("week", date(2026, 10, 12), date(2026, 10, 18))
        self.assertEqual(result["total_actual"], Decimal("250.00"))
        self.assertEqual(income_expense_totals(start=date(2026, 10, 12), end=date(2026, 10, 18))["expenses"], Decimal("250.00"))


class DashboardPeriodTests(FinanceBaseTestCase):
    def test_week_bounds_are_monday_to_sunday_including_across_months(self):
        from .period import week_bounds

        self.assertEqual(week_bounds(date(2026, 9, 30)), (date(2026, 9, 28), date(2026, 10, 4)))
        self.assertEqual(week_bounds(date(2026, 10, 12)), (date(2026, 10, 12), date(2026, 10, 18)))
        self.assertEqual(week_bounds(date(2026, 10, 18)), (date(2026, 10, 12), date(2026, 10, 18)))

    def test_resolve_range_boundaries_and_invalid_custom(self):
        from .period import resolve_range

        today = date(2026, 2, 14)
        self.assertEqual(
            (resolve_range("month", today)["start"], resolve_range("month", today)["end"]),
            (date(2026, 2, 1), date(2026, 2, 28)),
        )
        year = resolve_range("year", today)
        self.assertEqual((year["start"], year["end"]), (date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual(resolve_range("all", today)["start"], None)
        bad = resolve_range("custom", today, "2026-03-10", "2026-03-01")
        self.assertEqual(bad["kind"], "month")
        self.assertIn("start date must be on or before", bad["error"])

    def test_dashboard_cards_follow_selected_period(self):
        self.add_txn(date=date(2026, 10, 13), entry_type=Transaction.CREDIT, category=self.income_sales, amount=Decimal("5000"))
        self.add_txn(date=date(2026, 10, 14), amount=Decimal("1200"))
        self.add_txn(date=date(2026, 10, 2), amount=Decimal("800"))      # same month, earlier week
        self.add_txn(date=date(2026, 3, 2), amount=Decimal("300"))       # same year
        create_transfer(date=date(2026, 10, 14), amount=Decimal("7777"), source=self.sbi, destination=self.cash, description="Move")
        self.login()
        expected = {"week": "1200.00", "month": "2000.00", "year": "2300.00", "all": "2300.00"}
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 10, 15)):
            for kind, expenses in expected.items():
                with self.subTest(kind=kind):
                    response = self.client.get(reverse("finance:dashboard"), {"range": kind})
                    self.assertEqual(response.context["totals"]["expenses"], Decimal(expenses))
                    self.assertEqual(response.context["totals"]["income"], Decimal("5000.00"))
            balance = self.client.get(reverse("finance:dashboard"), {"range": "week"}).context["total_account_balance"]
        self.assertEqual(balance, account_balance(self.sbi) + account_balance(self.hdfc) + account_balance(self.cash))

    def test_dashboard_custom_range_and_cross_period_label(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("12000"))
        self.add_txn(date=date(2026, 10, 12), amount=Decimal("3000"))
        self.login()
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 10, 15)):
            week = self.client.get(reverse("finance:dashboard"), {"range": "week"})
            custom = self.client.get(reverse("finance:dashboard"), {"range": "custom", "start": "2026-10-12", "end": "2026-10-12"})
            invalid = self.client.get(reverse("finance:dashboard"), {"range": "custom", "start": "2026-10-20", "end": "2026-10-01"})
        self.assertContains(week, "This week's spend vs monthly budget")
        self.assertContains(week, "₹12,000 · Monthly (Oct 2026)")
        self.assertNotContains(week, "Remaining monthly budget ₹9")
        self.assertEqual(custom.context["totals"]["expenses"], Decimal("3000.00"))
        self.assertEqual(invalid.context["selected"]["kind"], "month")
        self.assertContains(invalid, "start date must be on or before")

    def test_dashboard_all_time_explains_no_lifetime_budget(self):
        self.add_txn(date=date(2026, 10, 12), amount=Decimal("3000"))
        self.login()
        response = self.client.get(reverse("finance:dashboard"), {"range": "all"})
        self.assertContains(response, "not combined for All Time")
        self.assertIsNone(response.context["comparison"]["view_period"])


class BudgetRoundingTests(FinanceBaseTestCase):
    """Budget status uses the exact percentage; the rounded percentage is for display only."""

    def test_utilization_status_boundaries(self):
        from .services import utilization_status

        budget = Decimal("1000.00")
        cases = [
            (Decimal("500.00"), Decimal("50.00"), STATUS_WITHIN),
            (Decimal("899.95"), Decimal("90.00"), STATUS_WITHIN),  # 89.995% displays as 90.00 but is below 90
            (Decimal("899.99"), Decimal("90.00"), STATUS_WITHIN),
            (Decimal("900.00"), Decimal("90.00"), STATUS_NEAR),    # exactly the threshold
            (Decimal("999.99"), Decimal("100.00"), STATUS_NEAR),   # displays 100.00 but is not fully used
            (Decimal("1000.00"), Decimal("100.00"), STATUS_FULL),
            (Decimal("1000.01"), Decimal("100.00"), STATUS_OVER),
            (Decimal("1500.00"), Decimal("150.00"), STATUS_OVER),
        ]
        for actual, shown, status in cases:
            with self.subTest(actual=actual):
                remaining, utilization, got = utilization_status(budget, actual, 90)
                self.assertEqual(utilization, shown)
                self.assertEqual(got, status)
                self.assertEqual(remaining, budget - actual)

    def test_custom_threshold_from_settings(self):
        from .services import utilization_status

        self.assertEqual(utilization_status(Decimal("1000"), Decimal("799.99"), 80)[2], STATUS_WITHIN)
        self.assertEqual(utilization_status(Decimal("1000"), Decimal("800"), 80)[2], STATUS_NEAR)
        self.assertEqual(utilization_status(Decimal("1000"), Decimal("750"), 70)[2], STATUS_NEAR)

    def test_boundary_on_budget_page_reports_and_notifications(self):
        Budget.objects.create(year=2026, month=10, category=self.expense_fuel, amount=Decimal("1000.00"))
        self.add_txn(date=date(2026, 10, 7), amount=Decimal("899.95"))
        self.login()
        params = {"year": 2026, "month": 10}

        bva = budget_vs_actual(2026, 10)
        self.assertEqual((bva["rows"][0]["utilization"], bva["rows"][0]["status"]), (Decimal("90.00"), STATUS_WITHIN))
        self.assertEqual(bva["warnings"], [])

        page = self.client.get(reverse("finance:budget_list"), {"period": "monthly", "filter_year": 2026, "month": 10})
        self.assertEqual(page.context["bva"]["rows"][0]["status"], STATUS_WITHIN)

        reports = self.client.get(reverse("finance:reports"), params)
        self.assertEqual(reports.context["bva"]["rows"][0]["status"], STATUS_WITHIN)
        self.assertContains(reports, "90.00%")  # rounded value still displayed
        csv_text = self.client.get(reverse("finance:reports"), {**params, "export": "csv", "report": "budget"}).content.decode()
        self.assertIn("Fuel,1000.00,899.95,100.05,90.00,Within Budget", csv_text)

        alerts = self.client.get(reverse("finance:transaction_list"), params).context["alerts"]
        self.assertEqual(alerts.count, 0)

        # 5 paise more reaches the threshold: Near Limit everywhere, and a notification appears.
        self.add_txn(date=date(2026, 10, 8), amount=Decimal("0.05"))
        self.assertEqual(budget_vs_actual(2026, 10)["rows"][0]["status"], STATUS_NEAR)
        alerts = self.client.get(reverse("finance:transaction_list"), params).context["alerts"]
        self.assertEqual(alerts.count, 1)
        self.assertEqual(alerts.items[0]["title"], "Fuel: Near Limit")


class ReminderTests(FinanceBaseTestCase):
    """Upcoming due dates: shown 3 days ahead, kept while overdue, split by business / personal."""

    def setUp(self):
        super().setUp()
        self.login()

    def titles(self, scope, today):
        return [row["title"] for row in upcoming_reminders(scope, today)]

    # --- custom reminders -------------------------------------------------------

    def test_window_starts_three_days_before_and_keeps_overdue(self):
        Reminder.objects.create(title="GST filing", scope=Reminder.BUSINESS, due_date=date(2026, 11, 20))
        self.assertEqual(self.titles(Reminder.BUSINESS, date(2026, 11, 16)), [])  # 4 days ahead
        rows = upcoming_reminders(Reminder.BUSINESS, date(2026, 11, 17))  # 3 days ahead
        self.assertEqual([(r["title"], r["state"], r["days_left"]) for r in rows], [("GST filing", "soon", 3)])
        self.assertEqual(upcoming_reminders(Reminder.BUSINESS, date(2026, 11, 20))[0]["state"], "today")
        late = upcoming_reminders(Reminder.BUSINESS, date(2026, 11, 25))[0]
        self.assertEqual((late["state"], late["days_overdue"]), ("overdue", 5))

    def test_scopes_are_kept_apart(self):
        Reminder.objects.create(title="Office rent", scope=Reminder.BUSINESS, due_date=date(2026, 11, 20))
        Reminder.objects.create(title="School fees", scope=Reminder.PERSONAL, due_date=date(2026, 11, 20))
        self.assertEqual(self.titles(Reminder.BUSINESS, date(2026, 11, 19)), ["Office rent"])
        self.assertEqual(self.titles(Reminder.PERSONAL, date(2026, 11, 19)), ["School fees"])

    def test_done_reminders_are_hidden(self):
        Reminder.objects.create(
            title="Insurance", scope=Reminder.PERSONAL, due_date=date(2026, 11, 20), is_done=True
        )
        self.assertEqual(self.titles(Reminder.PERSONAL, date(2026, 11, 20)), [])

    def test_mark_done_one_time_closes(self):
        reminder = Reminder.objects.create(title="Audit", due_date=date(2026, 11, 20))
        reminder.mark_done()
        reminder.refresh_from_db()
        self.assertTrue(reminder.is_done)
        self.assertEqual(reminder.due_date, date(2026, 11, 20))

    def test_mark_done_monthly_keeps_month_end(self):
        reminder = Reminder.objects.create(
            title="Rent", due_date=date(2027, 1, 31), repeat=Reminder.REPEAT_MONTHLY
        )
        reminder.mark_done()
        reminder.refresh_from_db()
        self.assertFalse(reminder.is_done)
        self.assertEqual(reminder.due_date, date(2027, 2, 28))
        reminder.mark_done()
        reminder.refresh_from_db()
        self.assertEqual(reminder.due_date, date(2027, 3, 31))  # back to the 31st, no drift

    def test_mark_done_yearly(self):
        reminder = Reminder.objects.create(
            title="Renewal", due_date=date(2026, 12, 1), repeat=Reminder.REPEAT_YEARLY
        )
        reminder.mark_done()
        reminder.refresh_from_db()
        self.assertEqual(reminder.due_date, date(2027, 12, 1))

    def test_amount_must_be_positive(self):
        with self.assertRaises(ValidationError):
            Reminder(title="Bad", due_date=date(2026, 11, 20), amount=Decimal("0")).full_clean()

    # --- loan EMIs (business) ----------------------------------------------------

    def test_emi_appears_three_days_ahead_until_paid(self):
        loan = Loan.objects.create(
            name="Van loan",
            lender="SBI",
            loan_amount=Decimal("100000"),
            emi_amount=Decimal("5000"),
            emi_day=5,
            first_emi_month=date(2026, 11, 1),
            tenure_months=12,
            repayment_account=self.sbi,
        )
        self.assertEqual(upcoming_reminders(Reminder.BUSINESS, date(2026, 11, 1)), [])
        rows = upcoming_reminders(Reminder.BUSINESS, date(2026, 11, 2))
        self.assertEqual(
            [(r["kind"], r["amount"], r["emi_month"]) for r in rows],
            [("emi", Decimal("5000.00"), date(2026, 11, 1))],
        )
        # Unpaid November is now overdue and December shows early, across the month boundary.
        self.assertEqual(len(upcoming_reminders(Reminder.BUSINESS, date(2026, 12, 2))), 2)
        record_emi_payment(
            loan=loan, emi_month=date(2026, 11, 1), date=date(2026, 11, 5), amount=Decimal("5000"), account=self.sbi
        )
        rows = upcoming_reminders(Reminder.BUSINESS, date(2026, 12, 2))
        self.assertEqual([r["emi_month"] for r in rows], [date(2026, 12, 1)])
        self.assertEqual(upcoming_reminders(Reminder.PERSONAL, date(2026, 12, 2)), [])

    # --- credit cards and lent / borrowed (personal) -----------------------------

    def test_card_bill_shows_when_amount_due(self):
        category, _ = PersonalCategory.objects.get_or_create(name="Shopping", category_type=Category.EXPENSE)
        card = CreditCard.objects.create(
            name="Millennia",
            credit_limit=Decimal("50000"),
            bill_day=15,
            due_day=5,
            opening_balance=Decimal("0"),
            opening_balance_date=date(2026, 9, 1),
        )
        PersonalTransaction.objects.create(
            date=date(2026, 11, 10),
            entry_type=Transaction.DEBIT,
            amount=Decimal("3000"),
            category=category,
            payment_mode=PersonalTransaction.CARD,
            credit_card=card,
            description="Shoes",
        )
        self.assertEqual(upcoming_reminders(Reminder.PERSONAL, date(2026, 12, 1)), [])  # due 5 Dec: 4 days
        rows = upcoming_reminders(Reminder.PERSONAL, date(2026, 12, 2))
        self.assertEqual(
            [(r["kind"], r["amount"], r["due_date"]) for r in rows],
            [("card", Decimal("3000.00"), date(2026, 12, 5))],
        )
        self.assertEqual(upcoming_reminders(Reminder.BUSINESS, date(2026, 12, 2)), [])
        CreditCardEntry.objects.create(
            card=card, kind=CreditCardEntry.PAYMENT, date=date(2026, 12, 2), amount=Decimal("3000")
        )
        self.assertEqual(upcoming_reminders(Reminder.PERSONAL, date(2026, 12, 2)), [])

    def test_debt_installment_partly_paid_shows_balance(self):
        debt = PersonalDebt.objects.create(
            direction=PersonalDebt.BORROWED,
            counterparty="Anil",
            amount=Decimal("3000"),
            start_date=date(2026, 10, 1),
            has_emi_plan=True,
            installment_amount=Decimal("1000"),
            installment_day=10,
            first_installment_month=date(2026, 11, 1),
            tenure_months=3,
        )
        PersonalDebtPayment.objects.create(debt=debt, date=date(2026, 11, 1), amount=Decimal("400"))
        self.assertEqual(upcoming_reminders(Reminder.PERSONAL, date(2026, 11, 6)), [])
        rows = upcoming_reminders(Reminder.PERSONAL, date(2026, 11, 7))
        self.assertEqual([(r["title"], r["amount"]) for r in rows], [("To pay Anil", Decimal("600.00"))])

    def test_one_time_lent_due_date_until_settled(self):
        debt = PersonalDebt.objects.create(
            direction=PersonalDebt.LENT,
            counterparty="Ravi",
            amount=Decimal("2000"),
            start_date=date(2026, 10, 1),
            due_date=date(2026, 11, 10),
        )
        rows = upcoming_reminders(Reminder.PERSONAL, date(2026, 11, 15))
        self.assertEqual([(r["title"], r["state"]) for r in rows], [("To receive from Ravi", "overdue")])
        PersonalDebtPayment.objects.create(debt=debt, date=date(2026, 11, 15), amount=Decimal("2000"))
        self.assertEqual(upcoming_reminders(Reminder.PERSONAL, date(2026, 11, 15)), [])

    # --- views ---------------------------------------------------------------------

    def test_dashboards_show_their_own_reminders(self):
        Reminder.objects.create(title="GST filing", scope=Reminder.BUSINESS, due_date=date(2026, 11, 21))
        Reminder.objects.create(title="School fees", scope=Reminder.PERSONAL, due_date=date(2026, 11, 22))
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 11, 20)):
            business = self.client.get(reverse("finance:dashboard"))
            personal = self.client.get(reverse("finance:personal_dashboard"))
        self.assertContains(business, "Upcoming due dates")
        self.assertContains(business, "GST filing")
        self.assertNotContains(business, "School fees")
        self.assertContains(personal, "Upcoming due dates")
        self.assertContains(personal, "School fees")
        self.assertNotContains(personal, "GST filing")

    def test_empty_card_message(self):
        response = self.client.get(reverse("finance:dashboard"))
        self.assertContains(response, "Nothing due in the next 3 days")

    def test_create_edit_done_reopen_delete_flow(self):
        response = self.client.post(
            reverse("finance:reminder_create"),
            {"title": "Insurance", "scope": "personal", "due_date": "2026-12-01", "amount": "1500",
             "repeat": "yearly", "notes": ""},
        )
        self.assertRedirects(response, f"{reverse('finance:reminder_list')}?scope=personal")
        reminder = Reminder.objects.get(title="Insurance")
        self.assertEqual(reminder.anchor_day, 1)

        self.client.post(
            reverse("finance:reminder_edit", args=[reminder.pk]),
            {"title": "Car insurance", "scope": "personal", "due_date": "2026-12-03", "amount": "",
             "repeat": "none", "notes": ""},
        )
        reminder.refresh_from_db()
        self.assertEqual((reminder.title, reminder.amount, reminder.due_date), ("Car insurance", None, date(2026, 12, 3)))

        self.assertEqual(self.client.get(reverse("finance:reminder_done", args=[reminder.pk])).status_code, 405)
        response = self.client.post(
            reverse("finance:reminder_done", args=[reminder.pk]), {"next": reverse("finance:personal_dashboard")}
        )
        self.assertRedirects(response, reverse("finance:personal_dashboard"))
        reminder.refresh_from_db()
        self.assertTrue(reminder.is_done)

        self.assertContains(self.client.get(reverse("finance:reminder_list"), {"scope": "personal"}), "Car insurance")
        self.client.post(reverse("finance:reminder_reopen", args=[reminder.pk]))
        reminder.refresh_from_db()
        self.assertFalse(reminder.is_done)

        self.client.post(reverse("finance:reminder_delete", args=[reminder.pk]))
        self.assertFalse(Reminder.objects.exists())

    def test_reminder_pages_need_login(self):
        self.client.logout()
        response = self.client.get(reverse("finance:reminder_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
