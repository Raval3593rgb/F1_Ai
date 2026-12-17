import csv
import math


# Допуски для дискретных измерений, а не параметры протокола UDP.
LINE_ZONE_M = 150
JITTER_M = 10
MAX_SPEED_MPS = 120
TIMER_DROP_S = 0.25


def _number(value):
    try:
        value = float(value)
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) else None


def _boundary(previous, current, length):
    """Причина начала нового сегмента или None при непрерывном движении."""
    before, after = previous["distance"], current["distance"]
    old_timer, timer = previous["timer"], current["timer"]
    reset = (
        old_timer is not None and timer is not None
        and 0 <= timer < old_timer - TIMER_DROP_S
    )
    if before is None or after is None:
        return "timer_reset" if reset else None

    elapsed = None
    if previous["time"] is not None and current["time"] is not None:
        elapsed = current["time"] - previous["time"]
    # Верхняя оценка пути с запасом на асинхронные пакеты Lap Data.
    limit = None
    if elapsed is not None and elapsed > 0:
        speed_limit = MAX_SPEED_MPS
        if previous["speed"] is not None and current["speed"] is not None:
            # Учитываем разгон и задержку между пакетами скорости и дистанции.
            speed = max(previous["speed"], current["speed"]) / 3.6
            speed_limit = min(speed_limit, max(0, speed) + 20 * elapsed)
        limit = JITTER_M + speed_limit * elapsed

    if (length is not None and before > after
            and abs(length - before) <= LINE_ZONE_M
            and abs(after) <= LINE_ZONE_M):
        travel = length - before + after
        if limit is None or elapsed > 1 or not -1 <= travel <= limit:
            return "suspect"
        if previous["sector"] != 3 or current["sector"] != 1:
            return "suspect"
        if timer is None or not 0 <= timer <= elapsed + TIMER_DROP_S:
            return "suspect"
        if reset:
            return "finish"
        # В Time Trial отсчёт может начаться после разгона с нулевым таймером.
        return "timed_start" if old_timer == 0 and timer > 0 else "suspect"

    delta = after - before
    if length is None and delta < -1000 and abs(after) <= LINE_ZONE_M:
        return "suspect"
    if reset:
        return "timer_reset"
    if limit is None:
        return "suspect" if abs(delta) > LINE_ZONE_M else None

    # Пауза в записи не означает, что машина двигалась всё это время.
    if old_timer is not None and timer is not None and timer > old_timer > 0:
        limit = min(limit, JITTER_M + MAX_SPEED_MPS * (timer - old_timer))
    if abs(delta) > limit:
        return "distance_jump"
    if delta < -LINE_ZONE_M:
        return "suspect"
    return None


def split_laps(csv_path, track_length=None):
    """Разделяет CSV на сегменты, сохраняя порядок и исходные строки."""
    length = _number(track_length)
    if length is not None and length <= 0:
        length = None

    segments = []
    previous = None
    with open(csv_path, newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            current = {
                "distance": _number(row.get("lap_distance_m")),
                "timer": _number(row.get("lap_time_s")),
                "time": _number(row.get("time_s")),
                "speed": _number(row.get("speed_kmh")),
                "sector": _number(row.get("sector")),
            }
            reason = "recording_start" if previous is None else _boundary(
                previous, current, length
            )
            if reason:
                segments.append({
                    "lap_id": len(segments) + 1,
                    "rows": [],
                    "start_reason": reason,
                })
            segments[-1]["rows"].append(row)
            # Короткий пропуск дистанции не должен скрывать переход через линию.
            if reason or current["distance"] is not None or previous["distance"] is None:
                previous = current
    return segments
