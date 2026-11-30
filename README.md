# Zuuvi Finance Tracker

Internal web application for a small service-provider business to record income and expenses, set monthly category budgets, manage bank and cash accounts, and compare actual spending against the plan.

This is not a public customer website and it does not connect to real banks.

## What it answers

- How much is budgeted this month?
- How much has been spent so far?
- How much budget remains?
- Which categories are overspent or near their limit?
- How much income has the business received?
- What are the current bank and cash balances?
- What is net cash flow (income − expenses)?
- Roughly how much is needed to run the business next month? (this month’s expense budget, or actual expenses if no budget exists)

**Remaining budget is not cash in the bank.** The dashboard shows those two figures separately.

## Requirements

- Python 3.12 or later (tested with Python 3.14)
- Django 6.1

## Install and run locally

```bash
cd "c:\Arun\Work Zuuvi\Zuuvi Finance Tracker"
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_defaults --username YOUR_ADMIN_USERNAME
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) and sign in with the administrator account.

Run `seed_defaults --username YOUR_ADMIN_USERNAME` to provision starter categories and both dashboards for the new superuser. Signup accounts get starter categories automatically. Add accounts and opening balances from the Business Dashboard.

## Run tests

```bash
python manage.py test finance
```

## Deploying (PythonAnywhere)

Production runs on a free PythonAnywhere account (`https://<username>.pythonanywhere.com`) using SQLite on PythonAnywhere's disk. Uploaded receipts live in `media/` next to the database and are downloaded through the owner-checked transaction receipt endpoint. Remove any `/media/` mapping and keep `MEDIA_ROOT` outside all web server or CDN public paths.

Production settings come from the WSGI file on PythonAnywhere, which loads `~/.zuuvi_env` (holds `DJANGO_SECRET_KEY`, never committed) and sets `DJANGO_DEBUG=False` and `DJANGO_ALLOWED_HOSTS`. "Force HTTPS" is switched on in the Web tab.

**Release an update:** push to `main` on GitHub, then in a PythonAnywhere Bash console run:

```bash
bash ~/Finance-Tracker-Zuuvi/scripts/deploy_pythonanywhere.sh
```

It pulls the code, installs requirements, runs migrations and `collectstatic`, and reloads the site.

**Every 3 months** (free plan): open the Web tab and click "Run until 3 months from today", or the site is paused.

**Backups:** download `db.sqlite3` (and `media/`) from the Files tab now and then.

Git workflow: work on a `feature/<name>` branch, run the tests, then merge into `main` and run the deploy script. To roll back, `git revert` the change, push, and deploy again.

## Upgrade a legacy database and enable public signup

1. Put the app in maintenance mode and stop writes. Back up SQLite with its backup API or take a consistent database snapshot, and make a separate copy of the private receipt directory. Verify both backups can be restored. Rehearse on copies first. To restore, stop writes again and restore the matching database and receipt snapshots with the previous application version.
2. Set `ZUUVI_LEGACY_OWNER` to the existing active owner's exact username, then run `python manage.py migrate`. Keep `0009_reminder` recorded as applied if it was already applied. Blank legacy email addresses are allowed. Resolve any case-insensitive duplicate nonblank addresses explicitly before retrying. The migration validates the owner and email addresses before assigning finance rows.
3. Reconcile row counts, IDs, balances and reminder data with the backup. As the owner, verify both dashboards and an existing receipt download. As a second account, confirm that same receipt endpoint returns 404. Confirm requests to the old raw receipt URL are blocked by the host even when signed in.
4. Set the canonical HTTPS `TRACKER_PUBLIC_URL`, `TRACKER_FROM_EMAIL`, `TRACKER_SMTP_HOST`, `TRACKER_SMTP_PORT`, and provider credentials via `TRACKER_SMTP_USERNAME` and `TRACKER_SMTP_PASSWORD`. STARTTLS defaults on. For implicit TLS set `TRACKER_SMTP_TLS=0` and `TRACKER_SMTP_SSL=1`.
5. Leave `TRACKER_PUBLIC_SIGNUP` unset. From the management shell run `python manage.py create_pending_tracker_account --username TEST_USERNAME --name "Activation Test" --email TEST_EMAIL`. The command prompts for a password. Check the delivered email, open the link, confirm on the verification page, then sign in. If delivery fails, correct the mail configuration and use **Resend activation email**.
6. After those checks pass, set `TRACKER_PUBLIC_SIGNUP=1` and reload the app. Clearing the setting closes registration. Pending accounts can still confirm an existing link or request a new one.

