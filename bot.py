import asyncio
import logging
from datetime import datetime, timedelta
import pytz

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, MessageHandler, filters
)

from database import Database
from schedule import get_schedule_for_day, get_day_of_course

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

db = Database()

MOSCOW_TZ = pytz.timezone("Europe/Moscow")

# ─── Расписание ───────────────────────────────────────────────────────────────
# день: (кол-во таблеток, интервал в часах)
TABEX_SCHEDULE = {
    **{d: (6, 2.0) for d in range(1, 4)},
    **{d: (5, 2.5) for d in range(4, 13)},
    **{d: (4, 3.0) for d in range(13, 17)},
    **{d: (3, 5.0) for d in range(17, 21)},
    **{d: (2, 6.0) for d in range(21, 25)},
    25: (1, 0),
}


def get_next_dose_time(first_dose_time: datetime, dose_index: int, interval_hours: float) -> datetime:
    return first_dose_time + timedelta(hours=interval_hours * dose_index)


# ─── /start ───────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    db.ensure_user(user.id, user.first_name)

    course = db.get_active_course(user.id)
    if course:
        day = get_day_of_course(course["start_date"])
        await update.message.reply_text(
            f"👋 Привет, {user.first_name}!\n\n"
            f"У тебя уже идёт курс Табекса.\n"
            f"📅 День курса: {day}/25\n\n"
            f"Напиши /status чтобы посмотреть прогресс сегодня."
        )
    else:
        await update.message.reply_text(
            f"👋 Привет, {user.first_name}!\n\n"
            f"Я помогу тебе пройти курс Табекса 💊\n\n"
            f"Когда выпьешь первую таблетку — напиши /took или просто «выпил».\n"
            f"Я запомню время и выстрою расписание на весь день.\n\n"
            f"Команды:\n"
            f"/took — отметить приём таблетки\n"
            f"/status — прогресс на сегодня\n"
            f"/history — история курса\n"
            f"/reset — начать курс заново"
        )


# ─── /took + кнопка «Выпил» ───────────────────────────────────────────────────
async def cmd_took(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    now = datetime.now(MOSCOW_TZ)

    course = db.get_active_course(user.id)
    if not course:
        db.start_course(user.id, now)
        course = db.get_active_course(user.id)

    day = get_day_of_course(course["start_date"])
    if day > 25:
        await update.message.reply_text("🎉 Ты уже прошёл весь курс! Напиши /reset чтобы начать заново.")
        return

    total, interval = TABEX_SCHEDULE[day]
    taken_today = db.get_taken_today(user.id, course["id"], day)
    count = len(taken_today)

    if count >= total:
        await update.message.reply_text(
            f"✅ На сегодня (день {day}) все {total} таблетки уже отмечены!\n"
            f"Следующий приём завтра."
        )
        return

    # Записываем приём
    dose_num = count + 1
    db.record_dose(user.id, course["id"], day, dose_num, now)

    # Если это первая таблетка дня — сохраняем время и планируем напоминания
    if dose_num == 1:
        db.set_day_first_dose(user.id, course["id"], day, now)
        await schedule_reminders(context, user.id, course["id"], day, now, total, interval)

    remaining = total - dose_num
    msg = f"💊 День {day}, таблетка {dose_num}/{total} — отмечена в {now.strftime('%H:%M')}\n"

    if remaining > 0 and interval > 0:
        next_time = get_next_dose_time(now if dose_num == 1 else db.get_day_first_dose(user.id, course["id"], day), dose_num, interval)
        msg += f"⏰ Следующая в {next_time.strftime('%H:%M')} (через {interval:.0f} ч)"
    elif remaining == 0:
        if day < 25:
            msg += f"✅ На сегодня всё! Завтра день {day+1}."
        else:
            msg += "🎉 Курс завершён! Молодец!"
            db.finish_course(user.id, course["id"])

    await update.message.reply_text(msg)


# ─── Планировщик напоминаний ──────────────────────────────────────────────────
async def schedule_reminders(context, user_id, course_id, day, first_dose_time, total, interval):
    # Удаляем старые задачи этого дня
    job_name_prefix = f"tabex_{user_id}_{day}_"
    current_jobs = context.job_queue.get_jobs_by_name
    for i in range(2, total + 1):
        name = f"{job_name_prefix}{i}"
        for job in context.job_queue.get_jobs_by_name(name):
            job.schedule_removal()

    if interval == 0:
        return

    for i in range(2, total + 1):
        remind_time = get_next_dose_time(first_dose_time, i - 1, interval)
        now = datetime.now(MOSCOW_TZ)
        delay = (remind_time - now).total_seconds()
        if delay <= 0:
            continue

        name = f"{job_name_prefix}{i}"
        context.job_queue.run_once(
            remind_dose,
            when=delay,
            name=name,
            data={"user_id": user_id, "day": day, "dose_num": i, "total": total, "time": remind_time}
        )
        logger.info(f"Запланировано напоминание: день {day}, таблетка {i} в {remind_time.strftime('%H:%M')}")


async def remind_dose(context: ContextTypes.DEFAULT_TYPE):
    data = context.job.data
    user_id = data["user_id"]
    day = data["day"]
    dose_num = data["dose_num"]
    total = data["total"]
    remind_time = data["time"]

    course = db.get_active_course(user_id)
    if not course:
        return

    taken = db.get_taken_today(user_id, course["id"], day)
    if len(taken) >= dose_num:
        return  # уже выпил

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("💊 Выпил", callback_data=f"took_{day}_{dose_num}")
    ]])

    await context.bot.send_message(
        chat_id=user_id,
        text=f"⏰ День {day} — время таблетки {dose_num}/{total}!\n"
             f"Запланировано на {remind_time.strftime('%H:%M')}",
        reply_markup=keyboard
    )


