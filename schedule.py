from datetime import datetime, date
import pytz

MOSCOW_TZ = pytz.timezone("Europe/Moscow")


def get_day_of_course(start_date_str: str) -> int:
    """Возвращает номер дня курса (1-based), считая от start_date."""
    today = datetime.now(MOSCOW_TZ).date()
    start = date.fromisoformat(start_date_str)
    diff = (today - start).days
    return max(1, diff + 1)
