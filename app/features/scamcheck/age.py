"""Примерный год регистрации по числовому id. Telegram дату не отдаёт.

Таблица ОРИЕНТИРОВОЧНАЯ (id, десятичный год): id растёт со временем неравномерно, поэтому
показываем только «≈ год». Подкорректировать можно, сверив известные аккаунты."""

from bisect import bisect_right

ANCHORS = (
    (100_000_000, 2015.5),
    (200_000_000, 2016.5),
    (400_000_000, 2017.5),
    (600_000_000, 2018.3),
    (900_000_000, 2019.3),
    (1_300_000_000, 2020.0),
    (1_900_000_000, 2020.9),
    (5_000_000_000, 2021.9),
    (5_600_000_000, 2022.3),
    (6_100_000_000, 2022.9),
    (6_800_000_000, 2023.6),
    (7_400_000_000, 2024.4),
    (8_000_000_000, 2025.0),
    (8_600_000_000, 2026.0),
)


def approx_year(user_id: int) -> int | None:
    if user_id <= 0:
        return None
    ids = [a for a, _ in ANCHORS]
    index = bisect_right(ids, user_id)
    if index == 0:
        return 2013 + int(
            user_id * 2.5 / ANCHORS[0][0]
        )  # до первого ориентира: 2013–2015
    if index == len(ANCHORS):
        return int(ANCHORS[-1][1])
    (id_a, year_a), (id_b, year_b) = ANCHORS[index - 1], ANCHORS[index]
    return int(year_a + (year_b - year_a) * (user_id - id_a) / (id_b - id_a))
