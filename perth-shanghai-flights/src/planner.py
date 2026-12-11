"""Core date planner for WA school holidays and split traveler groups."""

from __future__ import annotations

from datetime import date, timedelta

from .models import (
    AppConfig,
    HolidayWindow,
    ScanPlan,
    ScanPlanItem,
    SkippedHolidayItem,
    TravelerGroup,
)


def compute_core_dates(
    holiday: HolidayWindow,
    group: TravelerGroup,
    return_buffer_days: int = 1,
) -> tuple[date, date, int]:
    """Compute the single core (outbound_date, return_date, stay_nights) pair for a holiday & group.

    Rules:
    - If holiday.allow_early_depart is False (e.g., Summer Jan-only to avoid Christmas),
      negative depart_offset_days are clamped to 0 so departure stays on holiday.start_date.
    - Stay nights start from group.preferred_stay_nights, clamped to fit within
      [holiday.end_date - return_buffer_days] (and if needed holiday.end_date),
      while strictly respecting [group.min_stay_nights, group.max_stay_nights].
    """
    effective_offset = group.depart_offset_days
    if not holiday.allow_early_depart and effective_offset < 0:
        effective_offset = 0

    outbound = holiday.start_date + timedelta(days=effective_offset)

    # Latest comfortable return date leaves return_buffer_days before school resumes
    latest_buffered_return = holiday.end_date - timedelta(days=max(0, return_buffer_days))
    max_nights_buffered = (latest_buffered_return - outbound).days
    max_nights_hard = (holiday.end_date - outbound).days

    target_nights = group.preferred_stay_nights
    if max_nights_buffered >= group.min_stay_nights:
        stay_nights = min(target_nights, group.max_stay_nights, max_nights_buffered)
        stay_nights = max(stay_nights, group.min_stay_nights)
    elif max_nights_hard >= group.min_stay_nights:
        stay_nights = min(target_nights, group.max_stay_nights, max_nights_hard)
        stay_nights = max(stay_nights, group.min_stay_nights)
    else:
        # Fallback if a custom window is unusually short
        stay_nights = group.min_stay_nights

    return_date = outbound + timedelta(days=stay_nights)
    return outbound, return_date, stay_nights


def build_scan_plan(
    config: AppConfig,
    reference_date: date,
    holiday_ids: set[str] | None = None,
    group_ids: set[str] | None = None,
) -> ScanPlan:
    """Build the credit-bounded monthly scan plan for upcoming WA school holidays."""
    items: list[ScanPlanItem] = []
    skipped: list[SkippedHolidayItem] = []

    credits_per_pair_max = 1 + (config.scan.verify_top_k if config.scan.verify_return_leg else 0)

    for holiday in config.holidays:
        if holiday_ids and holiday.id not in holiday_ids:
            continue

        for group in config.traveler_groups:
            if group_ids and group.id not in group_ids:
                continue

            outbound, return_dt, stay_nights = compute_core_dates(
                holiday=holiday,
                group=group,
                return_buffer_days=config.scan.return_buffer_days,
            )
            advance_days = (outbound - reference_date).days

            if advance_days < 0:
                skipped.append(
                    SkippedHolidayItem(
                        holiday=holiday,
                        group=group,
                        outbound_date=outbound,
                        return_date=return_dt,
                        advance_days=advance_days,
                        reason="已过期 (depart_date < today)",
                    )
                )
                continue

            if advance_days < config.scan.min_advance_days:
                skipped.append(
                    SkippedHolidayItem(
                        holiday=holiday,
                        group=group,
                        outbound_date=outbound,
                        return_date=return_dt,
                        advance_days=advance_days,
                        reason=f"距出发不足 {config.scan.min_advance_days} 天 (仅 {advance_days} 天)",
                    )
                )
                continue

            if advance_days > config.scan.max_advance_days:
                skipped.append(
                    SkippedHolidayItem(
                        holiday=holiday,
                        group=group,
                        outbound_date=outbound,
                        return_date=return_dt,
                        advance_days=advance_days,
                        reason=f"超出提前 {config.scan.max_advance_days} 天可售窗口 ({advance_days} 天)",
                    )
                )
                continue

            items.append(
                ScanPlanItem(
                    holiday=holiday,
                    group=group,
                    outbound_date=outbound,
                    return_date=return_dt,
                    stay_nights=stay_nights,
                    advance_days=advance_days,
                    estimated_max_credits=credits_per_pair_max,
                )
            )

    est_min = len(items)  # If no valid outbound found, only 1 call per pair
    est_max = sum(item.estimated_max_credits for item in items)

    return ScanPlan(
        reference_date=reference_date,
        items=tuple(items),
        skipped=tuple(skipped),
        estimated_min_credits=est_min,
        estimated_max_credits=est_max,
        max_credits_per_run=config.scan.max_credits_per_run,
    )
