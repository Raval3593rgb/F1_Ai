"""Локальное сопоставление сегментов в порядке CSV с парными метаданными."""

from collections import Counter

FINISH_LIMIT_S = 0.150
SUM_LIMIT_S = 0.003
MAX_INTERVAL_S = 1.0
EPS = 1e-9
TIMES = ("lap_time_s", "sector1_time_s", "sector2_time_s", "sector3_time_s")


def _seconds(value):
    return type(value) in (float, int) and 0 <= value < float("inf")


def _index(items):
    result = {}
    for item in items or ():
        if isinstance(item, dict) and type(item.get("lap_id")) is int:
            key = item["lap_id"]
            result[key] = None if key in result else item
    return result


def _compatible(sources):
    # В обычном CSV идентификаторов нет. UID сравниваем без преобразования во float.
    for keys in (("session_uid", "uid"), ("player_index", "player_car_index", "car_index")):
        values = set()
        for source in sources:
            if not isinstance(source, dict):
                return False
            for key in keys:
                if key in source:
                    value = source[key]
                    if isinstance(value, str) and value.isdecimal():
                        value = value.lstrip("0") or "0"
                    elif type(value) is not int or value < 0:
                        return False
                    values.add(str(value))
        if len(values) > 1:
            return False
    return True


def _history(metadata, segments, checks, times):
    if not isinstance(metadata, dict):
        return [], "missing_metadata"
    history = metadata.get("lap_history")
    if not isinstance(history, dict) or not isinstance(history.get("laps"), list):
        return [], "missing_history"
    laps = history["laps"]
    sources = [metadata, metadata.get("session", {}), metadata.get("driver", {}), history]
    sources.extend(laps)
    for segment in segments:
        sources.append(segment)
        rows = segment.get("rows", [])
        if not isinstance(rows, (tuple, list)):
            return [], "invalid_rows"
        sources.extend(rows)
    sources.extend(item for item in (*checks.values(), *times.values()) if item)
    if not _compatible(sources):
        return [], "identity_conflict"
    complete = []
    previous = 0
    for lap in laps:
        number = lap.get("lap_number")
        if type(number) is not int or number <= previous:
            return [], "invalid_history_order"
        previous = number
        times = [lap.get(key) for key in TIMES]
        if any(t is None for t in times):
            continue
        if not all(_seconds(t) and t > 0 for t in times):
            return [], "invalid_official_time"
        if abs(times[0] - sum(times[1:])) > SUM_LIMIT_S + EPS:
            return [], "inconsistent_sector_sum"
        if type(lap.get("lap_valid")) is not bool:
            return [], "missing_validity"
        complete.append(lap)
    return complete, None if complete else "no_complete_history"


def _timing(features):
    if not features or features.get("features_valid") is not True:
        return None
    if features.get("finish_confirmed") is not True:
        return None
    last = features.get("last_lap_time_s")
    bounds = []
    for key in ("sector1_boundary_interval_s", "sector2_boundary_interval_s"):
        pair = features.get(key)
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return None
        if not all(map(_seconds, pair)) or not 0 < pair[1] - pair[0] <= MAX_INTERVAL_S:
            return None
        bounds.extend(pair)
    if _seconds(last) and bounds[1] <= bounds[2] and bounds[3] <= last:
        return (*bounds, last)
    return None


def _candidates(timing, laps):
    a, b, c, d, last = timing
    candidates, gaps = [], []
    for lap in laps:
        s1 = lap["sector1_time_s"]
        s12 = s1 + lap["sector2_time_s"]
        # Интервалы уже учитывают дискретность UDP. EPS нужен только для округления.
        gap1 = max(a - s1, s1 - b, 0.0)
        gap2 = max(c - s12, s12 - d, 0.0)
        gap3 = abs(lap["lap_time_s"] - last)
        gaps.append((gap1, gap2, gap3))
        if max(gap1, gap2) <= EPS and gap3 <= FINISH_LIMIT_S + EPS:
            candidates.append(lap)
    return candidates, gaps


def match_laps(segments, completeness, features, metadata=None):
    """Возвращает по одному решению на сегмент. Разность времени = официальное минус CSV."""
    segments = list(segments)
    checks, times = _index(completeness), _index(features)
    laps, problem = _history(metadata, segments, checks, times)
    counts = Counter(s.get("lap_id") for s in segments if type(s.get("lap_id")) is int)
    results, options = [], []
    for segment in segments:
        key = segment.get("lap_id")
        valid_id = type(key) is int and key > 0 and counts[key] == 1
        check = checks.get(key) if valid_id else None
        feature = times.get(key) if valid_id else None
        status = check.get("completion_status") if check else None
        result = dict(lap_id=key, match_status="INSUFFICIENT_DATA", reasons=[])
        results.append(result)
        candidates = []
        options.append(candidates)
        if status in ("PARTIAL_START", "PARTIAL_END", "PARTIAL_BOTH", "INTERRUPTED", "UNVERIFIED"):
            result.update(match_status="NOT_APPLICABLE", reasons=[status.lower()])
            continue
        timing = _timing(feature)
        if status != "COMPLETE" or timing is None:
            result["reasons"].append("missing_or_invalid_analysis")
        elif (segment.get("start_reason") not in ("finish", "timed_start")
              or not segment.get("rows") or check.get("end_reason") != "finish"
              or check.get("start_reason", segment["start_reason"]) != segment["start_reason"]):
            result["reasons"].append("contradictory_boundaries")
        elif problem:
            result["reasons"].append(problem)
        else:
            matches, gaps = _candidates(timing, laps)
            candidates.extend(matches)
            if not candidates:
                result.update(match_status="UNMATCHED", reasons=["timing_mismatch"])
                # Минимальные отклонения по отдельным признакам, без назначения круга.
                result["min_gaps_s"] = tuple(round(min(g), 9) for g in zip(*gaps))

    # Даже неоднозначная соседняя попытка может претендовать на тот же результат.
    for i, candidates in enumerate(options):
        if not candidates:
            continue
        result = results[i]
        if len(candidates) > 1:
            result.update(match_status="AMBIGUOUS", reasons=["multiple_candidates"])
            continue
        lap = candidates[0]
        number = lap["lap_number"]
        if any((j < i and other["lap_number"] >= number) or
               (j > i and other["lap_number"] <= number)
               for j, group in enumerate(options) for other in group):
            result.update(match_status="AMBIGUOUS", reasons=["assignment_or_order_conflict"])
            continue
        delta = lap["lap_time_s"] - times[result["lap_id"]]["last_lap_time_s"]
        result.update(match_status="MATCHED", official_lap_number=number,
                      official_lap_time_s=lap["lap_time_s"], lap_valid=lap["lap_valid"],
                      time_delta_s=round(delta, 9), reasons=["unique_timing_match"])
        for field in TIMES[1:]:
            result[field] = lap[field]
    return results
