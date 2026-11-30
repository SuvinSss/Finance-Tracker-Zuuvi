from django.contrib import admin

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
    Transaction,
)


class FinanceAdmin(admin.ModelAdmin):
    """Finance records are read-only here. Use the tracker forms for edits."""

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class FinanceInline(admin.TabularInline):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CompanySettings)
class CompanySettingsAdmin(FinanceAdmin):
    list_display = ("company_name", "currency", "budget_warning_threshold")


@admin.register(Category)
class CategoryAdmin(FinanceAdmin):
    list_display = ("name", "category_type", "is_active")
    list_filter = ("category_type", "is_active")
    search_fields = ("name",)


@admin.register(Account)
class AccountAdmin(FinanceAdmin):
    list_display = ("name", "account_type", "opening_balance", "opening_balance_date", "is_active")
    list_filter = ("account_type", "is_active")


@admin.register(Transaction)
class TransactionAdmin(FinanceAdmin):
    exclude = ("receipt",)
    list_display = ("date", "entry_type", "amount", "category", "account", "kind", "description")
    list_filter = ("entry_type", "kind", "account")
    search_fields = ("description", "reference_number")


@admin.register(Loan)
class LoanAdmin(FinanceAdmin):
    list_display = ("name", "lender", "emi_amount", "emi_day", "first_emi_month", "tenure_months", "is_active")
    list_filter = ("is_active",)


@admin.register(Budget)
class BudgetAdmin(FinanceAdmin):
    list_display = ("period", "year", "month", "week_start", "category", "amount")
    list_filter = ("period", "year", "month")


@admin.register(PersonalCategory)
class PersonalCategoryAdmin(FinanceAdmin):
    list_display = ("name", "category_type", "is_active")
    list_filter = ("category_type", "is_active")


@admin.register(PersonalTransaction)
class PersonalTransactionAdmin(FinanceAdmin):
    list_display = ("date", "entry_type", "amount", "category", "payment_mode", "description")
    list_filter = ("entry_type", "payment_mode", "category")
    search_fields = ("description",)


class PersonalDebtPaymentInline(FinanceInline):
    model = PersonalDebtPayment
    extra = 0


@admin.register(PersonalDebt)
class PersonalDebtAdmin(FinanceAdmin):
    list_display = ("start_date", "direction", "counterparty", "amount", "has_emi_plan", "due_date")
    list_filter = ("direction", "counterparty_type", "has_emi_plan")
    search_fields = ("counterparty", "notes")
    inlines = [PersonalDebtPaymentInline]


class CreditCardEntryInline(FinanceInline):
    model = CreditCardEntry
    extra = 0


@admin.register(CreditCard)
class CreditCardAdmin(FinanceAdmin):
    list_display = ("name", "issuer", "last_four", "credit_limit", "bill_day", "due_day", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "issuer")
    inlines = [CreditCardEntryInline]
