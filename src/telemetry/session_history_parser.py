import struct

# Размеры структур F1 2025
PACKET_SIZE = 1460
HEADER_SIZE = 29
LAP_HISTORY_SIZE = 14
MAX_LAPS = 100

# Начало массива истории кругов
LAPS_OFFSET = HEADER_SIZE + 7

# Формат одной записи LapHistoryData
LAP_FORMAT = "<IHBHBHBB"

def parse_session_history(data):
    """
    Разбирает Session History Packet (ID 11).

    Получает официальное время круга,
    времена трёх секторов и флаги их действительности.
    """

    # Проверяем размер пакета
    if len(data) != PACKET_SIZE:
        return None

    # Проверяем год формата и идентификатор пакета
    packet_format = struct.unpack_from("<H", data, 0)[0]
    packet_id = data[6]

    if packet_format != 2025 or packet_id != 11:
        return None

    # Уникальный идентификатор игровой сессии
    session_uid = struct.unpack_from("<Q", data, 7)[0]

    # Индекс автомобиля игрока из заголовка
    player_index = data[27]

    # Индекс автомобиля, которому принадлежит история
    car_index = data[29]

    # Пока анализируем только собственный автомобиль
    if car_index != player_index:
        return None

    # Количество записей кругов
    num_laps = data[30]

    if num_laps > MAX_LAPS:
        return None

    # Номера лучших результатов
    best_lap_number = data[32]
    best_sector1_lap = data[33]
    best_sector2_lap = data[34]
    best_sector3_lap = data[35]

    laps = []

    for index in range(num_laps):

        # Вычисляем адрес очередного круга
        offset = LAPS_OFFSET + index * LAP_HISTORY_SIZE

        (
            lap_time_ms,
            s1_ms,
            s1_minutes,
            s2_ms,
            s2_minutes,
            s3_ms,
            s3_minutes,
            validity_flags,
        ) = struct.unpack_from(
            LAP_FORMAT, data, offset
        )

        # Складываем минуты и миллисекунды
        # для получения времени секторов в секундах
        sector1 = s1_minutes * 60 + s1_ms / 1000
        sector2 = s2_minutes * 60 + s2_ms / 1000
        sector3 = s3_minutes * 60 + s3_ms / 1000

        # Нулевые времена означают отсутствие результата
        lap_time = (
            lap_time_ms / 1000
            if lap_time_ms > 0 else None
        )

        # Проверяем отдельные биты действительности
        lap_valid = bool(validity_flags & 0x01)
        sector1_valid = bool(validity_flags & 0x02)
        sector2_valid = bool(validity_flags & 0x04)
        sector3_valid = bool(validity_flags & 0x08)

        laps.append({
            "lap_number": index + 1,
            "lap_time_s": lap_time,
            "sector1_time_s": (
                sector1 if sector1 > 0 else None
            ),
            "sector2_time_s": (
                sector2 if sector2 > 0 else None
            ),
            "sector3_time_s": (
                sector3 if sector3 > 0 else None
            ),
            "lap_valid": lap_valid,
            "sector1_valid": sector1_valid,
            "sector2_valid": sector2_valid,
            "sector3_valid": sector3_valid,
        })

    return {
        "session_uid": session_uid,
        "car_index": car_index,
        "num_laps": num_laps,
        "best_lap_number": best_lap_number,
        "best_sector1_lap": best_sector1_lap,
        "best_sector2_lap": best_sector2_lap,
        "best_sector3_lap": best_sector3_lap,
        "laps": laps,
    }
