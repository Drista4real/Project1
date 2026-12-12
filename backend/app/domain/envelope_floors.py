"""Shared daily envelope limits for purchase and goal plans."""

from collections.abc import Iterable
from decimal import Decimal

from app.domain.budget_models import GROUP_PILLARS, EnvelopeCapacity, quantize_money


def groups_by_pillar(keys: Iterable[str]) -> dict[str, list[str]]:
    """Preserve allocation order: the last group receives rounding remainders."""
    pillars: dict[str, list[str]] = {}
    for key in keys:
        pillars.setdefault(GROUP_PILLARS[key], []).append(key)
    return pillars


def daily_pillar_floors(
    capacity: dict[str, EnvelopeCapacity], duration_days: int
) -> dict[str, Decimal]:
    """Convert monthly envelope limits into daily floors per pillar.

    A pillar whose categories carry limits is funded: the engine may not cut it
    below those limits, so it may never be zeroed. Without a configured parent
    there is no implicit cap derived from the category limits themselves.
    """
    floors: dict[str, Decimal] = {}
    for pillar, entry in capacity.items():
        if entry.funded:
            floors[pillar] = quantize_money(entry.category_limit_total / duration_days)
        else:
            floors[pillar] = Decimal("0")
    return floors


def daily_group_floors(
    current: dict[str, Decimal], floors: dict[str, Decimal]
) -> dict[str, Decimal]:
    """Spread a pillar floor over its groups proportionally to current shares."""
    group_floors: dict[str, Decimal] = {}
    for pillar, members in groups_by_pillar(current).items():
        floor = floors.get(pillar, Decimal("0"))
        member_total = sum((current[key] for key in members), Decimal("0"))
        if floor <= 0 or member_total <= 0:
            for key in members:
                group_floors[key] = Decimal("0")
            continue
        allocated = Decimal("0")
        for key in members[:-1]:
            share = quantize_money(floor * current[key] / member_total)
            group_floors[key] = share
            allocated += share
        group_floors[members[-1]] = quantize_money(floor - allocated)
    return group_floors
