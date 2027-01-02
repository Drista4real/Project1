"""Which recurring items of a month are settled by the ledger (ADR 0022).

Nothing records that a recurring item was paid, so it is derived on every
read by matching ledger entries to the item's due dates. The result is only
read by the month-end forecast; it never writes a marker on a transaction.
"""

import re
import unicodedata
from calendar import monthrange
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import product
from typing import Literal

Frequency = Literal["daily", "weekly", "biweekly", "monthly", "quarterly", "yearly"]

_STEP_DAYS = {"daily": 1, "weekly": 7, "biweekly": 14}
_STEP_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


@dataclass(frozen=True)
class RecurringItem:
    """An active recurring income or expense of the owner."""

    id: int
    description: str
    amount: Decimal
    category_id: int | None
    frequency: Frequency
    start_date: date
    next_date: date
    end_date: date | None = None


@dataclass(frozen=True)
class LedgerEntry:
    """A recorded income or expense on its Vietnam calendar day."""

    id: int
    amount: Decimal
    day: date
    category_id: int | None = None
    notes: tuple[str, ...] = ()
    marked_fixed: bool = False


#: An income matched by its category alone must reach this share of the item,
#: so a small bonus does not stand for the salary it shares a category with.
MIN_CATEGORY_MATCH_SHARE = Decimal("0.5")

#: Whether an entry may settle a due date of an item.
MatchRule = Callable[[RecurringItem, LedgerEntry], bool]


@dataclass(frozen=True)
class MonthSettlement:
    """The entries of one month that settle a recurring item."""

    entry_ids: frozenset[int]
    #: How many due dates since its start each item has settled, by item id.
    settled: dict[int, int]


def month_bounds(day: date) -> tuple[date, date]:
    """The first and the last day of the month of ``day``."""
    return day.replace(day=1), day.replace(day=monthrange(day.year, day.month)[1])


def due_dates(item: RecurringItem, month: date) -> list[date]:
    """The item's due dates in the month of ``month``, earliest first.

    ``next_date`` only moves when the user edits it, so the schedule is
    repeated from it in both directions, before ``start_date`` too: the bill
    was often paid before the user entered it here. A day the month lacks
    falls on the month's last day.
    """
    first, last = month_bounds(month)
    if item.frequency in _STEP_DAYS:
        step = _STEP_DAYS[item.frequency]
        day = first + timedelta(days=(item.next_date - first).days % step)
        dates = []
        while day <= last:
            dates.append(day)
            day += timedelta(days=step)
    else:
        months_apart = (
            (first.year - item.next_date.year) * 12
            + first.month
            - item.next_date.month
        )
        due = months_apart % _STEP_MONTHS[item.frequency] == 0
        dates = [first.replace(day=min(item.next_date.day, last.day))] if due else []
    return [day for day in dates if item.end_date is None or day <= item.end_date]


def _words(text: str) -> str:
    """Lower-case words without Vietnamese marks, one space between them."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    plain = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
    return " ".join(re.findall(r"[a-z0-9]+", plain))


def _same_amount_and_kind(item: RecurringItem, entry: LedgerEntry) -> bool:
    """The exact amount, with the category, the marker or the name agreeing."""
    if entry.amount != item.amount:
        return False
    if entry.marked_fixed or _same_category(item, entry):
        return True
    name = _words(item.description)
    return bool(name) and any(f" {name} " in f" {_words(n)} " for n in entry.notes)


def _same_name(item: RecurringItem, entry: LedgerEntry) -> bool:
    """The note is exactly the item's name; a bill's amount may vary."""
    name = _words(item.description)
    return bool(name) and any(_words(note) == name for note in entry.notes)


def _same_category(item: RecurringItem, entry: LedgerEntry) -> bool:
    """Both have a category and it is the same one."""
    return item.category_id is not None and entry.category_id == item.category_id


def _same_category_and_scale(item: RecurringItem, entry: LedgerEntry) -> bool:
    """The same category and an amount of the item's order of size."""
    return (
        _same_category(item, entry)
        and entry.amount >= item.amount * MIN_CATEGORY_MATCH_SHARE
    )


