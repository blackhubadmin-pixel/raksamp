import asyncio
import logging
import os
import re
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from bs4 import BeautifulSoup
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

SOURCE = "https://www.gs4u.net/ru/all/name-BLACK%20RUSSIA/page-1"
INTERVAL = 180
NAME = re.compile(r"BLACK\s+RUSSIA\s*\|\s*TEST\b", re.I)
COUNT = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")
ADDRESS = re.compile(r"^\s*((?:\d{1,3}\.){3}\d{1,3}:\d{1,5})\s*$")
LOG = logging.getLogger("monitor")
KEYS = InlineKeyboardMarkup([
    [InlineKeyboardButton("🔄 Обновить онлайн", callback_data="refresh")],
    [InlineKeyboardButton("🔔 Включить уведомления", callback_data="watch"),
     InlineKeyboardButton("🔕 Выключить", callback_data="unwatch")],
])
cache = None
cache_time = 0.0
last_attempt = 0.0
last_error = ""
lock = asyncio.Lock()

def parse_page(html):
    soup = BeautifulSoup(html, "html.parser")
    result = {}
    valid_table = False
    for table in soup.find_all("table"):
        for row in table.find_all("tr"):
            cells = row.find_all(["td", "th"], recursive=False)
            values = [" ".join(c.stripped_strings) for c in cells]
            lower = " ".join(values).lower()
            if ("игроки" in lower or "players" in lower) and ("ip" in lower or "порт" in lower):
                valid_table = True
            if not any(NAME.search(v) for v in values):
                continue
            counts = next((COUNT.fullmatch(v) for v in values if COUNT.fullmatch(v)), None)
            address = next((ADDRESS.fullmatch(v) for v in values if ADDRESS.fullmatch(v)), None)
            if counts and address:
                current, maximum = map(int, counts.groups())
                result[address.group(1)] = (current, maximum)
                valid_table = True
    if not valid_table:
        raise ValueError("GS4u не вернул ожидаемую таблицу серверов")
    return dict(sorted(result.items()))

def download():
    req = Request(SOURCE, headers={"User-Agent": "BR-Online-Monitor/1.0", "Accept": "text/html"})
    with urlopen(req, timeout=20) as response:
        if response.status != 200:
            raise ValueError("HTTP " + str(response.status))
        if not response.geturl().startswith("https://www.gs4u.net/"):
            raise ValueError("Неожиданный адрес ответа")
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Слишком большой ответ")
    return parse_page(raw)

async def get_data():
    global cache, cache_time, last_attempt, last_error
    async with lock:
        now = time.time()
        # Shared throttle for buttons and scheduled checks, also after failures.
        if now - last_attempt < (INTERVAL if last_error else 60):
            return cache, cache_time, last_error
        last_attempt = now
        try:
            cache = await asyncio.to_thread(download)
            cache_time = time.time()
            last_error = ""
        except HTTPError as exc:
            last_error = f"GS4u: HTTP {exc.code}"
        except Exception as exc:
            last_error = f"Не удалось прочитать GS4u ({type(exc).__name__})"
        return cache, cache_time, last_error

def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d.%m.%Y %H:%M UTC")

def render(data, ts, error):
    if data is None:
        return "⚠️ " + (error or "Нет данных") + "\nПовтори запрос позже.\n" + SOURCE
    lines = ["📊 BLACK RUSSIA — TEST", ""]
    if error:
        lines.extend(["⚠️ " + error, "Показаны сохранённые данные.", ""])
    if not data:
        lines.append("В списке GS4u нет серверов с указанным названием.")
    for address, (current, maximum) in data.items():
        lines.append(f"{'🟢' if current else '⚪'} {address} — {current}/{maximum}")
    lines.extend(["", f"Всего игроков: {sum(v[0] for v in data.values())}",
                  "Получено: " + stamp(ts), "Данные сайта могут обновляться с задержкой.",
                  SOURCE])
    return "\n".join(lines)

def allowed(update):
    return (update.effective_user is not None and
            update.effective_user.id == int(os.environ["BOT_OWNER_ID"]) and
            update.effective_chat is not None and update.effective_chat.type == "private")

async def online(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    await update.effective_message.reply_text(render(*await get_data()), reply_markup=KEYS,
                                              disable_web_page_preview=True)

async def tick(context: ContextTypes.DEFAULT_TYPE):
    data, ts, error = await get_data()
    if data is None or error:
        return
    state = context.job.data
    before = state.get("previous")
    if before is None:
        state["previous"] = data
        return
    if before == data:
        return
    lines = ["🔔 Изменения в мониторинге BLACK RUSSIA"]
    for addr in sorted(before.keys() | data.keys()):
        old, new = before.get(addr), data.get(addr)
        if old == new:
            continue
        def fmt(v):
            return f"{v[0]}/{v[1]}" if v is not None else "нет в списке"
        lines.append(f"{addr}: {fmt(old)} → {fmt(new)}")
    lines.append("Получено: " + stamp(ts))
    await context.bot.send_message(context.job.chat_id, "\n".join(lines), reply_markup=KEYS)
    state["previous"] = data

async def set_watch(chat_id, context, enabled):
    name = f"watch:{chat_id}"
    for job in context.job_queue.get_jobs_by_name(name):
        job.schedule_removal()
    if not enabled:
        return "🔕 Уведомления выключены."
    data, _, error = await get_data()
    context.job_queue.run_repeating(tick, interval=INTERVAL, first=INTERVAL,
                                    chat_id=chat_id, name=name,
                                    data={"previous": None if error else data})
    return "🔔 Уведомления включены. Проверка раз в 3 минуты."

async def watch(update, context):
    if allowed(update):
        await update.effective_message.reply_text(await set_watch(update.effective_chat.id, context, True),
                                                  reply_markup=KEYS)

async def unwatch(update, context):
    if allowed(update):
        await update.effective_message.reply_text(await set_watch(update.effective_chat.id, context, False),
                                                  reply_markup=KEYS)

async def callback(update, context):
    query = update.callback_query
    if not allowed(update):
        await query.answer("Нет доступа", show_alert=True)
        return
    await query.answer()
    if query.data == "refresh":
        await query.message.reply_text(render(*await get_data()), reply_markup=KEYS,
                                       disable_web_page_preview=True)
    elif query.data in ("watch", "unwatch"):
        msg = await set_watch(update.effective_chat.id, context, query.data == "watch")
        await query.message.reply_text(msg, reply_markup=KEYS)

async def on_error(update, context):
    # Avoid logging URLs containing Telegram bot tokens.
    LOG.warning("Ошибка обработки: %s", type(context.error).__name__)

def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    token = os.environ.get("BOT_TOKEN", "").strip()
    owner = os.environ.get("BOT_OWNER_ID", "").strip()
    if not token or not owner.isdecimal() or int(owner) <= 0:
        raise SystemExit("Задайте BOT_TOKEN и BOT_OWNER_ID в переменных окружения")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler(["start", "online"], online))
    app.add_handler(CommandHandler("watch", watch))
    app.add_handler(CommandHandler("unwatch", unwatch))
    app.add_handler(CallbackQueryHandler(callback, pattern=r"^(refresh|watch|unwatch)$"))
    app.add_error_handler(on_error)
    app.run_polling(allowed_updates=["message", "callback_query"])

if __name__ == "__main__":
    main()
