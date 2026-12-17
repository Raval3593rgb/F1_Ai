"""Временные признаки сегментов CSV без обращения к официальным результатам."""

import math

from analysis.lap_completeness import CLOCK_DRIFT_S, MAX_GAP_S, START_TIMER_S


def _value(raw):
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _extract(segment, end, status):
    errors, warnings = set(), set()
    boundaries = {1: None, 2: None}
    first = last = previous_time = previous_sector = None
    anchor = None
    min_offset = math.inf
    rows = segment["rows"]

    for index, row in enumerate(rows):
        timer = _value(row.get("lap_time_s"))
        recorded = _value(row.get("time_s"))
        sector = _value(row.get("sector"))
        if sector not in (1, 2, 3):
            sector = None
            warnings.add("missing_sector")
        else:
            # Порядок секторов проверяем даже в строках без времени.
            if previous_sector is not None and sector - previous_sector not in (0, 1):
                errors.add("sector_order")
            previous_sector = sector

        if timer is None:
            if index in (0, len(rows) - 1):
                errors.add("missing_edge_timer")
            warnings.add("missing_timer")
            continue
        if first is None:
            first = timer
        if last is not None:
            if timer < last:
                errors.add("timer_reset")
            elif timer - last > MAX_GAP_S:
                errors.add("game_time_gap")
        last = timer

        if recorded is None:
            warnings.add("missing_recording_time")
        else:
            if previous_time is not None:
                if recorded < previous_time:
                    errors.add("recording_time_reversed")
                elif recorded - previous_time > MAX_GAP_S:
                    warnings.add("recording_gap_or_pause")
            previous_time = recorded
            offset = timer - recorded
            min_offset = min(min_offset, offset)
            if offset - min_offset > CLOCK_DRIFT_S + 1e-9:
                errors.add("clock_drift")

        if sector is None:
            continue
        if anchor is not None and sector == anchor[0] + 1:
            key, lower, lower_time = anchor
            # Обе границы измеряются от старта круга, вторая соответствует S1 + S2.
            if recorded is None or lower_time is None:
                errors.add(f"s{key}_missing_clock")
            elif timer <= lower or recorded <= lower_time:
                errors.add(f"s{key}_ambiguous")
            elif timer - lower > MAX_GAP_S:
                errors.add(f"s{key}_gap")
            else:
                if recorded - lower_time > MAX_GAP_S:
                    warnings.add(f"s{key}_recording_gap_or_pause")
                boundaries[key] = (lower, timer)
        anchor = (int(sector), timer, recorded)

    # После сброса или возврата в предыдущий сектор нельзя выбирать одну из попыток.
    clock_errors = {"timer_reset", "clock_drift", "recording_time_reversed"}
    if errors.intersection(clock_errors | {"sector_order"}):
        boundaries = {1: None, 2: None}
    for key, interval in boundaries.items():
        if interval is None:
            errors.add(f"s{key}_boundary_unavailable")

    duration = None
    if first is None:
        errors.add("no_game_time")
    elif "timer_reset" not in errors:
        duration = last - first
        if duration == 0:
            errors.add("no_timer_progress")

    if segment.get("start_reason") not in ("timed_start", "finish"):
        errors.add("unconfirmed_start")
    elif first is not None and first > START_TIMER_S:
        errors.add("late_first_sample")
    finish = end == "finish"
    if not finish:
        errors.add("unconfirmed_finish")
    if status is not None and status != "COMPLETE":
        errors.add(f"completeness_{status.lower()}")

    return {
        "lap_id": segment["lap_id"],
        "sector1_boundary_interval_s": boundaries[1],
        "sector2_boundary_interval_s": boundaries[2],
        "first_lap_time_s": first,
        "last_lap_time_s": last,
        "observed_duration_s": duration,
        "finish_confirmed": finish,
        "features_valid": not errors,
        "reasons": sorted(errors | warnings),
    }


def extract_lap_time_features(segments, completeness=None):
    """Извлекает интервалы (нижняя, верхняя) и наблюдаемую длительность по lap_time_s.

    finish_confirmed описывает правую границу. features_valid требует обе границы
    и оба перехода. Переданные результаты полноты проверяются по lap_id.
    """
    statuses = {}
    if completeness is not None:
        for item in completeness:
            lap_id = item["lap_id"]
            statuses[lap_id] = ("AMBIGUOUS" if lap_id in statuses
                                else item.get("completion_status") or "UNKNOWN")

    results = []
    for index, segment in enumerate(segments):
        end = (segments[index + 1].get("start_reason")
               if index + 1 < len(segments) else "recording_end")
        status = None if completeness is None else statuses.get(segment["lap_id"], "MISSING")
        results.append(_extract(segment, end, status))
    return results
