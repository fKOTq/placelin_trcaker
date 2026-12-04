import csv
import os
import sys
import time
import urllib.parse
import requests

# === НАСТРОЙКИ ===
# Для GitHub Actions значения подтянутся автоматически из Secrets.
# Для запуска на компе или телефоне вставь ключ и тег прямо вместо текста в кавычках.
API_KEY = os.getenv("BS_API_KEY", "ВСТАВЬ_СЮДА_API_КЛЮЧ")
CLUB_TAG = os.getenv("CLUB_TAG", "#ВСТАВЬ_ТЕГ_КЛУБА")

# True — работа через прокси RoyaleAPI (для GitHub, домашнего ПК и Android).
# False — прямое подключение к Supercell (только для VPS со статическим европейским IP).
USE_PROXY = os.getenv("USE_PROXY", "true").lower() == "true"

# Игнорировать ли дружеские бои (True — не учитывать, False — учитывать)
IGNORE_FRIENDLY = True

BASE_URL = (
    "https://bsproxy.royaleapi.dev/v1"
    if USE_PROXY
    else "https://api.brawlstars.com/v1"
)

MATCHES_FILE = "matches.csv"
REPORT_FILE = "report.csv"

MATCH_FIELDS = [
    "battle_time",
    "player_tag",
    "player_name",
    "mode",
    "battle_type",
    "with_club",
    "clubmates",
]


def normalize_tag(tag: str) -> str:
    tag = tag.strip().upper()
    return tag if tag.startswith("#") else f"#{tag}"


def encode_tag(tag: str) -> str:
    return urllib.parse.quote(normalize_tag(tag))


def api_get(endpoint: str) -> dict | None:
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Accept": "application/json",
    }
    url = f"{BASE_URL}{endpoint}"

    try:
        response = requests.get(url, headers=headers, timeout=15)
    except requests.RequestException as err:
        print(f"Ошибка сети при запросе {endpoint}: {err}")
        return None

    if response.status_code == 200:
        return response.json()
    if response.status_code == 503:
        print("В Brawl Stars идёт техперерыв (503). Пропускаем этот запуск.")
        sys.exit(0)
    if response.status_code == 403:
        print("Ошибка 403: неверный API-ключ или IP-адрес не добавлен в разрешённые.")
        sys.exit(1)
    if response.status_code == 429:
        print("Превышен лимит запросов (429), пауза 3 секунды...")
        time.sleep(3)
        return None

    print(f"Неожиданный ответ {response.status_code} для {endpoint}")
    return None


def load_existing_matches() -> tuple[list[dict], set[tuple[str, str]]]:
    rows = []
    seen_keys = set()

    if not os.path.exists(MATCHES_FILE):
        return rows, seen_keys

    with open(MATCHES_FILE, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
            seen_keys.add((row["player_tag"], row["battle_time"]))

    return rows, seen_keys


def save_matches(new_rows: list[dict]) -> None:
    file_exists = os.path.exists(MATCHES_FILE)
    with open(MATCHES_FILE, "a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MATCH_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(new_rows)


def generate_report(all_rows: list[dict], current_members: dict[str, str]) -> None:
    # Сначала добавляем всех текущих участников клуба (даже если у них 0 игр)
    stats = {
        tag: {"name": name, "tag": tag, "total": 0, "with_club": 0}
        for tag, name in current_members.items()
    }

    for row in all_rows:
        tag = row["player_tag"]
        if tag not in stats:
            stats[tag] = {
                "name": f"{row['player_name']} (вышел)",
                "tag": tag,
                "total": 0,
                "with_club": 0,
            }

        stats[tag]["total"] += 1
        if str(row["with_club"]) == "1":
            stats[tag]["with_club"] += 1

    report_rows = []
    for item in stats.values():
        total = item["total"]
        with_club = item["with_club"]
        solo = total - with_club
        percent = round((with_club / total) * 100, 1) if total > 0 else 0.0

        report_rows.append(
            {
                "Игрок": item["name"],
                "Тег": item["tag"],
                "Всего игр": total,
                "С клубом": with_club,
                "Соло / рандомы": solo,
                "% с клубом": percent,
            }
        )

    # Сортировка: сначала по проценту игр с клубом, затем по их количеству
    report_rows.sort(key=lambda x: (x["% с клубом"], x["С клубом"]), reverse=True)

    # Разделитель ";" и кодировка utf-8-sig — чтобы Excel открывал файл ровно по столбцам
    with open(REPORT_FILE, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "Игрок",
                "Тег",
                "Всего игр",
                "С клубом",
                "Соло / рандомы",
                "% с клубом",
            ],
            delimiter=";",
        )
        writer.writeheader()
        writer.writerows(report_rows)


def main() -> None:
    if "ВСТАВЬ" in API_KEY or "ВСТАВЬ" in CLUB_TAG:
        print("Ошибка: не заданы BS_API_KEY или CLUB_TAG.")
        sys.exit(1)

    club_tag = normalize_tag(CLUB_TAG)
    print(f"Запрашиваю состав клуба {club_tag}...")

    club_data = api_get(f"/clubs/{encode_tag(club_tag)}/members")
    if not club_data or "items" not in club_data:
        print("Не удалось получить состав клуба. Проверь правильность тега.")
        sys.exit(1)

    members = {m["tag"]: m["name"] for m in club_data["items"]}
    club_tags = set(members.keys())
    print(f"Участников в клубе: {len(members)}")

    all_rows, seen_keys = load_existing_matches()
    new_rows = []

    for tag, name in members.items():
        log_data = api_get(f"/players/{encode_tag(tag)}/battlelog")
        if not log_data or "items" not in log_data:
            time.sleep(0.4)
            continue

        for item in log_data["items"]:
            battle_time = item.get("battleTime", "")
            if not battle_time or (tag, battle_time) in seen_keys:
                continue

            battle = item.get("battle", {})
            battle_type = battle.get("type", "unknown")

            if IGNORE_FRIENDLY and battle_type == "friendly":
                continue

            mode = item.get("event", {}).get("mode") or battle.get("mode", "unknown")

            # Проверяем, есть ли в команде игрока другие участники клуба
            clubmates = []
            if "teams" in battle:
                for team in battle["teams"]:
                    team_tags = {p.get("tag") for p in team if p.get("tag")}
                    if tag in team_tags:
                        mates_tags = (team_tags & club_tags) - {tag}
                        clubmates = [members.get(m, m) for m in sorted(mates_tags)]
                        break

            row = {
                "battle_time": battle_time,
                "player_tag": tag,
                "player_name": name,
                "mode": mode,
                "battle_type": battle_type,
                "with_club": 1 if clubmates else 0,
                "clubmates": ", ".join(clubmates),
            }
            new_rows.append(row)
            all_rows.append(row)
            seen_keys.add((tag, battle_time))

        # Небольшая пауза, чтобы не упереться в лимиты API
        time.sleep(0.4)

    save_matches(new_rows)
    generate_report(all_rows, members)
    print(f"Готово! Добавлено новых матчей: {len(new_rows)}. Отчёт сохранён в {REPORT_FILE}.")


if __name__ == "__main__":
    main()
