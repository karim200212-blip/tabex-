import os
import logging
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, filters, ContextTypes
from anthropic import Anthropic
from ics import Calendar, Event
from datetime import datetime, timedelta
import json
import re
from io import BytesIO

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

anthropic = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

SYSTEM_PROMPT = """Ты помощник, который извлекает информацию о событиях из текста и возвращает ТОЛЬКО JSON без каких-либо пояснений.

Текущая дата и время: {current_datetime}

Из сообщения пользователя извлеки:
- title: название события (строка)
- date: дата в формате YYYY-MM-DD
- time: время начала в формате HH:MM (если не указано — поставь 09:00)
- duration: продолжительность в минутах (если не указано — поставь 60)
- location: место (строка, если не указано — пустая строка)
- description: описание (строка, если нет — пустая строка)

Верни ТОЛЬКО JSON объект, без markdown, без текста до или после. Пример:
{"title": "Встреча с Максом", "date": "2024-01-15", "time": "15:00", "duration": 60, "location": "Офис на Hauptwache", "description": ""}

Если дата указана как "завтра", "в пятницу" и т.д. — вычисли конкретную дату относительно текущей даты."""


def create_ics(event_data: dict) -> bytes:
    cal = Calendar()
    event = Event()
    
    event.name = event_data["title"]
    
    start_str = f"{event_data['date']} {event_data['time']}"
    start_dt = datetime.strptime(start_str, "%Y-%m-%d %H:%M")
    end_dt = start_dt + timedelta(minutes=int(event_data["duration"]))
    
    event.begin = start_dt.strftime("%Y-%m-%d %H:%M:%S")
    event.end = end_dt.strftime("%Y-%m-%d %H:%M:%S")
    
    if event_data.get("location"):
        event.location = event_data["location"]
    if event_data.get("description"):
        event.description = event_data["description"]
    
    cal.events.add(event)
    
    return str(cal).encode("utf-8")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Привет! Я помогу добавить события в твой Apple Calendar.\n\n"
        "Просто напиши мне о событии в свободной форме, например:\n\n"
        "• *Встреча с Максом в пятницу в 15:00 в офисе на Hauptwache*\n"
        "• *Звонок с командой завтра в 10 утра, 30 минут*\n"
        "• *День рождения Ани 15 июня*\n\n"
        "Я создам .ics файл — нажми на него и событие появится в Calendar! 📅",
        parse_mode="Markdown"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = update.message.text
    
    await update.message.reply_text("⏳ Обрабатываю...")
    
    try:
        current_datetime = datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
        
        response = anthropic.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=1000,
            system=SYSTEM_PROMPT.format(current_datetime=current_datetime),
            messages=[{"role": "user", "content": user_text}]
        )
        
        raw = response.content[0].text.strip()
        raw = re.sub(r"```json|```", "", raw).strip()
        event_data = json.loads(raw)
        
        ics_bytes = create_ics(event_data)
        
        duration_h = int(event_data['duration']) // 60
        duration_m = int(event_data['duration']) % 60
        duration_str = ""
        if duration_h:
            duration_str += f"{duration_h}ч "
        if duration_m:
            duration_str += f"{duration_m}мин"
        
        caption = (
            f"📅 *{event_data['title']}*\n"
            f"🗓 {event_data['date']} в {event_data['time']}\n"
            f"⏱ {duration_str.strip()}\n"
        )
        if event_data.get("location"):
            caption += f"📍 {event_data['location']}\n"
        caption += "\n_Нажми на файл чтобы добавить в Calendar_"
        
        filename = re.sub(r"[^\w\s-]", "", event_data["title"]).strip().replace(" ", "_")
        
        await update.message.reply_document(
            document=BytesIO(ics_bytes),
            filename=f"{filename}.ics",
            caption=caption,
            parse_mode="Markdown"
        )
        
    except json.JSONDecodeError:
        await update.message.reply_text(
            "😕 Не смог разобрать событие. Попробуй написать точнее, например:\n"
            "*Встреча с Иваном в среду в 14:00, 1 час, офис*",
            parse_mode="Markdown"
        )
    except Exception as e:
        logger.error(f"Error: {e}")
        await update.message.reply_text("❌ Что-то пошло не так. Попробуй ещё раз.")


def main():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = ApplicationBuilder().token(token).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    logger.info("Bot started!")
    app.run_polling()


if __name__ == "__main__":
    main()