## Business rules

1. Budgets apply to **expense** categories for a calendar month and year. Only one budget per category per month.
2. Only **debit** operating transactions on expense categories count toward expense budgets and expense totals.
3. Only **credit** operating transactions on income categories count toward income totals.
4. **Internal transfers** create a paired debit and credit on two accounts. They change account balances but do **not** count as income, expense, or budget activity.
5. Account current balance:

   `Opening balance + credits on/after the opening-balance date − debits on/after that date`

   Transactions dated **before** the opening-balance date are excluded from the current balance. They are treated as already included in the opening balance. They still appear in the transaction list and still affect income/expense/budget reports if they fall in the selected month.
6. Editing or deleting a transaction (or transfer) recalculates totals from stored records. Nothing is cached as a hard-coded dashboard number.
7. Money is stored as `Decimal` with two decimal places, never as floating-point.
8. Transfers are saved in a database transaction so both legs succeed or fail together.
9. Pages except login require authentication. Forms use Django CSRF protection.
10. The selected month/year is stored in the session and reused on the dashboard, budgets, and reports.

### Loans & EMI

- Track loans the business has taken (Loans & EMI page). Each loan has an EMI amount, due day (1–28), first EMI month, and number of EMIs.
- Recording an EMI payment creates a normal **debit** transaction in the **Loan EMI** expense category, linked to the loan and EMI month. The **whole EMI counts as an expense** and against the Loan EMI budget, and it reduces the paying account's balance.
- Each EMI month can be paid only once. Deleting the EMI transaction reopens that month.
- Remaining payable = remaining EMIs × EMI amount. Loan disbursement (money received) is not recorded.
- An EMI is **Overdue** when its due date has passed with no payment, and **Due** when it falls in the current month. The dashboard lists overdue EMIs, EMIs for the selected month, and total remaining EMIs.
- A loan with payments is closed (deactivated) instead of deleted.

### Budget status

- Within Budget: below the warning threshold (default 90%)
- Near Limit: from the warning threshold up to but not including 100%
- Fully Used: exactly 100%
- Overspent: above 100%

Unbudgeted expense categories still appear, with status **No Budget**, so spending is not hidden.

## Manual testing checklist

- [ ] Unauthenticated visit to `/` redirects to login
- [ ] Wrong password shows a clear error; correct password opens the dashboard
- [ ] Logout returns to the login page
- [ ] Seeded categories and accounts appear
- [ ] Add a credit (income) and a debit (expense); dashboard income, expenses, and net cash flow update
- [ ] Expense category cannot be used on a credit; income category cannot be used on a debit
- [ ] Zero or negative amounts are rejected
- [ ] Create October budgets for several categories; table shows remaining amount and status
- [ ] Duplicate budget for the same category and month is rejected
- [ ] Spend past 90% (Near Limit), exactly 100% (Fully Used), and over 100% (Overspent)
- [ ] An expense with no budget still shows as No Budget
- [ ] Transfer from SBI to HDFC changes both balances and does not change income/expense/budget
- [ ] Edit and delete a transaction; balances and budget remaining update
- [ ] Transaction search, date range, type, category, account, sort, and pagination work
- [ ] Category used by a transaction cannot be deleted; it is deactivated
- [ ] Reports match the dashboard for the same month; CSV downloads open
- [ ] Settings: company name and 90% warning threshold affect the UI
- [ ] Layout is usable on a phone-width window (sidebar stacks)

## Project layout

- `config/` — Django project settings and URLs
- `finance/` — models, forms, calculation services, views, tests
- `templates/` — Django templates (Bootstrap 5)
- `static/css/app.css` — layout and dashboard styling
- `media/` — optional receipt uploads (local only)

Do not collect bank passwords, OTPs, or PINs. Receipt uploads are optional and limited to common document/image types up to 5 MB.