def _dates_since_start(item: RecurringItem, month: date) -> list[date]:
    """The month's due dates that exist for the user, from the start date on."""
    return [day for day in due_dates(item, month) if day >= item.start_date]


def _claim(
    items: list[RecurringItem],
    entries: list[LedgerEntry],
    rules: list[MatchRule],
    room: dict[int, int],
    taken: set[int],
    *,
    since_start: bool,
) -> dict[int, int]:
    """Take entries on one side of each item's start, up to the item's room.

    The ids are added to ``taken``; the result counts them by item id.
    """
    claimed = dict.fromkeys(room, 0)
    for matches, item in product(rules, items):
        found = [
            entry.id
            for entry in entries
            if entry.id not in taken
            and (entry.day >= item.start_date) is since_start
            and matches(item, entry)
        ][: room[item.id] - claimed[item.id]]
        taken.update(found)
        claimed[item.id] += len(found)
    return claimed


def settle_month(
    items: Iterable[RecurringItem],
    entries: Iterable[LedgerEntry],
    month: date,
    *,
    by_category: bool = False,
) -> MonthSettlement:
    """Match the entries of one month to the items due in it.

    An entry settles at most one due date and an item takes at most as many
    entries as it has due dates in the month. The stricter rule goes first,
    so an entry with the exact amount is not taken by another item's name.
    ``by_category`` lets the category with a large enough amount match; it is
    for income, where a missed match counts the same money twice. The larger
    item chooses first, so a salary does not settle a small bonus.

    Entries before the item's start are still that item, so they stay out of
    flexible spending, but they settle none of the dates since the start.
    """
    first, last = month_bounds(month)
    free = sorted(
        (entry for entry in entries if first <= entry.day <= last),
        key=lambda entry: (entry.day, entry.id),
    )
    ordered = sorted(items, key=lambda item: (-item.amount, item.id))
    rules = [_same_amount_and_kind, _same_name]
    if by_category:
        rules.append(_same_category_and_scale)
    taken: set[int] = set()
    since_start = {item.id: len(_dates_since_start(item, month)) for item in ordered}
    settled = _claim(ordered, free, rules, since_start, taken, since_start=True)
    before_start = {
        item.id: len(due_dates(item, month)) - settled[item.id] for item in ordered
    }
    _claim(ordered, free, rules, before_start, taken, since_start=False)
    return MonthSettlement(entry_ids=frozenset(taken), settled=settled)


def _open_dates(item: RecurringItem, settled: int, today: date) -> list[date]:
    """This month's due dates no entry settles, the earliest settled first.

    A date before ``next_date`` is closed: the user moved the item past it.
    """
    return [
        day
        for day in _dates_since_start(item, today)[settled:]
        if day >= item.next_date
    ]


def unpaid_expenses(
    items: Iterable[RecurringItem], settlement: MonthSettlement, today: date
) -> Decimal:
    """Money still owed this month for recurring expenses.

    An overdue item is still owed, but only its latest overdue date counts:
    a daily item nobody records must not pile up as debt.
    """
    total = Decimal(0)
    for item in items:
        dates = _open_dates(item, settlement.settled[item.id], today)
        overdue = [day for day in dates if day < today]
        total += item.amount * (len(dates) - len(overdue) + min(len(overdue), 1))
    return total


def expected_income(
    items: Iterable[RecurringItem], settlement: MonthSettlement, today: date
) -> Decimal:
    """Recurring income still to come this month, today included.

    An income whose day has passed is not expected any more: it may already
    be in the wallet balance, and counting it again would promise too much.
    """
    total = Decimal(0)
    for item in items:
        dates = _open_dates(item, settlement.settled[item.id], today)
        total += item.amount * sum(day >= today for day in dates)
    return total
