from urllib.parse import parse_qs, unquote, urlsplit

from django.http import Http404
from django.urls import Resolver404, resolve

from .models import (
    Account, Budget, Category, CreditCard, CreditCardEntry, Loan, PersonalCategory,
    PersonalDebt, PersonalDebtPayment, PersonalTransaction, Reminder, Transaction,
)
from .ownership import finance_owner


RECORD_ROUTES = {
    "account": Account,
    "budget": Budget,
    "category": Category,
    "emi": Loan,
    "loan": Loan,
    "personal_card_entry": CreditCardEntry,
    "personal_card": CreditCard,
    "personal_category": PersonalCategory,
    "personal_debt_payment": PersonalDebtPayment,
    "personal_debt": PersonalDebt,
    "personal_transaction": PersonalTransaction,
    "receipt": Transaction,
    "reminder": Reminder,
    "transaction": Transaction,
}


def business_enabled(user):
    profile = getattr(user, "tracker_profile", None)
    return bool(profile and profile.business_enabled)


def route_enabled(user, route, reminder_scope):
    name = route.url_name
    if business_enabled(user) or name.startswith("personal_") or name == "account_preferences":
        return True
    if name.startswith("reminder_"):
        if "pk" in route.kwargs:
            return Reminder.objects.filter(pk=route.kwargs["pk"], scope=Reminder.PERSONAL).exists()
        return reminder_scope == Reminder.PERSONAL
    return False


def permitted_return_url(user, target):
    if not target.startswith("/") or target.startswith("//"):
        return False
    parts = urlsplit(target)
    try:
        route = resolve(unquote(parts.path))
    except Resolver404:
        return False
    if route.namespace != "finance" or not route.url_name:
        return False
    scope = parse_qs(parts.query).get("scope", [None])[-1]
    with finance_owner(user.pk):
        if not route_enabled(user, route, scope):
            return False
        if "group" in route.kwargs:
            return Transaction.objects.filter(transfer_group=route.kwargs["group"]).exists()
        if "pk" in route.kwargs:
            for prefix in sorted(RECORD_ROUTES, key=len, reverse=True):
                if route.url_name.startswith(prefix + "_"):
                    return RECORD_ROUTES[prefix].objects.filter(pk=route.kwargs["pk"]).exists()
            return False
        return True


class FinanceAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        with finance_owner(user.pk if user.is_authenticated and user.is_active else None):
            return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        route = request.resolver_match
        if route.namespace != "finance" or not request.user.is_authenticated:
            return None
        if not request.user.is_active:
            raise Http404
        if not route_enabled(request.user, route, request.GET.get("scope")):
            raise Http404
        if (route.url_name.startswith("reminder_") and not business_enabled(request.user)
                and request.method == "POST"
                and request.POST.get("scope", Reminder.PERSONAL) != Reminder.PERSONAL):
            raise Http404
