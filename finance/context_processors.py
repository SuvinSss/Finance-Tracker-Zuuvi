from django.utils.functional import cached_property

from .access import business_enabled
from .models import CompanySettings
from .period import MONTH_CHOICES, get_selected_period, month_name
from .services import EMI_DUE, budget_vs_actual, emi_reminders, year_choices


def company_settings(request):
    if not request.user.is_authenticated:
        return {}
    settings = CompanySettings.get_solo()
    return {"company": settings, "business_enabled": business_enabled(request.user)}


def selected_period(request):
    if not request.user.is_authenticated:
        return {}
    year, month = get_selected_period(request)
    return {
        "period_year": year,
        "period_month": month,
        "period_label": f"{month_name(month)} {year}",
        "period_short": f"{month_name(month)[:3]} {year}",
        "month_choices": MONTH_CHOICES,
        "year_choices": year_choices(),
    }


class _Alerts:
    """
    Notifications for the top bar and the sidebar budget card.

    Built only from existing service results (EMI reminders and budget warnings for the
    selected month). Evaluated lazily, on first access from a template.
    """

    def __init__(self, year, month):
        self.year = year
        self.month = month

    @cached_property
    def _bva(self):
        return budget_vs_actual(self.year, self.month)

    @cached_property
    def items(self):
        items = []
        emi = emi_reminders(self.year, self.month)
        for row in emi["overdue"]:
            items.append(
                {
                    "kind": "emi_overdue",
                    "title": f"{row['loan'].name} EMI overdue",
                    "detail": f"{row['emi_month']:%b %Y} · due {row['due_date']:%d %b %Y}",
                    "loan_id": row["loan"].pk,
                }
            )
        for row in emi["due_this_month"]:
            if row["state"] == EMI_DUE and not row["payment"]:
                items.append(
                    {
                        "kind": "emi_due",
                        "title": f"{row['loan'].name} EMI due",
                        "detail": f"Due {row['due_date']:%d %b %Y}",
                        "loan_id": row["loan"].pk,
                    }
                )
        for row in self._bva["warnings"]:
            items.append(
                {
                    "kind": "budget",
                    "title": f"{row['category']}: {row['status']}",
                    "detail": f"{row['utilization']}% of budget used",
                    "status": row["status"],
                }
            )
        return items

    @cached_property
    def count(self):
        return len(self.items)

    @cached_property
    def budget(self):
        """Overall budget usage for the sidebar card, or None when no budget is set."""
        bva = self._bva
        total = bva["total_budget"]
        if not total or total <= 0:
            return None
        used_pct = int(round(float(bva["total_actual"]) / float(total) * 100))
        return {
            "total": total,
            "actual": bva["total_actual"],
            "remaining": bva["remaining_budget"],
            "used_pct": used_pct,
            "bar_pct": max(0, min(used_pct, 100)),
            "over": bva["remaining_budget"] < 0,
        }


def alerts(request):
    if not request.user.is_authenticated:
        return {}
    year, month = get_selected_period(request)
    if not business_enabled(request.user):
        return {}
    return {"alerts": _Alerts(year, month)}