async def callback_took(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    # Эмулируем команду /took
    update.message = query.message
    update.message.from_user = query.from_user
    await cmd_took(update, context)


# ─── /status ──────────────────────────────────────────────────────────────────
async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    course = db.get_active_course(user.id)

    if not course:
        await update.message.reply_text("Курс ещё не начат. Выпей первую таблетку и напиши /took!")
        return

    day = get_day_of_course(course["start_date"])
    if day > 25:
        await update.message.reply_text("🎉 Курс завершён!")
        return

    total, interval = TABEX_SCHEDULE[day]
    taken_today = db.get_taken_today(user.id, course["id"], day)
    count = len(taken_today)
    remaining = total - count

    first_dose_dt = db.get_day_first_dose(user.id, course["id"], day)

    lines = [f"📅 День {day}/25 — {'✅' * count}{'⬜' * remaining} {count}/{total}"]

    if first_dose_dt and interval > 0:
        lines.append("")
        lines.append("Расписание на сегодня:")
        for i in range(1, total + 1):
            t = get_next_dose_time(first_dose_dt, i - 1, interval)
            status = "✅" if i <= count else "⏳"
            lines.append(f"  {status} Таблетка {i} — {t.strftime('%H:%M')}")
    elif count == 0:
        lines.append("\nЕщё не начал сегодня. Выпей первую и напиши /took!")

    await update.message.reply_text("\n".join(lines))


# ─── /history ─────────────────────────────────────────────────────────────────
async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    course = db.get_active_course(user.id)
    if not course:
        await update.message.reply_text("Курс ещё не начат.")
        return

    history = db.get_course_history(user.id, course["id"])
    if not history:
        await update.message.reply_text("Пока нет записей.")
        return

    day = get_day_of_course(course["start_date"])
    lines = [f"📋 Курс Табекса (день {day}/25)\n"]
    for row in history:
        total_for_day = TABEX_SCHEDULE.get(row["day"], (0,))[0]
        bar = "💊" * row["count"] + "⬜" * (total_for_day - row["count"])
        lines.append(f"День {row['day']:2d}: {bar} {row['count']}/{total_for_day}")

    await update.message.reply_text("\n".join(lines))


# ─── /reset ───────────────────────────────────────────────────────────────────
async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Да, начать заново", callback_data="reset_confirm"),
        InlineKeyboardButton("❌ Отмена", callback_data="reset_cancel"),
    ]])
    await update.message.reply_text(
        "⚠️ Сбросить курс и начать с дня 1?\nВся история будет сохранена.",
        reply_markup=keyboard
    )


async def callback_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "reset_confirm":
        db.reset_course(query.from_user.id)
        await query.edit_message_text("🔄 Курс сброшен. Выпей первую таблетку и напиши /took!")
    else:
        await query.edit_message_text("Отмена.")


# ─── Текстовые триггеры ───────────────────────────────────────────────────────
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.lower().strip()
    triggers = ["выпил", "принял", "выпила", "приняла", "пил", "таблетку", "табекс"]
    if any(t in text for t in triggers):
        await cmd_took(update, context)


# ─── main ─────────────────────────────────────────────────────────────────────
def main():
    import os
    token = os.environ["BOT_TOKEN"]
    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("took", cmd_took))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("history", cmd_history))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CallbackQueryHandler(callback_took, pattern=r"^took_"))
    app.add_handler(CallbackQueryHandler(callback_reset, pattern=r"^reset_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Бот запущен")
    app.run_polling()


if __name__ == "__main__":
    main()
