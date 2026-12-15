from decimal import Decimal, InvalidOperation

from django import template

from finance.money import format_inr
from finance.services import (
    COMPARE_NEAR,
    COMPARE_NOT_SET,
    COMPARE_OVER,
    COMPARE_WITHIN,
    CARD_NO_DUES,
    LIMIT_NEAR,
    LIMIT_OK,
    LIMIT_OVER,
    DEBT_OPEN,
    DEBT_SETTLED,
    INSTALLMENT_PARTLY_PAID,
    EMI_DUE,
    EMI_OVERDUE,
    EMI_PAID,
    EMI_UPCOMING,
    STATUS_FULL,
    STATUS_NEAR,
    STATUS_OVER,
    STATUS_UNBUDGETED,
    STATUS_WITHIN,
)

register = template.Library()


@register.filter
def inr(value):
    return format_inr(value)


_COMPARE_CLASSES = {
    COMPARE_WITHIN: ("pill pill-success", "bar-success"),
    COMPARE_NEAR: ("pill pill-warning", "bar-warning"),
    COMPARE_OVER: ("pill pill-danger", "bar-danger"),
    COMPARE_NOT_SET: ("pill pill-muted", "bar-muted"),
}


@register.filter
def compare_badge(status):
    """Dashboard comparison status: green / amber / red / grey."""
    return _COMPARE_CLASSES.get(status, _COMPARE_CLASSES[COMPARE_NOT_SET])[0]


@register.filter
def compare_bar(status):
    return _COMPARE_CLASSES.get(status, _COMPARE_CLASSES[COMPARE_NOT_SET])[1]


@register.filter
def absval(value):
    try:
        return abs(value)
    except TypeError:
        return value


@register.filter
def inr_whole(value):
    """INR without paise, for headline figures. Display only; stored values are unchanged."""
    text = format_inr(value)
    return text[:-3] if text.endswith(".00") else text


@register.filter
def status_badge(status):
    mapping = {
        STATUS_WITHIN: "pill pill-success",
        STATUS_NEAR: "pill pill-warning",
        STATUS_FULL: "pill pill-info",
        STATUS_OVER: "pill pill-danger",
        STATUS_UNBUDGETED: "pill pill-muted",
    }
    return mapping.get(status, "pill pill-muted")


@register.filter
def budget_bar(status):
    """Progress-bar colour class that mirrors the budget status computed in services."""
    mapping = {
        STATUS_WITHIN: "bar-success",
        STATUS_NEAR: "bar-warning",
        STATUS_FULL: "bar-full",
        STATUS_OVER: "bar-danger",
        STATUS_UNBUDGETED: "bar-muted",
    }
    return mapping.get(status, "bar-muted")


@register.filter
def bar_width(value):
    """Clamp a utilisation percentage to 0-100 for a progress-bar width."""
    try:
        pct = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return 0
    if pct < 0:
        return 0
    if pct > 100:
        return 100
    return int(pct.to_integral_value())


@register.filter
def pct0(value):
    """Round a percentage for display (e.g. 89.6 -> 90)."""
    try:
        return int(Decimal(str(value)).to_integral_value())
    except (InvalidOperation, TypeError, ValueError):
        return value


@register.filter
def emi_badge(state):
    mapping = {
        EMI_PAID: "pill pill-success",
        EMI_DUE: "pill pill-warning",
        EMI_OVERDUE: "pill pill-danger",
        EMI_UPCOMING: "pill pill-muted",
        INSTALLMENT_PARTLY_PAID: "pill pill-info",
        DEBT_SETTLED: "pill pill-success",
        DEBT_OPEN: "pill pill-info",
        CARD_NO_DUES: "pill pill-muted",
        LIMIT_OK: "pill pill-success",
        LIMIT_NEAR: "pill pill-warning",
        LIMIT_OVER: "pill pill-danger",
    }
    return mapping.get(state, "pill pill-muted")


_CATEGORY_ICONS = [
    (("salar", "wage", "payroll", "staff"), "briefcase"),
    (("rent",), "house"),
    (("electric", "power"), "zap"),
    (("water",), "droplet"),
    (("internet", "telephone", "mobile", "phone"), "wifi"),
    (("fuel", "petrol", "diesel"), "fuel"),
    (("vehicle", "transport", "travel", "delivery"), "truck"),
    (("packag",), "package"),
    (("marketing", "advert", "promotion"), "megaphone"),
    (("website", "hosting", "domain"), "globe"),
    (("software", "subscription", "saas"), "app-window"),
    (("supplies", "stationery"), "paperclip"),
    (("repair", "maintenance"), "wrench"),
    (("bank",), "landmark"),
    (("emi", "loan"), "hand-coins"),
    (("food", "dining", "grocer"), "utensils"),
    (("medical", "health"), "heart-pulse"),
    (("education", "school"), "graduation-cap"),
    (("shopping",), "shopping-bag"),
    (("entertain",), "clapperboard"),
    (("family", "gift"), "gift"),
    (("utilit", "bill"), "receipt"),
    (("sales",), "shopping-cart"),
    (("service", "consult"), "handshake"),
    (("commission",), "percent"),
    (("interest",), "trending-up"),
    (("income",), "wallet"),
]


@register.filter
def category_icon(name):
    """Pick a Lucide icon name from a category's name. Purely decorative."""
    text = str(name or "").lower()
    for keywords, icon in _CATEGORY_ICONS:
        if any(word in text for word in keywords):
            return icon
    return "tag"


@register.filter
def account_icon(account_type):
    return {
        "bank": "landmark",
        "cash": "wallet",
        "petty_cash": "coins",
        "upi": "smartphone",
    }.get(account_type, "wallet")


@register.filter
def last4(value):
    digits = "".join(ch for ch in str(value or "") if ch.isalnum())
    return digits[-4:] if digits else ""


@register.filter
def initials(user):
    name = ""
    if hasattr(user, "get_full_name"):
        name = user.get_full_name() or user.get_username()
    else:
        name = str(user or "")
    parts = [p for p in name.replace(".", " ").replace("_", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


@register.simple_tag(takes_context=True)
def qs_replace(context, **kwargs):
    """Current query string with some keys replaced, e.g. {% qs_replace page=2 %}."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return params.urlencode()
