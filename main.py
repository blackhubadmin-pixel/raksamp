import asyncio
import json
import logging
import os
import re
import secrets
from ipaddress import IPv4Address, AddressValueError
from subprocess import TimeoutExpired

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import rakbot


def allowed(update):
    return update.effective_user.id == int(os.environ["BOT_OWNER_ID"])


def max_bots():
    limit = int(os.environ.get("BOT_MAX", "1"))
    if limit < 1:
        raise ValueError("BOT_MAX must be a positive integer")
    return limit


def bots(context):
    return context.bot_data.setdefault("bots", {})


def running(context):
    return any(item["process"].poll() is None for item in bots(context).values())


def selected_bot(context, args):
    entries = bots(context)
    if not args and len(entries) == 1:
        return next(iter(entries.values()))
    if len(args) == 1 and re.fullmatch(r"[0-9]{1,9}", args[0]):
        return entries.get(int(args[0]))
    return None


def keyboard(rows):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=action) for label, action in row]
        for row in rows
    ])


def menu():
    return keyboard([
        [("👤 Существующий аккаунт", "mode:existing")],
        [("🤖 Авто", "mode:auto")],
        [("📊 Статус", "status"), ("⏹ Остановить всех", "stop")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    context.user_data.clear()
    await update.effective_message.reply_text(f"Bbot [{rakbot.BUILD}] — выберите режим подключения или действие:", reply_markup=menu())


async def begin_mode(update, context, mode):
    if running(context):
        await update.effective_message.reply_text("Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    context.user_data.clear()
    if mode == "existing":
        context.user_data.update(step="ip", mode=mode, count=1, accounts=[])
        await update.effective_message.reply_text("Введите IP-адрес игрового сервера:", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    context.user_data.update(step="count", mode=mode)
    limit = max_bots()
    await update.effective_message.reply_text(
        f"Введите количество аккаунтов числом от 1 до {limit} обычным сообщением:",
        reply_markup=keyboard([[("↩ Назад", "menu")]]),
    )


async def set_count(update, context, value):
    data = context.user_data
    limit = max_bots()
    if data.get("step") != "count" or data.get("mode") != "auto":
        return
    if not value.isascii() or not value.isdecimal() or len(value) > len(str(limit)) or not 1 <= int(value) <= limit:
        await update.effective_message.reply_text(f"Введите целое число от 1 до {limit}:")
        return
    data.update(count=int(value), accounts=[], step="ip")
    await update.effective_message.reply_text("Введите IP-адрес игрового сервера (например, 80.66.82.51):", reply_markup=keyboard([[("↩ Отмена", "menu")]]))


async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    value = update.message.text.strip()
    data = context.user_data

    if data.get("step") == "repeat_text":
        if not rakbot.valid_repeat_text(value):
            await update.effective_message.reply_text("Введите обычный текст до 120 символов, без команд и переносов:")
            return
        data.update(step="repeat_interval", repeat_text=value)
        await update.effective_message.reply_text("Введите интервал от 15 до 3600 секунд.", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
    elif data.get("step") == "repeat_interval":
        if not re.fullmatch(r"[0-9]{1,4}", value) or not 15 <= int(value) <= 3600:
            await update.effective_message.reply_text("Введите целое число от 15 до 3600:")
            return
        data.update(step="repeat_count", repeat_interval=int(value))
        await update.effective_message.reply_text("Введите количество сообщений (целое положительное число):", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
    elif data.get("step") == "repeat_count":
        if not re.fullmatch(r"[0-9]{1,9}", value) or int(value) < 1:
            await update.effective_message.reply_text("Введите целое положительное число (до 9 цифр):")
            return
        count = int(value)
        entry = selected_bot(context, [data["repeat_number"]])
        if data.get("repeat_batch") != context.bot_data.get("batch") or entry is None or entry["process"].poll() is not None or not repeat_ready(entry):
            data.clear()
            await update.effective_message.reply_text("Бот недоступен или ещё не вошёл в игру.", reply_markup=menu())
            return
        if any(repeat_busy(item) for item in bots(context).values()):
            await update.effective_message.reply_text("Сначала остановите действующую отправку.")
            return
        interval = data["repeat_interval"]
        write_repeat(entry, {"text": data["repeat_text"], "interval": interval, "count": count})
        number = data["repeat_number"]
        data.clear()
        await update.effective_message.reply_text(f"Запрос передан боту #{number}: {count} сообщений каждые {interval} с.", reply_markup=control_keyboard(f"{context.bot_data['batch']}:{number}"))
    elif data.get("step") == "count":
        await set_count(update, context, value)
    elif data.get("step") == "ip":
        try:
            ip = IPv4Address(value)
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                raise AddressValueError()
        except AddressValueError:
            await update.effective_message.reply_text("Введите корректный публичный IPv4-адрес:")
            return
        data["ip"] = str(ip)
        data["step"] = "port"
        await update.effective_message.reply_text("Введите порт игрового сервера (например, 5125):")
    elif data.get("step") == "port":
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
            await update.effective_message.reply_text("Порт должен быть целым числом от 1 до 65535. Попробуйте ещё раз:")
            return
        data["port"] = int(value)
        if data["mode"] == "auto":
            used = set()
            for _ in range(data["count"]):
                nick = rakbot.random_nick(data["ip"], data["port"], used)
                used.add(nick.casefold())
                data["accounts"].append((nick, None))
            await launch_accounts(update, context)
        else:
            data["step"] = "nick"
            await update.effective_message.reply_text("Введите ник аккаунта (Name_Surname):")
    elif data.get("step") == "nick":
        if len(value) > 20 or not re.fullmatch(r"[A-Za-z]+_[A-Za-z]+", value):
            await update.effective_message.reply_text("Введите ник в формате Name_Surname, до 20 символов:")
            return
        if value.casefold() in {nick.casefold() for nick, _ in data["accounts"]}:
            await update.effective_message.reply_text("Этот ник уже выбран. Введите другой ник:")
            return
        data["pending_nick"] = value
        data["step"] = "password"
        rows = [[("↩ Отмена", "menu")]]
        if rakbot.profile_path(data["ip"], data["port"], value).is_file():
            rows.insert(0, [("Использовать сохранённый пароль", "saved")])
        await update.effective_message.reply_text("Введите пароль аккаунта. Сообщение будет удалено по возможности, но Telegram не является защищённым хранилищем паролей.", reply_markup=keyboard(rows))
    elif data.get("step") == "password":
        password = update.effective_message.text
        try:
            await update.effective_message.delete()
        except TelegramError:
            pass
        if not password or len(password) > 128:
            await update.effective_chat.send_message("Введите непустой пароль длиной не более 128 символов:")
            return
        await accept_password(update, context, password)
    else:
        await update.effective_message.reply_text("Выберите действие:", reply_markup=menu())


async def accept_password(update, context, password):
    data = context.user_data
    data["accounts"].append((data.pop("pending_nick"), password))
    await launch_accounts(update, context)


async def launch_accounts(update, context):
    data = context.user_data
    if running(context) or not 1 <= data["count"] <= max_bots():
        data.clear()
        await update.effective_chat.send_message("Запуск недоступен. Проверьте лимит и остановите текущие процессы.", reply_markup=menu())
        return
    entries = bots(context)
    entries.clear()
    context.bot_data["batch"] = secrets.token_hex(4)
    accounts = data.pop("accounts")
    count, ip, port, mode = data["count"], data["ip"], data["port"], data["mode"]
    data.clear()
    await update.effective_chat.send_message(f"Запускаю {count} RakBot.")
    for number, (nick, password) in enumerate(accounts, 1):
        try:
            process, status = await asyncio.to_thread(rakbot.launch, ip, port, nick, mode, password)
        except Exception as exc:
            await update.effective_chat.send_message(f"Бот {number} ({nick}): ошибка запуска ({type(exc).__name__}).")
            continue
        entries[number] = {"process": process, "status": status, "nick": nick,
                           "endpoint": f"{ip}:{port}"}
    accounts.clear()
    await update.effective_chat.send_message(f"Запущено процессов: {len(entries)}/{count}. Авторизация пока не подтверждена.", reply_markup=menu())


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entries = bots(context)
    if not entries:
        await update.effective_message.reply_text("RakBot не запущен. /start — подключение.")
        return
    if context.args:
        entry = selected_bot(context, context.args)
        if entry is None:
            await update.effective_message.reply_text("Укажите номер бота из /status.")
            return
        entries = {number: item for number, item in entries.items() if item is entry}
    for number, entry in entries.items():
        await update.effective_message.reply_text(format_status(number, entry), reply_markup=bot_keyboard(context, number, entry))


def bot_keyboard(context, number, entry):
    prefix = f"{context.bot_data['batch']}:{number}"
    rows = [[("🔄 Обновить", f"b:{prefix}:status"), ("📋 Логи", f"b:{prefix}:logs")],
            [("🎮 Управление", f"b:{prefix}:control")]]
    if entry["process"].poll() is None:
        rows.append([("⏹ Остановить", f"b:{prefix}:stop")])
        options = read_status(entry).get("spawn_options")
        if isinstance(options, list):
            for item in options:
                if type(item) is int and 0 <= item <= 999999999:
                    rows.append([(f"Спавн {item}", f"b:{prefix}:spawn:{item}")])
    rows.append([("↩ Меню", "menu")])
    return keyboard(rows)


def format_status(number, entry):
    process = entry["process"]
    details = read_status(entry)
    state = details.get("state", "connecting")
    labels = {
        "connecting": "Устанавливается соединение",
        "idle": "Сетевое соединение есть, ожидается авторизация",
        "registering": "Регистрация персонажа",
        "logging_in": "Авторизация",
        "authenticated": "Вход подтверждён протоколом; спавн не проверен",
        "submitted": "Регистрация отправлена; подтверждение не получено",
        "closed": "Диалог авторизации закрыт; вход не подтверждён",
        "timeout": "Тайм-аут авторизации",
        "connection_failed": "Не удалось подключиться",
        "disconnected": "Соединение потеряно",
        "stopped": "Остановлен",
        "error": "Ошибка движка",
        "registration_required": "Аккаунт не найден или сервер запросил регистрацию; вход остановлен",
        "nickname_taken": "Случайный ник уже занят; регистрация остановлена",
    }
    message = "Авторизация: " + labels.get(state, "Неизвестное состояние")
    message += "\nВерсия движка: " + str(details.get("build", "не указана"))
    if details.get("engine_error"):
        message += "\nПричина ошибки: " + str(details["engine_error"])
    elif state == "error":
        message += "\nПодробности: откройте «Логи»."
    if details.get("spawn_options") is not None:
        options = json.dumps(details["spawn_options"], ensure_ascii=False)[:1200]
        message += f"\nМеню спавна: {options}\n/spawn {number} ID — выбрать предложенный числовой ID"
    if details.get("spawn_queued"):
        message += "\nСпавн: запрос отправлен, синхронизация запущена. Появление в мире не подтверждено."
    if details.get("position") is not None:
        coords = details["position"]
        if isinstance(coords, list) and len(coords) == 3 and all(isinstance(v, (int, float)) for v in coords):
            message += "\nПоследние координаты от сервера: " + ", ".join(f"{v:.2f}" for v in coords)
        else:
            message += f"\nПоследние координаты от сервера: {coords}"
    if details.get("repeat_active"):
        message += f"\nПериодические сообщения: осталось {details.get('repeat_remaining', 0)}"
    if details.get("quest_cancel"):
        message += "\nОтмена квеста: " + str(details["quest_cancel"])
    if process.poll() is not None:
        message = f"Процесс завершён (код {process.returncode}). Последнее состояние: {message}"
    return f"Бот #{number}\nСервер: {entry['endpoint']}\nНик: {entry['nick']}\n{message}"


def read_status(entry):
    try:
        return json.loads(entry["status"].read_text())
    except (OSError, ValueError, KeyError):
        return {}


async def logs_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entry = selected_bot(context, context.args)
    if entry is None:
        await update.effective_message.reply_text("Укажите /logs НОМЕР_БОТА. Номера доступны в /status.")
        return
    events = read_status(entry).get("events", [])
    await update.effective_message.reply_text("\n".join(events) if events else "Событий пока нет.", reply_markup=menu())


async def spawn_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    args = context.args
    entry = selected_bot(context, args[:-1]) if args else None
    if entry is None or entry["process"].poll() is not None:
        await update.effective_message.reply_text("Укажите /spawn НОМЕР_БОТА ID. Номера доступны в /status.")
        return
    options = read_status(entry).get("spawn_options")
    if not isinstance(options, list):
        await update.effective_message.reply_text("Сервер пока не прислал меню выбора спавна.")
        return
    ids = [item for item in options if type(item) is int]
    if not re.fullmatch(r"[0-9]{1,9}", args[-1]) or int(args[-1]) not in ids:
        await update.effective_message.reply_text("Используйте /spawn НОМЕР_БОТА ID из числовых вариантов меню. /status — посмотреть меню.")
        return
    path = entry["status"].with_name("spawn_request.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"id": int(args[-1])}))
    tmp.replace(path)
    await update.effective_message.reply_text("Выбор передан движку.", reply_markup=menu())


async def stop_process(data):
    process = data.get("process")
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            await asyncio.to_thread(process.wait, 5)
        except TimeoutExpired:
            process.kill()
            await asyncio.to_thread(process.wait)


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entries = bots(context)
    if context.args:
        entry = selected_bot(context, context.args)
        if entry is None:
            await update.effective_message.reply_text("Укажите номер бота из /status.")
            return
        await stop_process(entry)
        await update.effective_message.reply_text(f"RakBot {entry['nick']} остановлен.", reply_markup=menu())
        return
    await asyncio.gather(*(stop_process(entry) for entry in entries.values()))
    context.user_data.pop("step", None)
    await update.effective_message.reply_text("Все RakBot остановлены.", reply_markup=menu())


def repeat_ready(entry):
    details = read_status(entry)
    return details.get("state") in ("authenticated", "submitted") and bool(details.get("spawn_queued"))


def repeat_busy(entry):
    if entry["process"].poll() is not None:
        return False
    path = entry["status"].with_name("repeat_request.json")
    return path.exists() or path.with_suffix(".processing").exists() or bool(read_status(entry).get("repeat_active"))


def write_repeat(entry, payload):
    path = entry["status"].with_name("repeat_request.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(path)


async def repeat_action(update, context, number, action):
    entry = selected_bot(context, [number])
    if entry is None or entry["process"].poll() is not None:
        await update.effective_message.reply_text("Бот не запущен.", reply_markup=menu())
        return
    markup = control_keyboard(f"{context.bot_data['batch']}:{number}")
    if action == "repeat_stop":
        write_repeat(entry, {"stop": True})
        context.user_data.clear()
        await update.effective_message.reply_text("Запрос остановки отправлен.", reply_markup=markup)
        return
    if not repeat_ready(entry):
        await update.effective_message.reply_text("Дождитесь авторизации и спавна.", reply_markup=markup)
        return
    if any(repeat_busy(item) for item in bots(context).values()):
        await update.effective_message.reply_text("Уже есть активная отправка. Сначала остановите её.", reply_markup=markup)
        return
    context.user_data.clear()
    context.user_data.update(step="repeat_text", repeat_number=number, repeat_batch=context.bot_data["batch"])
    await update.effective_message.reply_text("Введите сообщение (только на сервере, где периодическая отправка разрешена):", reply_markup=keyboard([[("↩ Отмена", "menu")]]))


def control_keyboard(prefix):
    return keyboard([
        [("📝 Текст", f"b:{prefix}:text"), ("🔘 Кнопки", f"b:{prefix}:buttons")],
        [("💬 Периодические сообщения", f"b:{prefix}:repeat")],
        [("⏹ Остановить отправку", f"b:{prefix}:repeat_stop")],
        [("↩ К боту", f"b:{prefix}:status"), ("↩ Меню", "menu")],
    ])


async def show_control(update, context, number, action):
    entry = selected_bot(context, [number])
    if entry is None:
        await update.effective_message.reply_text("Бот не найден.", reply_markup=menu())
        return
    prefix = f"{context.bot_data['batch']}:{number}"
    markup = control_keyboard(prefix)
    title = f"Бот #{number} — {entry['nick']}"
    if action == "control":
        await update.effective_message.reply_text(title + "\nВыберите, что посмотреть:", reply_markup=markup)
        return
    details = read_status(entry)
    key = "screen_text" if action == "text" else "screen_buttons"
    values = details.get(key)
    heading = "Последний полученный текст (включая историю)" if action == "text" else "Последние распознанные кнопки (актуальность не гарантирована)"
    if values is None:
        body = "Данные пока не получены. Перезапустите игровой процесс после обновления."
    elif not values:
        body = "Движок пока не получил соответствующих элементов."
    else:
        body = "\n\n".join(str(value) for value in values)
    message = title + "\n" + heading + "\n\n" + body
    for offset in range(0, len(message), 3000):
        await update.effective_message.reply_text(message[offset:offset + 3000], reply_markup=markup if offset + 3000 >= len(message) else None)


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not allowed(update) or update.effective_chat is None or update.effective_chat.type != "private":
        await query.answer("Нет доступа.")
        return
    action = query.data
    if not isinstance(action, str):
        await query.answer("Кнопка устарела. Отправьте /start.", show_alert=True)
        return
    logging.getLogger(__name__).info("Telegram callback received")
    if action.startswith("count:") and context.user_data.get("step") != "count":
        await query.answer("Выбор устарел. Откройте /start.", show_alert=True)
        return
    if action == "saved" and context.user_data.get("step") != "password":
        await query.answer("Кнопка устарела. Откройте /start.", show_alert=True)
        return
    try:
        await query.answer()
    except TelegramError:
        logging.getLogger(__name__).warning("Could not acknowledge Telegram callback")
    context.args = []
    if action == "menu":
        await start(update, context)
    elif action in ("mode:existing", "mode:auto"):
        await begin_mode(update, context, action.split(":")[1])
    elif action.startswith("count:"):
        await set_count(update, context, action.split(":", 1)[1])
    elif action == "saved":
        data = context.user_data
        if data.get("step") == "password" and rakbot.profile_path(data["ip"], data["port"], data["pending_nick"]).is_file():
            await accept_password(update, context, None)
    elif action == "status":
        await status_command(update, context)
    elif action == "stop":
        await stop_command(update, context)
    elif action.startswith("b:"):
        parts = action.split(":")
        if len(parts) not in (4, 5) or parts[1] != context.bot_data.get("batch"):
            await query.message.reply_text("Эти кнопки устарели. Откройте статус заново.", reply_markup=menu())
            return
        context.args = [parts[2]]
        handler = {"status": status_command, "logs": logs_command, "stop": stop_command}.get(parts[3])
        if parts[3] in ("control", "text", "buttons") and len(parts) == 4:
            await show_control(update, context, parts[2], parts[3])
        elif parts[3] in ("repeat", "repeat_stop") and len(parts) == 4:
            await repeat_action(update, context, parts[2], parts[3])
        elif handler and len(parts) == 4:
            await handler(update, context)
        elif parts[3] == "spawn" and len(parts) == 5:
            context.args.append(parts[4])
            await spawn_command(update, context)


async def error_handler(update, context):
    # Do not log raw updates or exception messages: they may contain passwords or tokens.
    logging.getLogger(__name__).error("Telegram handler failed: %s", type(context.error).__name__)
    if isinstance(update, Update) and update.callback_query and update.effective_chat and allowed(update):
        try:
            await update.effective_chat.send_message("Не удалось выполнить действие. Откройте /start и попробуйте снова.")
        except TelegramError:
            pass


async def shutdown(app):
    await asyncio.gather(*(stop_process(entry) for entry in app.bot_data.get("bots", {}).values()))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    int(os.environ["BOT_OWNER_ID"])
    max_bots()
    app = Application.builder().token(os.environ["BOT_TOKEN"]).post_shutdown(shutdown).build()
    app.add_handler(CommandHandler("start", start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("status", status_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("stop", stop_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("logs", logs_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("spawn", spawn_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, receive_text))
    app.add_error_handler(error_handler)
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
