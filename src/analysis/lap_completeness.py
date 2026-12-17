"""Полнота сегментов телеметрии без привязки к Session History."""

import math

from analysis.lap_splitter import JITTER_M, MAX_SPEED_MPS, TIMER_DROP_S


# Допуски первой версии для границ, покрытия и пропуска пакетов.
EDGE_M = 50
MIN_COVERAGE = 0.98
MAX_GAP_S = 1.0
CLOCK_DRIFT_S = 0.25
START_TIMER_S = MAX_GAP_S + TIMER_DROP_S
BREAKS = {"distance_jump", "timer_reset"}


def _number(value):
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _coverage(intervals, length):
    """Объединяем интервалы, чтобы откат и повторный проезд не добавляли метры."""
    if length is None:
        return None
    covered = right = 0.0
    for start, end in sorted(intervals):
        end = min(length, end)
        covered += max(0.0, end - max(start, right))
        right = max(right, end)
    return min(1.0, covered / length)


def _measure(rows, length, start):
    points, sectors, intervals = [], [], []
    issues = set()
    min_offset = math.inf
    last_progress = None
    for index, row in enumerate(rows):
        distance = _number(row.get("lap_distance_m"))
        timer = _number(row.get("lap_time_s"))
        time = _number(row.get("time_s"))
        sector = _number(row.get("sector"))
        if distance is None or time is None or timer is None:
            if index in (0, len(rows) - 1):
                issues.add("missing_edge_sample")
            continue
        if time < 0 or timer < 0:
            issues.add("negative_time")
            continue
        if length and distance > length + JITTER_M:
            issues.add("outside_track")
        if sector in (1, 2, 3) and (not sectors or sectors[-1] != sector):
            sectors.append(int(sector))

        # Рост разницы от любого предыдущего минимума выявляет дрейф даже между паузами.
        offset = timer - time
        min_offset = min(min_offset, offset)
        if offset - min_offset > CLOCK_DRIFT_S + 1e-9:
            issues.add("clock_drift")

        # Один допуск на всю серию повторов. Нулевой таймер до старта допустим.
        if last_progress is None or timer > last_progress[0]:
            last_progress = (timer, distance)
        frozen_motion = (
            (last_progress[0] > 0 or start in ("timed_start", "finish"))
            and abs(distance - last_progress[1]) > JITTER_M
        )
        if frozen_motion:
            issues.add("frozen_timer_motion")

        if points:
            prev_distance, prev_timer, prev_time = points[-1]
            delta = distance - prev_distance
            elapsed = time - prev_time
            game = timer - prev_timer
            # При паузе время записи продолжает идти. На разгоне таймер равен нулю.
            step = elapsed if timer == prev_timer == 0 else min(elapsed, max(0, game))
            if game < -TIMER_DROP_S:
                issues.add("timer_reset")
            elif elapsed < 0 or game > elapsed + TIMER_DROP_S:
                issues.add("clock_conflict")
            elif abs(delta) > JITTER_M + MAX_SPEED_MPS * (elapsed if frozen_motion else step):
                issues.add("distance_jump")
            elif step > MAX_GAP_S or delta < -JITTER_M:
                issues.add("uncertain_gap")
            elif delta > 0 and not frozen_motion:
                intervals.append((prev_distance, distance))
        points.append((distance, timer, time))

    if len(points) < 2:
        issues.add("too_few_samples")
    if not sectors:
        issues.add("missing_sectors")
    elif any(b != a + 1 for a, b in zip(sectors, sectors[1:])):
        issues.add("sector_order")
    return points, sectors, _coverage(intervals, length), issues


def _classify(start, end, points, sectors, coverage, issues, length):
    # Причина следующего сегмента описывает правую границу текущего.
    if end in BREAKS or issues.intersection(BREAKS):
        return "INTERRUPTED", "attempt_broken"
    if length is None:
        return "UNVERIFIED", "missing_track_length"
    if issues:
        return "UNVERIFIED", "insufficient_continuity"
    if start not in ("recording_start", "timed_start", "finish"):
        return "UNVERIFIED", "uncertain_start"
    if end not in ("recording_end", "timed_start", "finish"):
        return "UNVERIFIED", "uncertain_end"

    first, initial, _ = points[0]
    last, final, _ = points[-1]
    edge = min(EDGE_M, length * 0.05)
    started = start in ("timed_start", "finish")
    near_finish = abs(length - last) <= edge and sectors[-1] == 3
    if started and not (
        -JITTER_M <= first <= edge and initial <= START_TIMER_S and sectors[0] == 1
    ):
        return "UNVERIFIED", "start_conflict"
    if end in ("finish", "timed_start") and not near_finish:
        return "UNVERIFIED", "finish_conflict"

    # Разгон до линии старта не является завершённым измеряемым кругом.
    if end == "timed_start":
        if not started and first > edge and initial == final == 0:
            return "PARTIAL_START", "run_up"
        return "UNVERIFIED", "no_finish"
    if final <= initial or last <= first:
        return "UNVERIFIED", "no_progress"
    if end == "finish":
        if not started:
            if first > edge:
                return "PARTIAL_START", "missing_start"
            return "UNVERIFIED", "unconfirmed_start"
        if sectors != [1, 2, 3]:
            return "UNVERIFIED", "missing_sector_transition"
        # Повторяющийся таймер не должен позволять проехать круг за доли секунды.
        if last - first > MAX_SPEED_MPS * (final - initial) + JITTER_M:
            return "UNVERIFIED", "implausible_duration"
        if coverage < MIN_COVERAGE:
            return "UNVERIFIED", "low_coverage"
        return "COMPLETE", "confirmed_boundaries"

    if last >= length - edge:
        return "UNVERIFIED", "unconfirmed_finish"
    if started:
        return "PARTIAL_END", "missing_end"
    if first > edge:
        return "PARTIAL_BOTH", "missing_both"
    return "UNVERIFIED", "unconfirmed_start"


def analyze_lap_completeness(segments, track_length=None):
    """Возвращает диагностику по порядку split_laps(), не изменяя сегменты."""
    length = _number(track_length)
    if length is not None and length <= 0:
        length = None

    results = []
    for index, segment in enumerate(segments):
        start = segment.get("start_reason")
        end = (segments[index + 1].get("start_reason")
               if index + 1 < len(segments) else "recording_end")
        points, sectors, coverage, issues = _measure(segment["rows"], length, start)
        status, reason = _classify(start, end, points, sectors, coverage, issues, length)
        results.append({
            "lap_id": segment["lap_id"],
            "completion_status": status,
            "start_reason": start,
            "end_reason": end,
            "coverage": coverage,
            "sectors": sectors,
            "usable_samples": len(points),
            "reasons": [reason, *sorted(issues)],
        })
    return results
