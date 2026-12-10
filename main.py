import asyncio
import fcntl
import json
import logging
import math
import time
import os
import re
import secrets
from ipaddress import IPv4Address, AddressValueError
from subprocess import TimeoutExpired

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import rakbot
from cluster import Cluster, MAX_TOTAL
from resources import MIB, memory_budget, launch_headroom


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
    task = context.bot_data.get("launch_task")
    return (task is not None and not task.done()) or any(
        item["process"].poll() is None for item in bots(context).values()
    )


def process_rss_kib(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as file:
            for line in file:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def resource_snapshot(data):
    budget = memory_budget()
    if budget is None:
        return None
    samples = [process_rss_kib(entry["process"].pid)
               for entry in data.get("bots", {}).values() if entry["process"].poll() is None]
    reserve, per_client, slots = launch_headroom(budget, [v for v in samples if v is not None])
    return (*budget, reserve, per_client, slots)


def resource_summary(data):
    snapshot = resource_snapshot(data)
    if snapshot is None:
        return "Лимит контейнера не обнаружен; защитный порог RAM недоступен."
    used, limit, reserve, per_client, slots = snapshot
    return (f"RAM контейнера: {used / MIB:.1f} / {limit / MIB:.1f} МиБ ({100 * used / limit:.1f}%)\n"
            f"Свободно: {max(0, limit - used) / MIB:.1f} МиБ\n"
            f"Резерв: {reserve / MIB:.1f} МиБ\n"
            f"Расчёт на новый процесс: {per_client / MIB:.1f} МиБ\n"
            f"Дополнительных процессов по RAM: примерно {slots} (без учёта CPU и BOT_MAX)")


def memory_summary(data):
    pids = [os.getpid()] + [entry["process"].pid for entry in data.get("bots", {}).values()
                            if entry["process"].poll() is None]
    readings = [process_rss_kib(pid) for pid in pids]
    available = [value for value in readings if value is not None]
    if not available:
        return ""
    return (f"\nRAM процессов (RSS): {sum(available) / 1024:.1f} МиБ"
            f" ({len(available)}/{len(pids)} измерено; общая память может учитываться повторно)")


def batch_summary(data):
    entries = data.get("bots", {})
    total = data.get("batch_total", len(entries))
    attempted = data.get("batch_attempted", len(entries))
    active = [entry for entry in entries.values() if entry["process"].poll() is None]
    states = [read_state(entry) for entry in active]
    connected = sum(state in ("idle", "registering", "logging_in", "authenticated", "submitted", "closed", "timeout") for state in states)
    return (
        f"Запущено процессов: {len(active)}/{total}\n"
        f"Соединение установлено: {connected}\n"
        f"Вход подтверждён: {states.count('authenticated')}\n"
        f"Регистрация отправлена: {states.count('submitted')}\n"
        f"Ожидают соединения: {states.count('connecting')}\n"
        f"В очереди: {max(0, total - attempted)}\n"
        f"Не работают: {max(0, attempted - len(active))}"
    )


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
    rows = [
        [("👤 Существующий аккаунт", "mode:existing")],
        [("🤖 Авто", "mode:auto")],
        [("📊 Статус", "status"), ("⏹ Остановить всех", "stop")],
        [("🎁 Промокоды — все аккаунты", "promo_group")],
        [("💬 Периодические сообщения — группа", "repeat_group")],
        [("⏹ Остановить периодические сообщения", "repeat_group_stop")],
        [("📈 Ресурсы хостинга", "resources")],
    ]
    if os.getenv("CLUSTER_ROLE", "").strip().lower() == "master":
        rows += [[("🖥 Узлы и общая RAM", "cluster_status")],
                 [("👥 Аккаунты Worker", "remote_accounts")],
                 [("Запустить тестовые клиенты", "cluster_start"), ("Остановить тестовые клиенты", "cluster_stop")]]
    return keyboard(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    context.user_data.clear()
    active = sum(entry["process"].poll() is None for entry in bots(context).values())
    await update.effective_message.reply_text(f"Bbot — выберите режим подключения или действие.\nАктивных RakBot: {active}. /status — управление.", reply_markup=menu())


async def begin_mode(update, context, mode):
    if running(context):
        await update.effective_message.reply_text("Уже есть запущенные RakBot. Откройте /status для управления ими.", reply_markup=menu())
        return
    context.user_data.clear()
    if mode == "existing":
        context.user_data.update(step="ip", mode=mode, count=1, accounts=[])
        await update.effective_message.reply_text("Введите IP-адрес игрового сервера:", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    context.user_data.update(step="count", mode=mode)
    limit = max_bots()
    choices = sorted({n for n in (1, 2, 3, 5, 10, 15, 20, limit) if 1 <= n <= limit})
    rows = [[(str(n), f"count:{n}") for n in choices[i:i + 4]] for i in range(0, len(choices), 4)]
    rows.append([("↩ Назад", "menu")])
    await update.effective_message.reply_text(
        f"Выберите количество аккаунтов кнопкой или введите число от 1 до {limit}:",
        reply_markup=keyboard(rows),
    )


async def set_count(update, context, value):
    data = context.user_data
    limit = max_bots()
    if data.get("step") != "count" or data.get("mode") != "auto":
        await update.effective_message.reply_text("Выбор устарел. Откройте /start и выберите режим заново.", reply_markup=menu())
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

    if data.get("step") == "cluster_count":
        cluster = context.bot_data.get("cluster")
        if cluster is None or cluster.role != "master":
            data.clear()
            return
        if not re.fullmatch(r"[0-9]{1,3}", value) or not 1 <= int(value) <= MAX_TOTAL:
            await update.effective_message.reply_text(f"Введите число от 1 до {MAX_TOTAL}.")
            return
        data.clear()
        await update.effective_message.reply_text(await cluster.launch_group(int(value)), reply_markup=menu())
    elif data.get("step") in ("repeat_select", "repeat_text", "repeat_interval", "repeat_count"):
        await receive_repeat(update, context, value)
    elif data.get("step") == "control_input":
        await receive_control(update, context, value)
    elif data.get("step") == "count":
        logging.getLogger(__name__).info("Telegram account-count input received")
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
        data["step"] = "client_version"
        versions = [[("Обычная (как раньше)", "version:1547")],
                    [("Старая версия — 1626", "version:1626")]]
        if data["mode"] == "existing":
            versions.insert(0, [("ЗБТ 2 (CBT2) — 1630", "version:1630")])
        versions.append([("↩ Отмена", "menu")])
        prompt = "Выберите версию подключения:"
        if data["mode"] == "auto":
            prompt += "\nCBT2 (1630) доступен для существующих допущенных аккаунтов."
        await update.effective_message.reply_text(prompt, reply_markup=keyboard(versions))
    elif data.get("step") == "client_version":
        allowed_versions = (1547, 1626, 1630) if data["mode"] == "existing" else (1547, 1626)
        if value not in tuple(map(str, allowed_versions)):
            await update.effective_message.reply_text("Выберите " + ", ".join(map(str, allowed_versions)) + ".")
            return
        await select_version(update, context, int(value))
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


async def select_version(update, context, version):
    data = context.user_data
    if data.get("step") != "client_version" or version not in rakbot.CLIENT_VERSIONS:
        await update.effective_message.reply_text("Выбор устарел. Откройте /start.", reply_markup=menu())
        return
    if version == rakbot.CBT2_CLIENT_VERSION and data["mode"] != "existing":
        await update.effective_message.reply_text("Для CBT2 выберите вход в существующий допущенный тестовый аккаунт.")
        return
    data["client_version"] = version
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
    client_version = data["client_version"]
    data.clear()
    shared = context.bot_data
    shared.update(batch_total=count, batch_attempted=0, stop_launch=False)
    progress = await update.effective_chat.send_message(
        "📡 Статус подключений\n\nПодготовка запуска\n\n" + batch_summary(shared), reply_markup=menu()
    )
    shared["launch_task"] = asyncio.create_task(
        run_batch(shared, accounts, ip, port, mode, progress, client_version)
    )


async def run_batch(shared, accounts, ip, port, mode, progress, client_version):
    entries = shared["bots"]
    previous = progress.text

    async def publish(header="Поочерёдный запуск"):
        nonlocal previous
        text = f"📡 Статус подключений\nВерсия подключения: {client_version}\n\n" + header + "\n\n" + batch_summary(shared)
        if text != previous:
            try:
                await progress.edit_text(text, reply_markup=menu())
                previous = text
            except TelegramError:
                pass

    try:
        for number, (nick, password) in enumerate(accounts, 1):
            if shared["stop_launch"]:
                break
            snapshot = resource_snapshot(shared)
            if snapshot is not None and snapshot[-1] == 0:
                await publish("Очередь остановлена: недостаточно свободной RAM с учётом резерва")
                return
            shared["batch_attempted"] = number
            await publish(f"Подключение бота #{number} из {len(accounts)}")
            try:
                process, status = await asyncio.to_thread(rakbot.launch, ip, port, nick, mode, password, number, client_version)
            except Exception as exc:
                logging.getLogger(__name__).error("RakBot launch failed: %s", type(exc).__name__)
                if hasattr(progress, "reply_text"):
                    try:
                        await progress.reply_text(f"⚠️ Бот #{number}: ошибка запуска {type(exc).__name__}. Версия: {client_version}.")
                    except TelegramError:
                        pass
            else:
                entry = {"process": process, "status": status, "nick": nick,
                         "endpoint": f"{ip}:{port}", "client_version": client_version}
                entries[number] = entry
                deadline = asyncio.get_running_loop().time() + 60
                while not shared["stop_launch"] and process.poll() is None:
                    await publish(f"Подключение бота #{number} из {len(accounts)}")
                    state = read_state(entry)
                    if state in ("authenticated", "submitted"):
                        break
                    if state in ("timeout", "closed", "error", "registration_required", "nickname_taken",
                                 "connection_failed", "disconnected", "stopped", "handshake_timeout",
                                 "connection_rejected", "transport_error", "server_timeout"):
                        await stop_process(entry)
                        break
                    if asyncio.get_running_loop().time() >= deadline:
                        entry["launch_timeout"] = True
                        await stop_process(entry)
                        break
                    await asyncio.sleep(1)
            if not shared["stop_launch"] and number < len(accounts):
                deadline = asyncio.get_running_loop().time() + 10
                while not shared["stop_launch"]:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    await publish(f"Следующий бот #{number + 1} через {math.ceil(remaining)} сек.")
                    await asyncio.sleep(min(1, max(0, deadline - asyncio.get_running_loop().time())))
        await publish("Запуск остановлен" if shared["stop_launch"] else "Очередь запуска завершена")
    except Exception as exc:
        logging.getLogger(__name__).error("Batch launch failed: %s", type(exc).__name__)
        await publish("Ошибка очереди запуска")
    finally:
        accounts.clear()


async def cancel_launch(shared):
    shared["stop_launch"] = True
    task = shared.get("launch_task")
    if task is not None and not task.done():
        await task


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entries = bots(context)
    if not context.args and context.bot_data.get("batch_total"):
        await update.effective_message.reply_text(batch_summary(context.bot_data) + memory_summary(context.bot_data) + "\n\n" + resource_summary(context.bot_data), reply_markup=menu())
    if not entries:
        if not context.bot_data.get("batch_total"):
            await update.effective_message.reply_text("RakBot не запущен. /start — подключение.", reply_markup=menu())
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
        "handshake_timeout": "Тайм-аут сетевого рукопожатия",
        "connection_rejected": "Соединение отклонено",
        "transport_error": "Ошибка сетевого транспорта",
        "server_timeout": "Сервер перестал присылать пакеты",
        "disconnected": "Соединение потеряно",
        "stopped": "Остановлен",
        "error": "Ошибка движка",
        "registration_required": "Аккаунт не найден или сервер запросил регистрацию; вход остановлен",
        "nickname_taken": "Случайный ник уже занят; регистрация остановлена",
    }
    network_states = {"connecting", "idle", "connection_failed", "handshake_timeout",
                      "connection_rejected", "transport_error", "server_timeout", "disconnected"}
    prefix = "Соединение: " if state in network_states else "Авторизация: "
    message = prefix + labels.get(state, "Неизвестное состояние")
    version = details.get("client_version", entry.get("client_version"))
    if version is not None:
        message += f"\nВерсия подключения: {version}"
    failure = details.get("failure")
    if isinstance(failure, dict):
        message += f"\nКод: {failure.get('code', '?')}\nПоследняя ошибка: {failure.get('stage', '?')} — {failure.get('reason', '?')}"
    tutorial = details.get("tutorial")
    if tutorial == "waiting_quest":
        message += "\nПролог: ожидание начального задания и отправки регистрации."
    elif tutorial == "skip_attempted":
        message += "\nПролог: /stopq передана движку; ожидается окно подтверждения."
    elif tutorial == "finished":
        message += "\nПролог: прекращение подтверждено сервером."
        if details.get("cuffsoff_sent"):
            message += "\n/cuffsoff: команда отправлена (результат не подтверждён)."
        message += f"\nПромокоды: отправлено {details.get('promo_sent_count', 0)}/2."
    elif tutorial == "confirmation_sent":
        message += "\nПролог: «Прекратить» отправлено; выход ещё не подтверждён сервером."
    elif tutorial == "confirmation_failed":
        message += "\nПролог: не удалось отправить подтверждение. См. логи."
    elif tutorial == "skip_error":
        message += "\nПролог: ошибка отправки /stopq. См. логи."
    elif tutorial == "waiting_button":
        message += "\nОбучение: ожидается распознаваемая кнопка пропуска (старый процесс)."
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
    if process.poll() is None:
        rss = process_rss_kib(process.pid)
        if rss is not None:
            message += f"\nRAM процесса (RSS): {rss / 1024:.1f} МиБ"
    if entry.get("recovered"):
        message += "\nУправление восстановлено после перезапуска Telegram."
    repeated = rakbot.repeat_status(entry["status"])
    if process.poll() is None and repeated.get("active"):
        message += f"\nПериодические сообщения: осталось {repeated.get('remaining', 0)}"
    if entry.get("launch_timeout"):
        message += "\nПревышено время ожидания входа (60 секунд)."
    if process.poll() is not None:
        message = f"Процесс завершён (код {process.returncode}). Последнее состояние: {message}"
    return f"Бот #{number}\nСервер: {entry['endpoint']}\nНик: {entry['nick']}\n{message}"


def read_state(entry):
    path = entry["status"].with_name("state.json")
    if not path.is_file():
        path = entry["status"]
    try:
        info = path.stat()
        stamp = (path, info.st_ino, info.st_mtime_ns, info.st_size)
    except OSError:
        return "connecting"
    cached = entry.get("state_cache")
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        state = json.loads(path.read_text()).get("state", "connecting")
    except (OSError, ValueError, AttributeError):
        return "connecting"
    entry["state_cache"] = (stamp, state)
    return state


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
    await cancel_launch(context.bot_data)
    await asyncio.gather(*(stop_process(entry) for entry in entries.values()))
    context.user_data.pop("step", None)
    await update.effective_message.reply_text("Все RakBot остановлены.", reply_markup=menu())


def control_keyboard(prefix):
    return keyboard([
        [("📝 Текст", f"b:{prefix}:text"), ("🔘 Кнопки", f"b:{prefix}:buttons")],
        [("💬 Чат / команды", f"b:{prefix}:chat"), ("🚶 Ходьба", f"b:{prefix}:walk")],
        [("🎁 Промокоды", f"b:{prefix}:promo")],
        [("🎁 Промокоды — все аккаунты", "promo_group")],
        [("💬 Периодические сообщения", f"b:{prefix}:repeat")],
        [("👥 Выбрать несколько аккаунтов", "repeat_group")],
        [("⏹ Остановить отправку", f"b:{prefix}:repeat_stop")],
        [("🛑 Стоп движения", f"b:{prefix}:halt"), ("📍 Координаты", f"b:{prefix}:coords")],
        [("📋 Диалоги", f"b:{prefix}:dialog"), ("👤 Персонаж", f"b:{prefix}:character")],
        [("👥 Игроки", f"b:{prefix}:players"), ("🎒 Инвентарь", f"b:{prefix}:inventory")],
        [("🔧 Интерфейсы", f"b:{prefix}:interfaces")],
        [("↩ К боту", f"b:{prefix}:status"), ("↩ Меню", "menu")],
    ])


def repeat_ready(entry):
    details = read_status(entry)
    return (entry["process"].poll() is None and rakbot.repeat_status(entry["status"]).get("supported")
            and details.get("state") in ("authenticated", "submitted") and details.get("spawn_queued"))


def any_repeat_busy(context):
    return any(item["process"].poll() is None and rakbot.repeat_busy(item["status"]) for item in bots(context).values())


async def repeat_action(update, context, number, action):
    entry = selected_bot(context, [number])
    markup = control_keyboard(f"{context.bot_data['batch']}:{number}")
    if entry is None or entry["process"].poll() is not None:
        await update.effective_message.reply_text("Бот не работает.", reply_markup=markup)
        return
    if not rakbot.repeat_status(entry["status"]).get("supported"):
        await update.effective_message.reply_text("Этот игровой процесс запущен старой версией. Обычный чат доступен, периодическая отправка — только для новых процессов.", reply_markup=markup)
        return
    if action == "repeat_stop":
        rakbot.write_json_atomic(entry["status"].with_name("repeat_request.json"), {"stop": True})
        context.user_data.clear()
        await update.effective_message.reply_text("Запрос остановки передан.", reply_markup=markup)
        return
    if not repeat_ready(entry):
        await update.effective_message.reply_text("Дождитесь авторизации и спавна.", reply_markup=markup)
        return
    if any_repeat_busy(context):
        await update.effective_message.reply_text("Уже есть активная периодическая отправка. Сначала остановите её.", reply_markup=markup)
        return
    context.user_data.clear()
    context.user_data.update(step="repeat_text", repeat_number=number, repeat_batch=context.bot_data["batch"])
    await update.effective_message.reply_text("Введите обычный текст или VIP-команду > /v привет всем. Используйте только там, где периодическая отправка разрешена.", reply_markup=keyboard([[("↩ Отмена", "menu")]]))


async def repeat_group_action(update, context, action):
    context.user_data.clear()
    if action == "repeat_group_stop":
        stopped = 0
        for entry in bots(context).values():
            if entry["process"].poll() is None and rakbot.repeat_busy(entry["status"]):
                rakbot.write_json_atomic(entry["status"].with_name("repeat_request.json"), {"stop": True})
                stopped += 1
        await update.effective_message.reply_text(f"Запрос остановки передан для {stopped} аккаунтов.", reply_markup=menu())
        return
    if any_repeat_busy(context):
        await update.effective_message.reply_text("Сначала остановите текущую периодическую отправку.", reply_markup=menu())
        return
    ready = {number: entry for number, entry in sorted(bots(context).items())
             if repeat_ready(entry) and rakbot.repeat_status(entry["status"]).get("group_supported") is True}
    if not ready:
        await update.effective_message.reply_text("Нет готовых аккаунтов новой версии. Перезапустите игровые процессы и дождитесь спавна.", reply_markup=menu())
        return
    context.user_data.update(step="repeat_select", repeat_batch=context.bot_data["batch"])
    listing = "\n".join(f"{n}: {entry['nick']}" for n, entry in ready.items())
    await update.effective_message.reply_text("Выберите номера аккаунтов через пробел (например 1 3 5) или «все».\n" + listing[:2700],
                                              reply_markup=keyboard([[("↩ Отмена", "menu")]]))


async def receive_repeat(update, context, value):
    data = context.user_data
    if data.get("repeat_batch") != context.bot_data.get("batch"):
        data.clear()
        await update.effective_message.reply_text("Выбор устарел. Откройте меню заново.", reply_markup=menu())
        return
    if data["step"] == "repeat_select":
        ready = {str(n): entry for n, entry in sorted(bots(context).items())
                 if repeat_ready(entry) and rakbot.repeat_status(entry["status"]).get("group_supported") is True}
        numbers = list(ready) if value.casefold() == "все" else list(dict.fromkeys(value.replace(",", " ").split()))
        if not numbers or len(numbers) > rakbot.REPEAT_COUNT_MAX or any(n not in ready for n in numbers):
            await update.effective_message.reply_text("Укажите номера готовых аккаунтов из списка (не более 100).")
            return
        data.update(step="repeat_text", repeat_numbers=numbers)
        await update.effective_message.reply_text("Введите текст или > /v привет всем. Аккаунты отправляют по очереди с общим интервалом.")
        return
    numbers = data.get("repeat_numbers") or [data.get("repeat_number")]
    grouped = "repeat_numbers" in data
    entries = [selected_bot(context, [n]) if isinstance(n, str) else None for n in numbers]
    if any(entry is None or not repeat_ready(entry) or
           (grouped and not rakbot.repeat_status(entry["status"]).get("group_supported")) for entry in entries):
        data.clear()
        await update.effective_message.reply_text("Один из аккаунтов недоступен. Выберите аккаунты заново.", reply_markup=menu())
        return
    size = len(entries)
    max_interval = rakbot.REPEAT_MAX // size
    max_count = rakbot.REPEAT_COUNT_MAX // size
    if data["step"] == "repeat_text":
        if value.startswith(">"):
            value = value[1:].strip()
        if not rakbot.valid_repeat_text(value):
            await update.effective_message.reply_text("Введите текст или > /v сообщение, до 240 байт UTF-8, без переносов.")
            return
        data.update(step="repeat_interval", repeat_text=value)
        await update.effective_message.reply_text(f"Введите общий интервал в секундах ({rakbot.REPEAT_MIN}–{max_interval}).")
        return
    if data["step"] == "repeat_interval":
        if not re.fullmatch(r"[0-9]{1,4}", value) or not rakbot.REPEAT_MIN <= int(value) <= max_interval:
            await update.effective_message.reply_text("Некорректный интервал.")
            return
        data.update(step="repeat_count", repeat_interval=int(value))
        await update.effective_message.reply_text(f"Введите количество сообщений на аккаунт (1–{max_count}, общий лимит {rakbot.REPEAT_COUNT_MAX}).")
        return
    if not re.fullmatch(r"[0-9]{1,3}", value) or not 1 <= int(value) <= max_count:
        await update.effective_message.reply_text(f"Введите число от 1 до {max_count}.")
        return
    if any_repeat_busy(context):
        await update.effective_message.reply_text("Сначала остановите текущую периодическую отправку.")
        return
    count, interval = int(value), data["repeat_interval"]
    queued = []
    try:
        for i, entry in enumerate(entries):
            path = entry["status"].with_name("repeat_request.json")
            job = {"text": data["repeat_text"], "interval": interval * size, "count": count, "time": time.time()}
            if grouped:
                job["initial_delay"] = interval * (i + 1)
            rakbot.write_json_atomic(path, job)
            queued.append(path)
    except OSError:
        for path in queued:
            try:
                rakbot.write_json_atomic(path, {"stop": True})
            except OSError:
                pass
        data.clear()
        await update.effective_message.reply_text("Не удалось поставить всю группу в очередь. Переданы запросы остановки уже поставленным аккаунтам; проверьте статус.", reply_markup=menu())
        return
    data.clear()
    markup = menu() if grouped else control_keyboard(f"{context.bot_data['batch']}:{numbers[0]}")
    await update.effective_message.reply_text(f"Запрос передан: аккаунтов {size}, по {count} сообщений; общий интервал {interval} сек., отправка по очереди.", reply_markup=markup)


async def promo_group_action(update, context):
    context.user_data.clear()
    totals = {"queued": 0, "done": 0, "busy": 0, "waiting": 0, "old": 0, "error": 0}
    for number, entry in sorted(bots(context).items()):
        if entry["process"].poll() is not None:
            continue
        details = read_status(entry)
        if details.get("promo_sent_count", 0) >= 2:
            totals["done"] += 1
            continue
        if "promo_ready" not in details:
            totals["old"] += 1
            continue
        path = entry["status"].with_name("control_request.json")
        if details.get("promo_active") or path.exists() or rakbot.repeat_busy(entry["status"]):
            totals["busy"] += 1
            continue
        if not details.get("promo_ready"):
            totals["waiting"] += 1
            continue
        try:
            rakbot.write_json_atomic(path, {"action": "promo", "value": None, "time": time.time()})
        except OSError:
            totals["error"] += 1
        else:
            totals["queued"] += 1
    await update.effective_message.reply_text(
        "Промокоды — аккаунты этого контейнера\n"
        f"Поставлено в очередь: {totals['queued']}\n"
        f"Оба кода уже отправлены: {totals['done']}\n"
        f"Заняты: {totals['busy']}\n"
        f"Ожидают авторизации, спавна или окончания пролога: {totals['waiting']}\n"
        f"Нет нового статуса (старый процесс или запуск): {totals['old']}\n"
        f"Ошибки записи: {totals['error']}\n"
        "Результат активации проверяйте в логах каждого аккаунта.",
        reply_markup=menu(),
    )


async def queue_control(update, context, entry, number, action, value=None, dialog=None):
    prefix = f"{context.bot_data['batch']}:{number}"
    markup = control_keyboard(prefix)
    if entry["process"].poll() is not None:
        await update.effective_message.reply_text("Процесс не работает.", reply_markup=markup)
        return
    path = entry["status"].with_name("control_request.json")
    if path.exists():
        await update.effective_message.reply_text("Предыдущее действие ещё ожидает обработки.", reply_markup=markup)
        return
    job = {"action": action, "value": value, "time": time.time()}
    if dialog:
        job.update(dialog_id=dialog.get("dialog_id"), dialog_updated=dialog.get("updated_at"))
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(job, ensure_ascii=False))
        tmp.replace(path)
    except OSError:
        await update.effective_message.reply_text("Не удалось записать запрос движку.", reply_markup=markup)
        return
    await update.effective_message.reply_text("Действие поставлено в очередь. Результат — в логах или разделе управления.", reply_markup=markup)


async def receive_control(update, context, value):
    data = context.user_data
    number, action = data.get("control_number"), data.get("control_action")
    entry = selected_bot(context, [number]) if isinstance(number, str) else None
    if entry is None or data.get("control_batch") != context.bot_data.get("batch"):
        data.clear()
        await update.effective_message.reply_text("Выбор устарел.", reply_markup=menu())
        return
    dialog = data.get("control_dialog")
    try:
        if action == "walk":
            parts = value.replace(",", " ").split()
            if len(parts) != 3:
                raise ValueError()
            value = [float(part) for part in parts]
            if not all(math.isfinite(part) for part in value):
                raise ValueError()
        elif action == "chat":
            if value.startswith(">"):
                value = value[1:].strip()
            if not value or len(value.encode("utf-8")) > 240:
                raise ValueError()
        elif action == "dialog":
            if value.casefold() == "закрыть":
                value = -1
            elif re.fullmatch(r"[1-9][0-9]{0,3}", value):
                value = int(value) - 1
            else:
                raise ValueError()
        elif action == "buttons":
            match = re.fullmatch(r"(npc|textdraw)\s+([0-9]{1,9})", value, re.IGNORECASE)
            if not match:
                raise ValueError()
            action, value = match[1].lower(), int(match[2])
        else:
            raise ValueError()
    except ValueError:
        await update.effective_message.reply_text("Некорректный ввод. Повторите или вернитесь в меню.")
        return
    data.clear()
    await queue_control(update, context, entry, number, action, value, dialog)


async def show_control(update, context, number, action):
    entry = selected_bot(context, [number])
    if entry is None:
        await update.effective_message.reply_text("Бот не найден.", reply_markup=menu())
        return
    prefix = f"{context.bot_data['batch']}:{number}"
    markup = control_keyboard(prefix)
    title = f"Бот #{number} — {entry['nick']}"
    if context.user_data.get("step") in ("control_input", "repeat_select", "repeat_text", "repeat_interval", "repeat_count"):
        context.user_data.clear()
    details = read_status(entry)
    result = details.get("control_result")
    character = details.get("character") or {}
    if action == "control":
        await update.effective_message.reply_text(title + "\nВыберите действие:" + (f"\nПоследний результат: {result}" if result else ""), reply_markup=markup)
        return
    if action == "promo":
        if not repeat_ready(entry) or any_repeat_busy(context):
            await update.effective_message.reply_text("Дождитесь спавна и остановите периодическую отправку.", reply_markup=markup)
            return
        await queue_control(update, context, entry, number, action)
        return
    if action in ("halt", "players", "inventory"):
        if action == "inventory" and details.get("inventory") is not None:
            await update.effective_message.reply_text(title + "\nПоследний полученный инвентарь:\n" + str(details["inventory"])[:1800])
        if action == "players" and details.get("players_view") is not None:
            await update.effective_message.reply_text(title + "\nПоследний список игроков:\n" + str(details["players_view"])[:1800])
        await queue_control(update, context, entry, number, action)
        return
    if action in ("coords", "character"):
        if action == "coords":
            values = {"Позиция движка": character.get("position"), "Позиция от сервера": details.get("position"),
                      "Цель движения": character.get("target"), "Контрольная точка (x,y,z,радиус)": details.get("checkpoint")}
        else:
            values = {"ID": character.get("id"), "Здоровье": character.get("health"),
                      "Броня": character.get("armour"), "Баланс": character.get("money"),
                      "Скин": character.get("skin"), "Интерьер": character.get("interior"),
                      "Состояние": character.get("sync"), "Управление заблокировано": details.get("frozen")}
        body = "\n".join(f"{key}: {value if value is not None else 'нет данных'}" for key, value in values.items())
        await update.effective_message.reply_text(title + "\n" + body, reply_markup=markup)
        return
    if action in ("chat", "walk", "dialog", "buttons"):
        if entry["process"].poll() is not None:
            await update.effective_message.reply_text("Процесс не работает.", reply_markup=markup)
            return
        dialog = character.get("dialog") if action == "dialog" else None
        if action == "dialog":
            if not dialog or dialog.get("dialog_id") in (None, -1, 65535):
                await update.effective_message.reply_text("Движок не видит открытого диалога.", reply_markup=markup)
                return
            prompt = (f"{dialog.get('dialog_title', '')}\n{dialog.get('dialog_info', '')}\n"
                      f"Кнопки: {dialog.get('dialog_button1', '')} / {dialog.get('dialog_button2', '')}\n"
                      "Введите номер строки с 1 (для простого диалога — 1), или «закрыть».")
        elif action == "chat":
            prompt = "Введите сообщение. Для игровой команды поставьте > перед ней, например > /help. Команды Telegram без > не передаются в игру."
        elif action == "walk":
            prompt = "Введите X Y Z через пробел, например 2742.06 -2445.18 21.81."
        else:
            offered = details.get("screen_buttons") or []
            prompt = "\n".join(map(str, offered))[:2200] + "\nДля выбора введите NPC ID или TextDraw ID (например NPC 12). Поддерживаются только эти два типа."
        context.user_data.clear()
        context.user_data.update(step="control_input", control_number=number,
                                 control_batch=context.bot_data["batch"], control_action=action,
                                 control_dialog=dialog)
        await update.effective_message.reply_text(title + "\n" + prompt[:2700], reply_markup=markup)
        return
    key, heading = {
        "text": ("screen_text", "Последний полученный текст (включая историю)"),
        "buttons": ("screen_buttons", "Последние распознанные кнопки (актуальность не гарантирована)"),
        "interfaces": ("interface_events", "Последние входящие интерфейсы (UTC, до 20 событий, данные ограничены)"),
    }[action]
    values = details.get(key)
    if action == "interfaces" and isinstance(values, list):
        values = [
            f"{event['time']} UTC | ID {event['id']} | {event['name']}\n{event['json']}"
            for event in values
        ]
    if values is None:
        body = "Данные пока не получены. Перезапустите игровой процесс после обновления."
    elif not values:
        body = "Движок пока не получил соответствующих элементов."
    else:
        body = "\n\n".join(str(value) for value in values)
    message = title + "\n" + heading + "\n\n" + body
    for offset in range(0, len(message), 3000):
        await update.effective_message.reply_text(message[offset:offset + 3000], reply_markup=markup if offset + 3000 >= len(message) else None)


async def remote_account_action(update, context, action):
    cluster = context.bot_data.get("cluster")
    if cluster is None or cluster.role != "master":
        return
    context.user_data.clear()
    message = update.effective_message
    if action == "remote_accounts":
        rows = [[(f"Worker #{i + 2}", f"remote:list:{i}:0")] for i in range(len(cluster.urls))]
        rows.append([("↩ Меню", "menu")])
        await message.reply_text("Выберите контейнер Worker." if cluster.urls else "Нет настроенных Worker. Проверьте CLUSTER_WORKERS.",
                                 reply_markup=keyboard(rows))
        return
    parts = action.split(":")
    if len(parts) < 4 or not re.fullmatch(r"[0-9]", parts[2]):
        return
    index = int(parts[2])
    if not 0 <= index < len(cluster.urls):
        await message.reply_text("Узел не найден.", reply_markup=menu())
        return
    url = cluster.urls[index]
    kind = parts[1]
    if kind == "list" and len(parts) == 4 and re.fullmatch(r"[0-9]{1,5}", parts[3]):
        result = await cluster.request(url, "accounts")
        if not result or not re.fullmatch(r"[0-9a-f]{8}", str(result.get("batch", ""))) or not isinstance(result.get("accounts"), list):
            await message.reply_text(f"Worker #{index + 2} недоступен или использует старую версию.", reply_markup=menu())
            return
        batch = result["batch"]
        accounts = [item for item in result["accounts"] if isinstance(item, dict)
                    and type(item.get("number")) is int and 1 <= item["number"] <= 999999999]
        page = min(int(parts[3]), max(0, (len(accounts) - 1) // 10))
        rows = []
        for item in accounts[page * 10:(page + 1) * 10]:
            icon = "🟢" if item.get("active") else "⚪"
            rows.append([(f"{icon} #{item['number']} {str(item.get('nick', ''))[:40]}",
                          f"remote:view:{index}:{batch}:{item['number']}")])
        nav = []
        if page:
            nav.append(("◀", f"remote:list:{index}:{page - 1}"))
        if (page + 1) * 10 < len(accounts):
            nav.append(("▶", f"remote:list:{index}:{page + 1}"))
        if nav:
            rows.append(nav)
        rows += [[("🔄 Обновить список", f"remote:list:{index}:{page}")], [("↩ Узлы", "remote_accounts"), ("↩ Меню", "menu")]]
        await message.reply_text(f"Worker #{index + 2}: {len(accounts)} аккаунтов. Страница {page + 1}.", reply_markup=keyboard(rows))
        return
    if len(parts) != 5 or not re.fullmatch(r"[0-9a-f]{8}", parts[3]) or not re.fullmatch(r"[0-9]{1,9}", parts[4]):
        return
    if kind not in ("view", "logs", "confirm", "stop", "repeat_stop"):
        return
    batch, number = parts[3:]
    suffix = f"{index}:{batch}:{number}"
    endpoint = f"accounts/{batch}/{number}"
    back = [("↩ Аккаунты", f"remote:list:{index}:0"), ("↩ Меню", "menu")]
    rows = [[("🔄 Обновить", f"remote:view:{suffix}"), ("📋 Логи", f"remote:logs:{suffix}")],
            [("⏹ Остановить аккаунт", f"remote:confirm:{suffix}")],
            [("⏹ Остановить периодические сообщения", f"remote:repeat_stop:{suffix}")], back]
    if kind in ("stop", "repeat_stop"):
        result = await cluster.request(url, endpoint + "/" + kind, {})
        if result and result.get("accepted") is True:
            text = "Аккаунт остановлен." if kind == "stop" else "Запрос остановки периодических сообщений передан."
        else:
            text = "Узел не подтвердил действие. Проверьте состояние аккаунта."
        await message.reply_text(text, reply_markup=keyboard(rows))
        return
    result = await cluster.request(url, endpoint)
    if not result:
        await message.reply_text("Аккаунт недоступен или список устарел. Откройте список заново.", reply_markup=keyboard([back]))
        return
    title = f"Worker #{index + 2} — аккаунт #{number}: {str(result.get('nick', ''))[:40]}"
    if kind == "confirm":
        await message.reply_text(title + "\nОстановить именно этот игровой процесс?",
                                 reply_markup=keyboard([[("Да, остановить", f"remote:stop:{suffix}")],
                                                        [("↩ Отмена", f"remote:view:{suffix}")]]))
        return
    if kind == "logs":
        events = result.get("events", [])
        content = "\n".join(str(item) for item in events) if isinstance(events, list) else ""
        await message.reply_text(title + "\n" + (content[:3400] or "Событий пока нет."), reply_markup=keyboard(rows))
        return
    char = result.get("character")
    if not isinstance(char, dict):
        char = {}
    values = {"Сервер": result.get("endpoint"), "Состояние": result.get("state"),
              "Процесс": "работает" if result.get("active") else "остановлен",
              "Версия": result.get("client_version"), "Пролог": result.get("tutorial"),
              "Промокодов отправлено": result.get("promo_sent_count"),
              "Позиция сервера": result.get("position"), "Позиция движка": char.get("position"),
              "Здоровье": char.get("health"), "Броня": char.get("armour"),
              "Баланс": char.get("money"), "Скин": char.get("skin"),
              "Интерьер": char.get("interior"), "Синхронизация": char.get("sync"),
              "Периодическая отправка": "активна или в очереди" if result.get("repeat_active") else "нет"}
    text = "\n".join(f"{key}: {value if value is not None else 'нет данных'}" for key, value in values.items())
    await message.reply_text(title + "\n" + text[:3400], reply_markup=keyboard(rows))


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
    elif action in ("version:1547", "version:1626", "version:1630"):
        await select_version(update, context, int(action.split(":")[1]))
    elif action == "saved":
        data = context.user_data
        if data.get("step") == "password" and rakbot.profile_path(data["ip"], data["port"], data["pending_nick"]).is_file():
            await accept_password(update, context, None)
    elif action == "remote_accounts" or action.startswith("remote:"):
        await remote_account_action(update, context, action)
    elif action in ("cluster_status", "cluster_start", "cluster_stop"):
        cluster = context.bot_data.get("cluster")
        if cluster is None or cluster.role != "master":
            return
        context.user_data.clear()
        if action == "cluster_status":
            await update.effective_message.reply_text(await cluster.summary(), reply_markup=menu())
        elif action == "cluster_stop":
            await update.effective_message.reply_text(await cluster.stop_group(), reply_markup=menu())
        else:
            context.user_data["step"] = "cluster_count"
            await update.effective_message.reply_text("Введите количество существующих тестовых аккаунтов (1–100). Цель фиксируется в настройках узлов; автоматическая регистрация и групповой чат не запускаются.",
                                                      reply_markup=keyboard([[("↩ Отмена", "menu")]]))
    elif action == "resources":
        await update.effective_message.reply_text("Ресурсы хостинга\n\n" + resource_summary(context.bot_data) + memory_summary(context.bot_data), reply_markup=menu())
    elif action == "promo_group":
        await promo_group_action(update, context)
    elif action in ("repeat_group", "repeat_group_stop"):
        await repeat_group_action(update, context, action)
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
        if parts[3] in ("control", "text", "buttons", "interfaces", "chat", "walk", "halt", "coords", "character", "players", "inventory", "dialog", "promo") and len(parts) == 4:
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
    if (isinstance(update, Update) and update.effective_user is not None
            and update.effective_chat is not None and update.effective_chat.type == "private"
            and allowed(update)):
        try:
            await update.effective_chat.send_message("Не удалось выполнить действие. Откройте /start и попробуйте снова.")
        except TelegramError:
            pass


async def notify_worker_exits(app):
    owner = int(os.environ["BOT_OWNER_ID"])
    while True:
        for number, entry in list(app.bot_data.get("bots", {}).items()):
            process = entry["process"]
            if process.poll() is None or entry.get("exit_notified"):
                continue
            details = read_status(entry)
            failure = details.get("failure")
            state = details.get("state", "unknown")
            if process.returncode == 0 and not entry.get("launch_timeout") and not failure:
                entry["exit_notified"] = True
                continue
            version = details.get("client_version", entry.get("client_version", "?"))
            message = f"⚠️ Бот #{number}: процесс завершён\nВерсия: {version}\nКод процесса: {process.returncode}\nСостояние: {state}"
            if entry.get("launch_timeout"):
                message += "\nПричина контроллера: истекли 60 секунд ожидания входа."
            if isinstance(failure, dict):
                message += f"\nКод ошибки: {failure.get('code', '?')}\nЭтап: {failure.get('stage', '?')}\nПричина: {failure.get('reason', 'не передана')}"
            else:
                message += "\nДвижок не сохранил подробную причину завершения; причина сервера неизвестна."
            try:
                await app.bot.send_message(owner, message[:3500])
            except TelegramError:
                continue
            entry["exit_notified"] = True
        await asyncio.sleep(3)


async def startup(app):
    await app.bot_data["cluster"].serve()
    app.bot_data["exit_monitor"] = asyncio.create_task(notify_worker_exits(app))


async def shutdown(app):
    # Stop creating new workers, but do not terminate existing sessions.
    monitor = app.bot_data.pop("exit_monitor", None)
    if monitor is not None:
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)
    await app.bot_data["cluster"].close()
    await cancel_launch(app.bot_data)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    int(os.environ["BOT_OWNER_ID"])
    max_bots()
    rakbot.DATA.mkdir(mode=0o700, exist_ok=True)
    controller_lock = (rakbot.DATA / "controller.lock").open("a")
    try:
        fcntl.flock(controller_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        controller_lock.close()
        raise SystemExit("Another Bbot controller is already running")
    app = Application.builder().token(os.environ["BOT_TOKEN"]).post_init(startup).post_stop(shutdown).build()
    restored = rakbot.recover_workers()
    app.bot_data.update(bots=restored, batch=secrets.token_hex(4),
                        batch_total=len(restored), batch_attempted=len(restored), stop_launch=True)
    app.bot_data["cluster"] = Cluster(app.bot_data, resource_snapshot, max_bots, run_batch, cancel_launch, stop_process)
    logging.getLogger(__name__).info("Restored %d running RakBot workers", len(restored))
    app.add_handler(CommandHandler("start", start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("status", status_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("stop", stop_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("logs", logs_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("spawn", spawn_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, receive_text))
    app.add_error_handler(error_handler)
    try:
        app.run_polling(allowed_updates=["message", "callback_query"])
    finally:
        controller_lock.close()


if __name__ == "__main__":
    main()
