import asyncio
from io import BytesIO
from html import escape
import json
import logging
import math
import shutil
import threading
import time
import os
import re
import secrets
from ipaddress import IPv4Address, AddressValueError
from subprocess import TimeoutExpired
from urllib.parse import urlsplit

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import rakbot
import stations
import brversion
import cbt2_transfer
from chatmatch import is_allowed_autotext
from resources import MIB, memory_budget, launch_headroom
from proxy_check import configured_test
import free_proxies
import map_capture
from tempfile import TemporaryDirectory
from pathlib import Path


EXAMPLE_SERVER = ("80.66.82.51", 5125)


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


_RSS_KIB_CACHE: dict[int, tuple[float, int]] = {}


def process_rss_kib(pid):
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return None
    now = time.monotonic()
    cached = _RSS_KIB_CACHE.get(pid_int)
    if cached is not None and now - cached[0] < 2.0:
        return cached[1]
    try:
        with open(f"/proc/{pid_int}/status", encoding="utf-8") as file:
            for line in file:
                if line.startswith("VmRSS:"):
                    val = int(line.split()[1])
                    _RSS_KIB_CACHE[pid_int] = (now, val)
                    if len(_RSS_KIB_CACHE) > 256:
                        _RSS_KIB_CACHE.clear()
                    return val
    except (OSError, ValueError, IndexError):
        pass
    return None


def bot_memory_kib(process):
    if process is None:
        return None
    mem_fn = getattr(process, "memory_kib", None)
    if callable(mem_fn):
        try:
            value = mem_fn()
            return int(value) if value and value > 0 else None
        except Exception:
            pass
    pid = getattr(process, "pid", None)
    return process_rss_kib(pid) if pid is not None else None


def _active_dodge_processes(data):
    runner = data.get("dodge_runner")
    if not isinstance(runner, dict):
        return []
    return [
        entry["process"]
        for entry in list((runner.get("active_entries") or {}).values())
        if entry.get("process") is not None and entry["process"].poll() is None
    ]


def resource_snapshot(data):
    budget = memory_budget()
    if budget is None:
        return None
    samples = [bot_memory_kib(entry["process"])
               for entry in data.get("bots", {}).values() if entry["process"].poll() is None]
    samples.extend(bot_memory_kib(proc) for proc in _active_dodge_processes(data))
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
            f"Расчёт на нового бота: {per_client / MIB:.1f} МиБ\n"
            f"Дополнительных ботов по RAM: примерно {slots} (без учёта CPU и BOT_MAX)")


def memory_summary(data):
    active = [entry["process"] for entry in data.get("bots", {}).values()
              if entry["process"].poll() is None]
    active.extend(_active_dodge_processes(data))
    unique_pids = list(dict.fromkeys([os.getpid()] + [
        proc.pid for proc in active if getattr(proc, "pid", None) is not None
    ]))
    readings = [process_rss_kib(pid) for pid in unique_pids]
    available = [value for value in readings if value is not None]
    if not available:
        return ""
    summary = f"\nRAM приложения всего (RSS): {sum(available) / 1024:.1f} МиБ"
    if active:
        per_bot = [bot_memory_kib(proc) for proc in active]
        per_bot = [v for v in per_bot if v is not None]
        if per_bot:
            avg_mib = (sum(per_bot) / len(per_bot)) / 1024
            summary += f"\nВес 1 бота в памяти: ~{avg_mib:.1f} МиБ (активно: {len(active)})"
    return summary


def batch_summary(data):
    entries = data.get("bots", {})
    total = data.get("batch_total", len(entries))
    attempted = data.get("batch_attempted", len(entries))
    active = [entry for entry in entries.values() if entry["process"].poll() is None]
    snapshots = [read_state_info(entry) for entry in active]
    states = [item.get("state", "connecting") for item in snapshots]
    connected = sum(state in ("idle", "registering", "logging_in", "authenticated", "submitted") for state in states)
    in_world = sum(world_evidence(item) for item in snapshots)
    pending_raw = data.get("batch_pending_count")
    in_queue = pending_raw if type(pending_raw) is int else max(0, total - attempted)
    dead_count = sum(
        1
        for entry in entries.values()
        if entry["process"].poll() is not None and not entry.get("queued_retry")
    )
    return (
        f"Запущено процессов: {len(active)}/{total}\n"
        f"Соединение установлено: {connected}\n"
        f"🟢 В игре (получены игровые данные): {in_world}\n"
        f"Вход подтверждён протоколом: {states.count('authenticated')}\n"
        f"Регистрация отправлена, ждём игровые данные: {sum(item.get('state') == 'submitted' and not world_evidence(item) for item in snapshots)}\n"
        f"Ожидают соединения: {states.count('connecting')}\n"
        f"В очереди: {in_queue}\n"
        f"Не работают: {dead_count}"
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


async def show_screen(update, text, **kwargs):
    """Edit a button's message; commands and text input start a new screen."""
    query = update.callback_query
    if query is not None and not getattr(query.message, "has_protected_content", False):
        try:
            return await query.edit_message_text(text, **kwargs)
        except BadRequest as exc:
            reason = str(exc).casefold()
            if "message is not modified" in reason:
                return
            if not any(item in reason for item in ("message to edit not found", "message can't be edited", "message cannot be edited")):
                raise
    return await update.effective_chat.send_message(text, **kwargs)


async def show_long_screen(update, title, body, markup):
    # Keep the current menu editable; preserve long diagnostics in separate pages.
    chunks = [body[i:i + 3000] for i in range(0, len(body), 3000)] or [""]
    await show_screen(update, title + "\n\n" + chunks[0], reply_markup=markup)
    for index, chunk in enumerate(chunks[1:], 2):
        await update.effective_message.reply_text(f"{title} ({index}/{len(chunks)})\n\n" + chunk)


_SETTINGS_CACHE = (None, None, {})


def load_settings():
    global _SETTINGS_CACHE
    path = rakbot.DATA / "settings.json"
    cached_path, cached_stamp, cached_data = _SETTINGS_CACHE
    try:
        st = path.stat()
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        if cached_path == path and cached_stamp == stamp:
            return dict(cached_data)
        data = json.loads(path.read_text())
        parsed = data if isinstance(data, dict) else {}
        _SETTINGS_CACHE = (path, stamp, parsed)
        return dict(parsed)
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    global _SETTINGS_CACHE
    data = load_settings()
    data.update(changes)
    rakbot.DATA.mkdir(mode=0o700, exist_ok=True)
    path = rakbot.DATA / "settings.json"
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        os.fchmod(file.fileno(), 0o600)
        json.dump(data, file, ensure_ascii=False)
    tmp.replace(path)
    try:
        st = path.stat()
        _SETTINGS_CACHE = (path, (st.st_ino, st.st_mtime_ns, st.st_size), dict(data))
    except OSError:
        _SETTINGS_CACHE = (None, None, {})


def proxy_enabled():
    return load_settings().get("proxy") is True


def save_proxy(enabled):
    save_settings(proxy=enabled)


def auto_upgrade_enabled():
    return load_settings().get("auto_upgrade", True) is not False


def message_running(shared):
    task = shared.get("message_task")
    return task is not None and not task.done()


def stop_messages(shared):
    task = shared.pop("message_task", None)
    if task is not None and not task.done():
        task.cancel()
    number = shared.pop("message_bot", None)
    entries = shared.get("bots", {})
    targets = entries.values() if number == "auto" else [entries.get(number)]
    for entry in targets:
        if entry is None:
            continue
        proc = entry.get("process")
        clear_fn = getattr(proc, "clear_scheduled_chat", None)
        if callable(clear_fn):
            clear_fn()
            continue
        path = entry["status"].with_name("control_request.json")
        try:
            if json.loads(path.read_text()).get("action") == "scheduled_chat":
                path.unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            pass


def message_options():
    data = load_settings()
    texts = data.get("message_texts", [])
    interval = data.get("message_interval", 5)
    if not isinstance(texts, list) or not all(is_allowed_autotext(t) for t in texts):
        texts = []
    if type(interval) is not int or not 5 <= interval <= 86400:
        interval = 5
    return texts, interval


def auto_messages_enabled():
    return load_settings().get("message_auto") is True


def message_settings_keyboard():
    auto_label = "🟢 Автозапуск: ВКЛ" if auto_messages_enabled() else "⚪ Автозапуск: ВЫКЛ"
    return keyboard([
        [(auto_label, "settings:text_auto")],
        [("📝 Список текстов", "settings:text_list")],
        [("⏱ Интервал", "settings:text_interval")],
        [("⏹ Остановить автотекст", "settings:text_stop")],
        [("↩ Назад", "settings")],
    ])


async def show_message_settings(update, context, action):
    context.user_data.clear()
    if action in ("settings:text_stop", "settings:text_auto"):
        enabled = action == "settings:text_auto" and not auto_messages_enabled()
        try:
            save_settings(message_auto=enabled)
        except OSError:
            await show_screen(update, "Не удалось сохранить настройки.", reply_markup=message_settings_keyboard())
            return
        if not enabled and (action == "settings:text_stop" or context.bot_data.get("message_bot") == "auto"):
            stop_messages(context.bot_data)
    texts, interval = message_options()
    if action == "settings:text_list":
        context.user_data["step"] = "message_texts"
        body = (
            "Пришлите тексты одним сообщением, каждый с новой строки (до 20, до 240 байт каждый). "
            "«Очистить» удалит список. Поддерживаются обычный чат и чат-команды (например, /v текст, /s текст, /n текст)."
        )
    elif action == "settings:text_interval":
        context.user_data["step"] = "message_interval"
        body = "Введите интервал в секундах от 5 до 86400."
    else:
        active = context.bot_data.get("message_bot") if message_running(context.bot_data) else None
        active_text = "автоочередь" if active == "auto" else active if active is not None else "нет"
        auto = "ВКЛ" if auto_messages_enabled() else "ВЫКЛ"
        body = f"📝 Тексты для автосообщений\nИнтервал: {interval} сек.\nАвтозапуск: {auto}\nАктивный бот: {active_text}\n\n"
        body += ("\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1))[:2500] if texts else "Список пуст.")
        body += ("\n\nАвтотекст работает на каждом боте на каждом сервере, пока включён "
                 "(боты пишут по очереди с задержкой 1 сек. друг после друга, не одновременно)."
                 "\nОдин общий интервал для всех аккаунтов. Ручной запуск: Статус → нужный бот → Автотекст.")
    await show_screen(update, body, reply_markup=message_settings_keyboard())


async def receive_message_settings(update, context, value):
    step = context.user_data.get("step")
    if step == "message_texts":
        texts = [] if value.casefold() == "очистить" else list(dict.fromkeys(t.strip() for t in value.splitlines() if t.strip()))
        if len(texts) > 20 or any(not is_allowed_autotext(t) for t in texts):
            await show_screen(
                update,
                "До 20 текстов (каждый до 240 байт). Разрешены обычные фразы и чат-команды вроде «/v текст», «/s текст», «/n текст». Повторите.",
            )
            return
        changes = {"message_texts": texts}
    else:
        if not re.fullmatch(r"[0-9]{1,5}", value) or not 5 <= int(value) <= 86400:
            await show_screen(update, "Введите от 5 до 86400 секунд.")
            return
        changes = {"message_interval": int(value)}
    try:
        save_settings(**changes)
    except OSError:
        await show_screen(update, "Не удалось сохранить настройки.")
        return
    stop_messages(context.bot_data)
    await show_message_settings(update, context, "settings:texts")


def is_cbt2_entry(entry):
    ep = str(entry.get("endpoint") or "")
    if ":" not in ep:
        return False
    host, raw_port = ep.rsplit(":", 1)
    try:
        return brversion.is_version_endpoint(host.strip(), int(raw_port))
    except (TypeError, ValueError):
        return False


def cbt2_autotext_ready(entry, state_info=None):
    if state_info is None:
        state_info = read_state_info(entry)
    if "cbt2_autotext_ready" in state_info:
        return bool(state_info["cbt2_autotext_ready"])
    if not is_cbt2_entry(entry):
        return True
    details = read_status(entry)
    if "cbt2_autotext_ready" in details:
        return bool(details["cbt2_autotext_ready"])
    cbt = details.get("cbt2_setup")
    if isinstance(cbt, dict) and cbt.get("enabled"):
        return cbt.get("state") in ("done", "partial")
    return False


def autotext_ready(entry):
    if entry["process"].poll() is not None:
        return False
    state = read_state_info(entry)
    return state.get("state") == "authenticated" or world_evidence(state)


def all_accounts_ready_for_broadcast(shared):
    """True only when no batch accounts are still connecting and all live accounts entered the game."""
    entries = shared.get("bots") or {}
    if not entries:
        return False
    launch = shared.get("launch_task")
    launch_active = launch is not None and not launch.done()
    if launch_active and not shared.get("batch_queue_settled", False):
        return False
    if int(shared.get("batch_pending_count") or 0) > 0:
        return False
    if int(shared.get("batch_connecting_count") or 0) > 0:
        return False
    total = int(shared.get("batch_total") or 0)
    attempted = int(shared.get("batch_attempted") or 0)
    if launch_active and total > 0 and attempted < total and not shared.get("stop_launch"):
        return False
    live_entries = []
    for entry in entries.values():
        if entry.get("launch_pending") or entry.get("spawn_relogging"):
            return False
        if entry["process"].poll() is None:
            live_entries.append(entry)
        elif launch_active and not entry.get("stop_requested") and not entry.get("requeued"):
            if entry.get("entered") or read_state(entry) == "server_loading":
                return False
    if not live_entries:
        return False
    for entry in live_entries:
        st_info = read_state_info(entry)
        if not world_evidence(st_info):
            return False
        if not cbt2_autotext_ready(entry, st_info):
            return False
    return True


def queue_scheduled_message(entry, texts):
    job = {"action": "scheduled_chat", "value": secrets.choice(texts), "time": time.time()}
    proc = entry.get("process")
    enq = getattr(proc, "enqueue_control", None)
    if callable(enq):
        return bool(enq(job))
    path = entry["status"].with_name("control_request.json")
    if path.exists():
        return False
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False))
    tmp.replace(path)
    return True


async def periodic_messages(shared, entry, texts, interval):
    try:
        next_send_at = time.monotonic() + interval
        while entry["process"].poll() is None:
            if not autotext_ready(entry):
                return
            entries = shared.get("bots") or {}
            batch_waiting = (
                (len(entries) > 1 or (shared.get("launch_task") is not None and not shared["launch_task"].done()))
                and not all_accounts_ready_for_broadcast(shared)
            )
            if batch_waiting or not cbt2_autotext_ready(entry):
                await asyncio.sleep(min(1.0, max(0.05, interval)))
                continue
            remaining = next_send_at - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(min(1.0, remaining))
                continue
            queue_scheduled_message(entry, texts)
            next_send_at = time.monotonic() + interval
    except OSError:
        logging.getLogger(__name__).warning("Autotext stopped: request write failed")


BOT_CHAT_STAGGER_SEC = 1.0


async def periodic_auto_messages(shared, texts, interval):
    try:
        next_send_at = time.monotonic() + interval
        while True:
            entries = shared.get("bots", {})
            launch = shared.get("launch_task")
            if (launch is None or launch.done()) and not any(
                    entry["process"].poll() is None for entry in entries.values()):
                return
            if not all_accounts_ready_for_broadcast(shared):
                await asyncio.sleep(min(1.0, max(0.05, interval)))
                continue
            remaining = next_send_at - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(min(1.0, remaining))
                continue
            round_started_at = time.monotonic()
            last_sent_at = 0.0
            for idx, entry in enumerate(list(entries.values()), 1):
                if (launch is None or launch.done()) and not any(
                        item["process"].poll() is None for item in shared.get("bots", {}).values()):
                    return
                if not all_accounts_ready_for_broadcast(shared):
                    break
                if entry["process"].poll() is not None:
                    continue
                if last_sent_at > 0.0 and BOT_CHAT_STAGGER_SEC > 0:
                    stagger_deadline = last_sent_at + BOT_CHAT_STAGGER_SEC
                    while True:
                        wait_rem = stagger_deadline - time.monotonic()
                        if wait_rem <= 0:
                            break
                        if (launch is None or launch.done()) and not any(
                                item["process"].poll() is None for item in shared.get("bots", {}).values()):
                            return
                        await asyncio.sleep(min(0.2, wait_rem))
                    if entry["process"].poll() is not None or not all_accounts_ready_for_broadcast(shared):
                        continue
                st_info = read_state_info(entry)
                if world_evidence(st_info) and cbt2_autotext_ready(entry, st_info):
                    if queue_scheduled_message(entry, texts):
                        last_sent_at = time.monotonic()
                if idx % 25 == 0:
                    await asyncio.sleep(0)
            base_next = round_started_at + interval
            if last_sent_at > 0.0 and BOT_CHAT_STAGGER_SEC > 0:
                next_send_at = max(base_next, last_sent_at + BOT_CHAT_STAGGER_SEC)
            else:
                next_send_at = time.monotonic() + interval
    except OSError:
        logging.getLogger(__name__).warning("Autotext stopped: request write failed")


async def toggle_messages(update, context, number):
    entry = selected_bot(context, [number])
    shared = context.bot_data
    if entry is None:
        await show_screen(update, "Бот не найден.", reply_markup=menu())
        return
    if message_running(shared):
        if shared.get("message_bot") == int(number):
            stop_messages(shared)
            message = "Автотекст остановлен."
        elif shared.get("message_bot") == "auto":
            message = "Работает автоочередь. Отключите её в настройках текстов для ручного запуска."
        else:
            message = "Автотекст уже работает на другом боте. Сначала остановите его."
    else:
        texts, interval = message_options()
        if not texts:
            message = "Сначала заполните список текстов в настройках."
        elif not autotext_ready(entry):
            message = "Нужен работающий бот с подтверждённым входом."
        else:
            shared["message_bot"] = int(number)
            shared["message_task"] = asyncio.create_task(periodic_messages(shared, entry, texts, interval))
            if cbt2_autotext_ready(entry):
                message = f"Автотекст включён. Первое сообщение через {interval} сек. Остановить можно здесь или в настройках."
            else:
                message = "Автотекст включён и запустится автоматически сразу после завершения автопрокачки CBT2."
    await show_screen(update, message, reply_markup=bot_keyboard(context, int(number), entry))


def manage_keyboard():
    return keyboard([
        [("🚶 Идти за персонажем", "manage:follow")],
        [("🔁 Повтор текста", "manage:repeat")],
        [("🚉 Спавн", "manage:spawn")],
        [("↩ Назад", "status")],
    ])


def spawn_keyboard():
    rows = [[(name, f"manage:spawn:{index}")]
            for index, name in enumerate(stations.STATION_NAMES)]
    rows.append([("↩ Назад", "manage")])
    return keyboard(rows)


async def show_manage(update, context, note=""):
    shared = context.bot_data
    follow = shared.get("follow_target")
    repeat = shared.get("repeat_target")
    spawn = shared.get("spawn_target")
    body = ("🎛 Управление ботами\n\n"
            f"🚶 Боты идут за: {follow if follow else 'не выбрано'}\n"
            f"🔁 Боты повторяют текст: {repeat if repeat else 'не выбрано'}\n"
            f"🚉 Спавн: {spawn if spawn else 'не выбрано'}\n\n"
            "«Идти за персонажем»: укажи ник — каждый бот пойдёт за ним в реальном времени, "
            "как только тот появится в зоне видимости.\n"
            "«Повтор текста»: укажи ник своего персонажа — все боты по очереди (с интервалом 1 сек.) "
            "повторят каждое его сообщение в чате.\n"
            "«Спавн»: выбери вокзал из списка — каждый бот будет перезаходить в игру, пока "
            "не окажется в 500 м от выбранного вокзала (ближайшие вокзалы вместо координат "
            "видны в статусе бота).\n"
            "Чтобы отключить функцию, пришли «Стоп» в её пункте.\n")
    if note:
        body += "\n" + note
    await show_screen(update, body, reply_markup=manage_keyboard())


async def receive_manage(update, context, value):
    data = context.user_data
    step = data.get("step")
    shared = context.bot_data
    text = value.strip()
    if text.casefold() in ("стоп", "stop", "выкл", "off"):
        target = None
        note = "Функция выключена."
    elif step == "manage_spawn":
        target = stations.match_station(text)
        if target is None:
            await show_screen(update,
                              "Не нашёл такой вокзал. Выбери кнопкой из списка или пришли "
                              "точное название, либо «Стоп», чтобы выключить.",
                              reply_markup=spawn_keyboard())
            return
        note = (f"Готово: каждый бот перезаходит в игру, пока не окажется на вокзале "
                f"{target} (500 м).")
    elif re.fullmatch(r"[A-Za-z0-9_\[\]]{1,32}", text):
        target = text.casefold()
        note = f"Готово: {'боты идут за ' if step == 'manage_follow' else 'боты повторяют текст '} {text}."
    else:
        await show_screen(update, "Некорректный ник: буквы, цифры, _ и [] до 32 символов, либо «Стоп».",
                          reply_markup=manage_keyboard())
        return
    data.clear()
    shared[{"manage_follow": "follow_target", "manage_repeat": "repeat_target",
            "manage_spawn": "spawn_target"}[step]] = target
    broadcast_manage(shared)
    start_manage_sync(shared)
    start_spawn_sync(shared)
    await show_manage(update, context, note)


def queue_bot_control(entry, action, value):
    job = {"action": action, "value": value, "time": time.time()}
    proc = entry.get("process")
    enq = getattr(proc, "enqueue_control", None)
    if callable(enq):
        return bool(enq(job))
    path = entry["status"].with_name("control_request.json")
    if path.exists():
        return False
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False))
    tmp.replace(path)
    return True


def broadcast_manage(shared):
    targets = {"follow": shared.get("follow_target"), "repeat": shared.get("repeat_target")}
    pending = 0
    for entry in shared.get("bots", {}).values():
        if entry["process"].poll() is not None:
            continue
        st_info = read_state_info(entry)
        details = None
        for action, value in targets.items():
            key = f"{action}_target"
            if key in st_info:
                cur = st_info.get(key)
            else:
                if details is None:
                    details = read_status(entry)
                cur = details.get(key)
            norm_cur = cur.casefold() if isinstance(cur, str) and cur else None
            norm_val = value.casefold() if isinstance(value, str) and value else None
            if norm_cur == norm_val:
                continue
            if queue_bot_control(entry, action, value):
                pending += 1
    return pending


async def manage_sync(shared):
    try:
        while True:
            broadcast_manage(shared)
            if not shared.get("follow_target") and not shared.get("repeat_target"):
                break
            await asyncio.sleep(5)
    except OSError:
        logging.getLogger(__name__).warning("Manage sync stopped: request write failed")
    finally:
        shared.pop("manage_task", None)


def start_manage_sync(shared):
    task = shared.get("manage_task")
    if task is None or task.done():
        shared["manage_task"] = asyncio.create_task(manage_sync(shared))


async def spawn_relog(shared, number, entry, target):
    """Перезайти тем же аккаунтом: цель — спавн в 500 м от вокзала target."""
    ip, _, port = str(entry.get("endpoint") or "").partition(":")
    if not ip or not port:
        return
    mode = entry.get("mode") or "existing"
    # Повторный заход уже зарегистрированного аккаунта — это логин, а не новая
    # регистрация. Иначе сервер отвечает «Ник уже занят» (r=1) и процесс падает.
    if mode == "auto" and entry.get("account_ready"):
        mode = "existing"
    attempts = int(entry.get("spawn_attempts") or 0) + 1
    entry["spawn_attempts"] = attempts
    entry["spawn_note"] = f"Ищет спавн {target} — перезаход №{attempts}"
    entry["spawn_next_try"] = time.monotonic() + 25
    entry.pop("spawn_wait_since", None)
    entry.pop("nick_busy_since", None)
    entry.pop("state_cache", None)
    entry["spawn_relogging"] = True
    try:
        process = entry.get("process")
        if process is not None and process.poll() is None:
            await stop_process(entry)
        if (shared.get("spawn_target") != target or shared.get("stop_launch")
                or entry.get("stop_requested")):
            return
        relog_proxy = None if brversion.is_direct_only_endpoint(ip, int(port)) else entry.get("proxy_slot")
        process, status = await asyncio.to_thread(
            rakbot.launch, ip, int(port), entry["nick"], mode,
            entry.get("password"), relog_proxy, bool(entry.get("tutorial_enabled")))
        entry.update(process=process, status=status, entered=False, proxy=bool(relog_proxy))
        if shared.get("stop_launch") or entry.get("stop_requested"):
            await stop_process(entry)
    except Exception as exc:
        entry["spawn_note"] = f"Перезаход №{attempts} не удался: {type(exc).__name__}"
    finally:
        entry.pop("spawn_relogging", None)


STUCK_RELOG_SECONDS = 90  # дольше не заходит в игру — перекатываем спавн заново
NICK_BUSY_WAIT = 75       # «Ник занят»/«нужна регистрация» — ждём перед повтором


async def spawn_tick(shared):
    target = shared.get("spawn_target")
    if not target:
        return
    now = time.monotonic()
    for number, entry in list((shared.get("bots") or {}).items()):
        if shared.get("spawn_target") != target or shared.get("stop_launch"):
            return
        if (entry.get("mode") in ("check", "secret") or entry.get("requeued")
                or entry.get("launch_pending") or entry.get("stop_requested")
                or entry.get("spawn_relogging")):
            continue
        if entry.get("spawn_ok_target") == target:
            continue
        if now < float(entry.get("spawn_next_try") or 0):
            continue
        try:
            process = entry.get("process")
            alive = process is not None and process.poll() is None
            details = read_status(entry)
            state = read_state(entry)
            # Сервер шлёт координаты редко (OnSetPosition); живая позиция — в character.
            character = details.get("character") or {}
            coords = details.get("position") or character.get("position")
            if not isinstance(coords, (list, tuple)) or len(coords) != 3:
                coords = None
            entered = state in ("authenticated", "submitted")
            if not alive:
                entry.pop("spawn_wait_since", None)
                if state in ("nickname_taken", "registration_required"):
                    busy_since = entry.get("nick_busy_since")
                    if busy_since is None:
                        busy_since = now
                        entry["nick_busy_since"] = now
                    waited = int(now - busy_since)
                    if waited < NICK_BUSY_WAIT:
                        label = ("ник уже занят на сервере" if state == "nickname_taken"
                                 else "сервер требует регистрацию")
                        entry["spawn_note"] = (f"Ищет спавн {target} — {label}; "
                                               f"повтор через {NICK_BUSY_WAIT - waited} с")
                        continue
                    entry.pop("nick_busy_since", None)
                elif state in ("connection_rejected", "kicked", "auth_password_rejected"):
                    entry["spawn_note"] = f"Поиск спавна остановлен: сервер отклонил вход ({state})"
                    continue
                await spawn_relog(shared, number, entry, target)
            elif entered and coords is not None:
                entry.pop("spawn_wait_since", None)
                if stations.station_at(coords) == target:
                    entry["spawn_ok_target"] = target
                    entry["spawn_note"] = f"На спавне {target} ✓"
                else:
                    await spawn_relog(shared, number, entry, target)
            else:
                waiting_since = entry.get("spawn_wait_since")
                if waiting_since is None:
                    entry["spawn_wait_since"] = now
                    entry["spawn_note"] = f"Ищет спавн {target} — заходит в игру"
                elif now - waiting_since > STUCK_RELOG_SECONDS:
                    entry.pop("spawn_wait_since", None)
                    entry["spawn_note"] = (f"Ищет спавн {target} — не зашёл за "
                                           f"{STUCK_RELOG_SECONDS} с, перекатываю")
                    await spawn_relog(shared, number, entry, target)
                else:
                    entry["spawn_note"] = (f"Ищет спавн {target} — заходит в игру "
                                           f"({int(now - waiting_since)} с)")
        except Exception as exc:
            logging.getLogger(__name__).warning("Spawn tick failed for #%s: %s",
                                                number, type(exc).__name__)


async def spawn_sync(shared):
    try:
        while shared.get("spawn_target"):
            await spawn_tick(shared)
            await asyncio.sleep(5)
    except OSError:
        logging.getLogger(__name__).warning("Spawn sync stopped: write failed")
    finally:
        shared.pop("spawn_task", None)


def start_spawn_sync(shared):
    task = shared.get("spawn_task")
    if shared.get("spawn_target") and (task is None or task.done()):
        shared["spawn_task"] = asyncio.create_task(spawn_sync(shared))


def normalize_proxy(value):
    if not value.lower().startswith("socks5://"):
        value = "socks5://" + value
    parsed = urlsplit(value)
    ip = IPv4Address(parsed.hostname or "")
    if (not ip.is_global or ip.is_multicast or not parsed.port
            or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("Invalid public SOCKS5 address")
    return value


PROXY_PER_IP_DEFAULT = 5


def mask_proxy(value):
    """Скрыть логин/пароль прокси для показа в Telegram."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "***"
    if not parsed.hostname or not parsed.port:
        return str(value)
    auth = f"{parsed.username}:***@" if parsed.username else ""
    return f"socks5://{auth}{parsed.hostname}:{parsed.port}"


def proxy_pool():
    raw = load_settings().get("proxy_pool")
    pool = []
    for item in raw if isinstance(raw, list) else []:
        try:
            address = normalize_proxy(str(item))
        except ValueError:
            continue
        if address not in pool:
            pool.append(address)
    return pool


def proxy_pings():
    raw = load_settings().get("proxy_pings")
    return dict(raw) if isinstance(raw, dict) else {}


def proxy_cap():
    try:
        value = int(load_settings().get("proxy_cap") or PROXY_PER_IP_DEFAULT)
    except (TypeError, ValueError):
        value = PROXY_PER_IP_DEFAULT
    return min(50, max(1, value))


def proxy_slots():
    """Выходные IP-слоты: своё соединение первым (до лимита аккаунтов на IP),
    затем все найденные прокси. Выключенный переключатель «Прокси» — только
    прямое соединение; прокси необязательны. Первые аккаунты идут со своего IP
    без прокси, остальные — через найденные адреса пула."""
    if not proxy_enabled():
        return [None]
    return [None] + proxy_pool()


def active_slot_counts(shared):
    counts = {}
    for entry in (shared.get("bots") or {}).values():
        process = entry.get("process")
        if process is None or process.poll() is not None:
            continue
        ep_ip, _, ep_port = str(entry.get("endpoint") or "").partition(":")
        if ep_ip and ep_port.isdecimal() and brversion.is_direct_only_endpoint(ep_ip, int(ep_port)):
            continue
        key = entry.get("proxy_slot", "__legacy__")
        counts[key] = counts.get(key, 0) + 1
    return counts


def pick_proxy(shared, exclude=()):
    """Слот для следующего бота: сначала прямое соединение (своё IP — первые
    аккаунты без прокси, до лимита), затем наименее загруженный прокси.
    None — мест нет. `exclude` — адреса, уже показавшие себя нерабочими."""
    excluded = set(exclude or ())
    slots = proxy_slots()
    counts = active_slot_counts(shared)
    cap = proxy_cap()
    best = None
    for index, address in enumerate(slots):
        if address in excluded:
            continue
        used = counts.get(address, 0)
        if used >= cap:
            continue
        if address is None:
            return {"index": index, "address": None, "used": used, "label": "напрямую"}
        if best is None or used < counts.get(best[1], 0):
            best = (index, address)
    if best is None:
        return None
    index, address = best
    return {"index": index, "address": address, "used": counts.get(address, 0),
            "label": mask_proxy(address) if address else "напрямую"}


def proxy_udp_ok(url):
    lines = configured_test(url)
    return len(lines) == 4 and all(line.startswith("✅") for line in lines)


async def refresh_free_proxies(shared, progress, count=50):
    """Найти до `count` рабочих SOCKS5-прокси с UDP: перемешать всех кандидатов
    и проверять, пока не наберётся `count` прошедших или пока кандидаты не
    кончатся. Пинг каждого прошедшего показывается, но на выбор не влияет —
    принимается каждый, кто прошёл UDP-проверку. Прошедшие идут в пул и сразу
    используются ботами."""
    previous = ""

    async def edit(text):
        nonlocal previous
        if text == previous:
            return
        previous = text
        try:
            await progress.edit_text(text)
        except TelegramError:
            pass

    try:
        await edit(f"🆓 Проверка прокси (до {count})\n\nЗагружаю списки…")
        source_state = {}
        candidates = await asyncio.to_thread(free_proxies.gather, source_state)
        if not candidates:
            await edit("🆓 Проверка прокси\n\nСписки недоступны, локальное зерно пусто.")
            return
        if source_state.get("live"):
            origin = (f"Открытые списки: {source_state['live']} адресов "
                      f"({source_state.get('sources_ok', 0)}/{len(free_proxies.SOURCES)} ответили) "
                      f"+ зерно {source_state.get('seed', 0)}")
        else:
            origin = (f"Открытые списки не ответили — только зерно: "
                      f"{source_state.get('seed', 0)} адресов")
        await edit(f"🆓 Проверка прокси (до {count})\n\n{origin}\n"
                   f"Кандидатов в пуле: {len(candidates)} (перемешаны — каждый прогон другие адреса)\n"
                   f"Ищу до {count} прокси с рабочим UDP — проверяю кандидатов по очереди, "
                   f"пинг не влияет на выбор…")
        state = {"done": 0, "total": 0, "passed": []}
        worker = asyncio.create_task(asyncio.to_thread(
            free_proxies.verify, candidates, proxy_udp_ok, state, None, None, count))
        while not worker.done():
            await asyncio.sleep(2.0)
            await edit(f"🆓 Проверка прокси (до {count})\n\nПроверено {state['done']} из {state['total']}\n"
                       f"Прошли UDP: {len(state['passed'])}")
        passed = await worker
        passed.sort(key=lambda item: item[1])
        existing = proxy_pool()
        pings = proxy_pings()
        added = []
        for address, ping_ms in passed:
            normalized = normalize_proxy(address)
            pings[normalized] = ping_ms
            if normalized not in existing and normalized not in added:
                added.append(normalized)
        if added or passed:
            save_settings(proxy_pool=existing + added, proxy_pings=pings)
        note = (f"Добавлено в пул: {len(added)}." if added
                else "Новых рабочих адресов нет — пул не изменён.")
        rows = [f"{index}. {mask_proxy(address)} — {ping_ms} мс"
                for index, (address, ping_ms) in enumerate(passed[:15], 1)]
        if len(passed) > 15:
            rows.append(f"… ещё {len(passed) - 15}")
        listing = "\n".join(rows) or "— ни один не прошёл —"
        tail = ("Боты идут через все найденные прокси." if proxy_enabled()
                else "Чтобы боты пошли через прокси, включи переключатель «Прокси» в настройках.")
        await edit(f"🆓 Проверка прокси (до {count})\n\nПроверено: {state['done']} из {state['total']}\n"
                   f"Прошли UDP: {len(passed)}\n{note}\n\nПинг прошедших:\n{listing}\n\n{tail}")
    except OSError:
        await edit("🆓 Проверка прокси\n\nНе удалось загрузить списки.")
    finally:
        shared.pop("proxy_free_running", None)


async def start_proxy_refresh(update, context, count):
    count = min(200, max(1, int(count)))
    if context.bot_data.get("proxy_free_running"):
        await show_screen(update, "Проверка уже выполняется.", reply_markup=keyboard([[("↩ Настройки", "settings")]]))
        return
    context.user_data.clear()
    context.bot_data["proxy_free_running"] = True
    progress = await update.effective_chat.send_message(
        f"🆓 Проверка прокси (до {count})\n\nЗагружаю списки…")
    asyncio.create_task(refresh_free_proxies(context.bot_data, progress, count))


async def recheck_pool(shared, progress):
    """Перепроверить весь пул: UDP-ASSOCIATE + пинг каждого адреса."""
    previous = ""

    async def edit(text):
        nonlocal previous
        if text == previous:
            return
        previous = text
        try:
            await progress.edit_text(text)
        except TelegramError:
            pass

    try:
        pool = proxy_pool()
        bare = [address.split("://", 1)[-1] for address in pool]
        state = {"done": 0, "total": 0, "passed": []}
        worker = asyncio.create_task(asyncio.to_thread(
            free_proxies.verify, bare, proxy_udp_ok, state))
        while not worker.done():
            await asyncio.sleep(2.0)
            await edit(f"🔍 Проверка пула\n\nПроверено {state['done']} из {state['total']}")
        passed = await worker
        pings = {}
        rows = []
        for bare_address, ping_ms in sorted(passed, key=lambda item: item[1]):
            address = normalize_proxy(bare_address)
            pings[address] = ping_ms
            rows.append(f"✅ {mask_proxy(address)} — {ping_ms} мс")
        for address in pool:
            if address not in pings:
                rows.append(f"❌ {mask_proxy(address)} — не прошёл")
        save_settings(proxy_pings=pings)
        tail = f"\n… ещё {len(rows) - 25}" if len(rows) > 25 else ""
        await edit(f"🔍 Проверка пула\n\nПроверено: {len(pool)}, прошли: {len(pings)}\n\n"
                   + "\n".join(rows[:25]) + tail + "\n\nПинг обновлён.")
    except OSError:
        await edit("🔍 Проверка пула\n\nСетевая ошибка.")
    finally:
        shared.pop("proxy_free_running", None)


async def show_settings(update, context, toggle=False, tutorial_toggle=False,
                        auto_upgrade_toggle=False, cap_delta=0):
    context.user_data.clear()
    enabled = proxy_enabled()
    message = "⚙️ Настройки"
    tutorial = load_settings().get("tutorial") is True
    auto_upgrade = auto_upgrade_enabled()
    if tutorial_toggle:
        try:
            save_settings(tutorial=not tutorial)
            tutorial = not tutorial
        except OSError:
            message += "\nНе удалось сохранить настройки."
    if auto_upgrade_toggle:
        try:
            save_settings(auto_upgrade=not auto_upgrade)
            auto_upgrade = not auto_upgrade
        except OSError:
            message += "\nНе удалось сохранить настройки."
    if toggle:
        try:
            save_proxy(not enabled)
            enabled = not enabled
        except OSError:
            message += "\nНе удалось сохранить настройки."
    if cap_delta:
        try:
            save_settings(proxy_cap=min(50, max(1, proxy_cap() + cap_delta)))
        except OSError:
            message += "\nНе удалось сохранить настройки."
    pool = proxy_pool()
    cap = proxy_cap()
    message += "\nПрокси: " + ("включён — первые аккаунты со своего IP, остальные через найденные прокси" if enabled
                               else "выключен — боты идут напрямую")
    if enabled and not pool:
        message += "\nПул пуст: первые аккаунты пойдут со своего IP, дальше нужен «🆓 Найти прокси»."
    pings = proxy_pings()
    if pool:
        fastest = min(pool, key=lambda address: pings.get(address, 10 ** 9))
        ping_note = (f", быстрый — {mask_proxy(fastest)} ({pings[fastest]} мс)"
                     if fastest in pings else "")
        message += f"\nНайдено прокси: {len(pool)}{ping_note}"
    else:
        message += "\nНайдено прокси: 0"
    message += f"\nЛимит аккаунтов на IP: {cap}"
    message += (f" — свои {cap} без прокси + {len(pool)} прокси × {cap}" if pool
                else f" — свои {cap} без прокси")
    message += "\nАвтопрокачка (ЗБТ): " + (
        "включена — VIP Silver 365д + прокачка до 3 ур." if auto_upgrade else "выключена"
    )
    message += "\nДядя Слава (только Авто): " + ("включён — подходы и диалоги, сложные этапы вручную" if tutorial else "выключен — пропуск обучения")
    manual_version = brversion.override_value()
    message += "\nВерсия клиента (4 сервера): " + (f"вручную: {manual_version}" if manual_version
                                                   else "авто (brvercheck cbt2)")
    message += "\nИзменение применяется к следующему запуску, текущие подключения не меняются."
    markup = keyboard([
        [("Прокси: " + ("🟢 ВКЛ" if enabled else "⚪ ВЫКЛ"), "settings:proxy")],
        [("🆓 Найти прокси", "settings:proxy_free"), ("🔍 Проверить пул", "settings:proxy_check")],
        [("🗑 Очистить пул", "settings:proxy_clear")],
        [("➖ Лимит", "settings:cap:-1"), (f"Лимит: {cap}", "settings:cap:0"), ("➕ Лимит", "settings:cap:1")],
        [("Автопрокачка: " + ("🟢 ВКЛ" if auto_upgrade else "⚪ ВЫКЛ"), "settings:auto_upgrade")],
        [("Дядя Слава: " + ("🟢 ВКЛ" if tutorial else "⚪ ВЫКЛ"), "settings:tutorial")],
        [("🧩 Версия клиента", "settings:version")],
        [("📝 Тексты", "settings:texts")],
        [("↩ Назад", "menu")],
    ])
    await show_screen(update, message, reply_markup=markup)


def menu():
    return keyboard([
        [("👤 Аккаунты", "section:accounts"), ("🔍 Чек ник", "section:check")],
        [("🔐 Secret", "section:secret"), ("🧪 Тесты", "section:tests")],
        [("📊 Статус", "status"), ("⏹ Остановить всех", "stop")],
        [("📈 Ресурсы хостинга", "resources"), ("⚙️ Настройки", "settings")],
    ])


async def show_section(update, context, section):
    back = [("↩ Меню", "menu")]
    if section == "accounts":
        await show_screen(
            update,
            "👤 Аккаунты\n\n"
            "👤 Существующий аккаунт — вход по паролю, один клиент.\n"
            "🤖 Авто — новые аккаунты с автоматической генерацией ников и паролей.\n"
            "🏎 New Dodge — автофарм Dodge SRT Tomahawk на CBT2 (80.66.82.19:7030, 5 потоков).",
            reply_markup=keyboard([
                [("👤 Существующий аккаунт", "mode:existing"), ("🤖 Авто", "mode:auto")],
                [("🏎 New Dodge", "dodge:menu")],
                back,
            ]),
        )
    elif section == "check":
        await show_screen(
            update,
            "🔍 Чек ник\n\n"
            "Кинь ники игроков одним сообщением: один ник — одна строка, без паролей.\n"
            "Бот зайдёт на сервер под каждым ником, откроет меню регистрации и проверит "
            "кнопку «Восстановить пароль». Если кнопка есть — придёт уведомление, "
            "дальше бот идёт по списку.",
            reply_markup=keyboard([[("▶ Запустить", "mode:check")], back]),
        )
    elif section == "secret":
        await show_screen(
            update,
            "🔐 Secret\n\n"
            "Бот заходит на сервер под ником без пароля, видит кнопку «Восстановить пароль», "
            "нажимает её и выбирает нужный способ сброса (ВКонтакте, Телеграм или Почта). Потом вводит заданный "
            "тобой код. Если кикнуло — переподключается и заново делает всё, пока код "
            "не подойдёт. Код отправляется тебе в чат.",
            reply_markup=keyboard([[("▶ Запустить", "mode:secret")], back]),
        )
    else:
        await show_screen(
            update,
            "🧪 Тесты\n\n"
            "Проверочные запуски на 1 новом аккаунте с пошаговым логом и выгрузкой JSON-отчёта:\n\n"
            "👴 Тест Дяди Славы — проверка прохождения начального квеста и диалогов Дяди Славы.\n"
            "💎 Тест автопрокачки CBT2 — проверка пропуска обучения (/stopq), покупки и активации "
            "VIP Silver 365д и прокачки до 3 уровня через «Кейс Бомжа» с подробным логом каждого "
            "шага и точным указанием момента сбоя.\n"
            "🏦 Тест перевода ЗБТ 2 — один аккаунт/один поток: прокачка до 3 уровня, конвертация BC, "
            "маршрут к банкомату вокзала Нижегородск и перевод ровно 888 888 ₽ на счёт №1.",
            reply_markup=keyboard([
                [("👴 Тест Дяди Славы", "test:slava")],
                [("💎 Тест автопрокачки CBT2", "test:cbt2_upgrade")],
                [("🏦 Перевод 888 888 ₽ · ЗБТ 2", "test:cbt2_transfer")],
                back,
            ]),
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or update.effective_chat is None or update.effective_chat.type != "private":
        return
    context.user_data.clear()
    await show_screen(update, "🤖 Bbot\n\nВыберите раздел:\n"
                              "👤 Аккаунты — вход и новые аккаунты\n"
                              "🔍 Чек ник — проверка кнопки восстановления\n"
                              "🔐 Secret — сброс пароля (канал выбирается: ВКонтакте/Телеграм/почта)\n"
                              "🧪 Тесты — проверочные запуски\n"
                              "📊 Статус — управление запущенными ботами", reply_markup=menu())


async def begin_mode(update, context, mode):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    context.user_data.clear()
    if mode in ("existing", "check", "secret"):
        context.user_data.update(step="ip", mode=mode, count=1, accounts=[])
        await show_screen(update, "Введите IP-адрес игрового сервера:", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    context.user_data.update(step="count", mode=mode)
    limit = max_bots()
    await show_screen(update, 
        f"Введите количество аккаунтов числом от 1 до {limit} обычным сообщением:",
        reply_markup=keyboard([[("↩ Назад", "menu")]]),
    )


async def set_count(update, context, value):
    data = context.user_data
    limit = max_bots()
    if data.get("step") != "count" or data.get("mode") != "auto":
        return
    if not value.isascii() or not value.isdecimal() or len(value) > len(str(limit)) or not 1 <= int(value) <= limit:
        await show_screen(update, f"Введите целое число от 1 до {limit}:")
        return
    data.update(count=int(value), accounts=[], step="ip")
    await show_screen(update, "Введите IP-адрес игрового сервера (например, 80.66.82.51):", reply_markup=keyboard([[("↩ Отмена", "menu")]]))


NICK_PATTERN = r"[A-Za-z]+_[A-Za-z]+"
NICK_MAX_LEN = 32  # the game accepts long names (Destructiv_Destructiv = 21)


def parse_nick_lines(value):
    """Unique Name_Surname nicks in order. Returns (nicks, bad_token)."""
    nicks, seen = [], set()
    for line in str(value or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) > NICK_MAX_LEN or not re.fullmatch(NICK_PATTERN, line):
            return [], line
        key = line.casefold()
        if key not in seen:
            seen.add(key)
            nicks.append(line)
    return nicks, None


def nick_tokens(text):
    """Nick candidates from a JSON document or plain text.

    JSON list of strings/objects, JSON object with a nick list under any key,
    or a {nick: anything} mapping — all work; strings are split on whitespace,
    so «Nick_A\\n\\nNick_B» layouts are fine. Non-JSON content is read as
    plain lines.
    """
    tokens = []

    def take(value):
        if isinstance(value, str):
            tokens.extend(value.split())
        elif isinstance(value, list):
            for item in value:
                take(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if re.fullmatch(NICK_PATTERN, str(key)):
                    tokens.append(str(key))
                elif isinstance(item, (list, dict)):
                    take(item)
                elif isinstance(item, str):
                    tokens.extend(item.split())

    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if data is not None:
        take(data)
    else:
        tokens.extend(str(text).split())
    return tokens


async def receive_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Accept a .json/.txt nick list for «Чек ник»."""
    if not allowed(update) or update.effective_chat is None or update.effective_chat.type != "private":
        return
    data = context.user_data
    message = update.effective_message
    document = message.document if message is not None else None
    if document is None:
        return
    if data.get("step") != "nicks":
        await show_screen(update, "Файл с никами принимается в разделе «Чек ник» — открой его "
                                  "и пришли файл на шаге со списком ников.", reply_markup=menu())
        return
    if (document.file_size or 0) > 2 * 1024 * 1024:
        await show_screen(update, "Файл слишком большой (больше 2 МБ). Пришлите список поменьше:",
                          reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    try:
        tg_file = await context.bot.get_file(document.file_id)
        raw = await tg_file.download_as_bytearray()
    except TelegramError:
        await show_screen(update, "Не удалось скачать файл. Попробуйте отправить его ещё раз:",
                          reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    nicks, bad = parse_nick_lines("\n".join(nick_tokens(raw.decode("utf-8-sig", "replace"))))
    if bad:
        await show_screen(update, f"Ник «{bad[:40]}» не подходит под формат Name_Surname. "
                                  "Исправьте файл и пришлите снова:", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    if not nicks:
        await show_screen(update, "В файле не найдено ни одного ника. Пришлите файл заново:",
                          reply_markup=keyboard([[("↩ Отмена", "menu")]]))
        return
    data["nicks"] = nicks
    await launch_nick_check(update, context)


def parse_server_endpoint(value):
    host_part, sep, port_part = str(value or "").strip().partition(":")
    ip = IPv4Address(host_part.strip())
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise AddressValueError()
    if not sep:
        return str(ip), None
    port_text = port_part.strip()
    if not port_text.isascii() or not port_text.isdecimal() or len(port_text) > 5 or not 1 <= int(port_text) <= 65535:
        raise ValueError("Invalid port")
    return str(ip), int(port_text)


async def advance_after_port(update, context):
    data = context.user_data
    if data["mode"] == "auto":
        used = set()
        for _ in range(data["count"]):
            nick = rakbot.random_nick(data["ip"], data["port"], used)
            used.add(nick.casefold())
            data["accounts"].append((nick, None))
        await launch_accounts(update, context)
    elif data["mode"] == "check":
        data["step"] = "nicks"
        await show_screen(update, "Отправьте ники одним сообщением (количество без ограничений) или прикрепите .json файл: один ник — одна строка"
                                  " (Name_Surname). Пароли не нужны.", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
    else:
        data["step"] = "nick"
        await show_screen(update, "Введите ник аккаунта (Name_Surname):")


async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update) or update.effective_chat is None or update.effective_chat.type != "private":
        return
    value = update.message.text.strip()
    data = context.user_data

    if data.get("step") == "proxy_count":
        if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 200:
            await show_screen(update, "Введи целое число от 1 до 200:")
            return
        await start_proxy_refresh(update, context, int(value))
    elif data.get("step") == "version":
        try:
            saved = brversion.set_override(value)
        except (ValueError, OSError):
            await show_screen(update, "Введите целое число от 1000 до 999999 (код версии) или «auto»:",
                              reply_markup=keyboard([[("↩ Назад", "settings")]]))
            return
        data["step"] = None
        await show_settings(update, context)
    elif data.get("step") in ("message_texts", "message_interval"):
        await receive_message_settings(update, context, value)
    elif data.get("step") == "control_input":
        await receive_control(update, context, value)
    elif data.get("step") in ("manage_follow", "manage_repeat", "manage_spawn"):
        await receive_manage(update, context, value)
    elif data.get("step") == "count":
        await set_count(update, context, value)
    elif data.get("step") == "cbt2_test_endpoint":
        try:
            ip, port = parse_server_endpoint(value)
        except AddressValueError:
            await show_screen(
                update,
                "Введите корректный IP:порт тестового сервера (например, 80.66.82.19:7030):",
                reply_markup=keyboard([[("↩ К тестам", "section:tests")]]),
            )
            return
        except ValueError:
            await show_screen(
                update,
                "Укажите порт от 1 до 65535 в формате IP:порт (например, 80.66.82.19:7030):",
                reply_markup=keyboard([[("↩ К тестам", "section:tests")]]),
            )
            return
        if port is None:
            await show_screen(
                update,
                "Укажите сразу IP и порт через двоеточие (например, 80.66.82.19:7030):",
                reply_markup=keyboard([[("↩ К тестам", "section:tests")]]),
            )
            return
        await start_cbt2_upgrade_test(update, context, ip, port)
    elif data.get("step") == "ip":
        try:
            ip, port = parse_server_endpoint(value)
        except AddressValueError:
            await show_screen(update, "Введите корректный публичный IPv4-адрес (или IP:порт, например 80.66.82.19:7030):")
            return
        except ValueError:
            await show_screen(update, "Порт должен быть целым числом от 1 до 65535. Введите IP или IP:порт:")
            return
        data["ip"] = ip
        if port is not None:
            data["port"] = port
            await advance_after_port(update, context)
            return
        data["step"] = "port"
        await show_screen(update, "Введите порт игрового сервера (например, 5125 или 7030):")
    elif data.get("step") == "port":
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
            await show_screen(update, "Порт должен быть целым числом от 1 до 65535. Попробуйте ещё раз:")
            return
        data["port"] = int(value)
        await advance_after_port(update, context)
    elif data.get("step") == "nick":
        if len(value) > NICK_MAX_LEN or not re.fullmatch(NICK_PATTERN, value):
            await show_screen(update, f"Введите ник в формате Name_Surname, до {NICK_MAX_LEN} символов:")
            return
        if value.casefold() in {nick.casefold() for nick, _ in data["accounts"]}:
            await show_screen(update, "Этот ник уже выбран. Введите другой ник:")
            return
        data["pending_nick"] = value
        if data.get("mode") == "secret":
            data["step"] = "method"
            await show_screen(update, "Куда придёт код сброса пароля? Выбери канал:",
                              reply_markup=keyboard([
                                  [("🔵 ВКонтакте", "secret:method:vk")],
                                  [("✈️ Телеграм", "secret:method:tg")],
                                  [("📧 Почта", "secret:method:mail")],
                                  [("↩ Отмена", "menu")],
                              ]))
            return
        data["step"] = "password"
        rows = [[("↩ Отмена", "menu")]]
        if rakbot.profile_path(data["ip"], data["port"], value).is_file():
            rows.insert(0, [("Использовать сохранённый пароль", "saved")])
        await show_screen(update, "Введите пароль аккаунта. Сообщение будет удалено по возможности, но Telegram не является защищённым хранилищем паролей.", reply_markup=keyboard(rows))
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
    elif data.get("step") == "nicks":
        nicks, bad = parse_nick_lines(value)
        if bad:
            await show_screen(update, f"Ник «{bad[:40]}» не подходит под формат Name_Surname. "
                                      "Отправьте список заново:")
            return
        if not nicks:
            await show_screen(update, "Ни одного ника не распознано. Отправьте список заново:")
            return
        data["nicks"] = nicks
        await launch_nick_check(update, context)
    elif data.get("step") == "code":
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,32}", value):
            await show_screen(update, "Код: 1–32 символа, буквы/цифры/дефис/подчёркивание, без пробелов:")
            return
        data["code"] = value
        await launch_secret(update, context)
    else:
        looks_like_nicks = [line.strip() for line in value.splitlines() if line.strip()]
        if looks_like_nicks and all(len(line) <= 20 and re.fullmatch(r"[A-Za-z]+_[A-Za-z]+", line)
                                   for line in looks_like_nicks[:5]):
            await show_screen(update, "Похоже на список ников. Для проверки открой раздел «Чек ник» "
                                      "и нажми «Запустить»: сначала спросят IP и порт, потом примут ники.",
                              reply_markup=menu())
            return
        await show_screen(update, "Выберите действие:", reply_markup=menu())


async def accept_password(update, context, password):
    data = context.user_data
    data["accounts"].append((data.pop("pending_nick"), password))
    await launch_accounts(update, context)


async def launch_accounts(update, context):
    data = context.user_data
    if running(context) or not 1 <= data["count"] <= max_bots():
        data.clear()
        await show_screen(update, "Запуск недоступен. Проверьте лимит и остановите текущие процессы.", reply_markup=menu())
        return
    direct_only = brversion.is_direct_only_endpoint(data["ip"], data["port"])
    use_proxy = proxy_enabled() and not direct_only
    proxy_warn = ""
    if use_proxy and not proxy_pool() and data["count"] > proxy_cap():
        proxy_warn = (f"\n⚠️ Пул прокси пуст: первые {proxy_cap()} аккаунтов пойдут со своего IP, "
                      "остальные не запустятся. Нажми «🆓 Найти прокси» в настройках.")
    entries = bots(context)
    stop_messages(context.bot_data)
    entries.clear()
    context.bot_data["batch"] = secrets.token_hex(4)
    accounts = data.pop("accounts")
    count, ip, port, mode = data["count"], data["ip"], data["port"], data["mode"]
    tutorial = mode == "auto" and load_settings().get("tutorial") is True
    data.clear()
    shared = context.bot_data
    shared.update(
        batch_total=count,
        batch_attempted=0,
        batch_pending_count=len(accounts),
        batch_connecting_count=0,
        batch_queue_settled=(len(accounts) == 0),
        stop_launch=False,
        auto_proxy_refreshes=0,
    )
    await show_screen(update, "🚀 Запуск начат. Следите за отдельным сообщением очереди или откройте статус."
                              + proxy_warn, reply_markup=menu())
    progress = await update.effective_chat.send_message(
        "📡 Статус подключений\n\nПодготовка запуска\n\n" + batch_summary(shared)
    )
    shared["launch_task"] = asyncio.create_task(
        run_batch(shared, accounts, ip, port, mode, progress, tutorial)
    )
    texts, interval = message_options()
    if auto_messages_enabled() and texts:
        shared["message_bot"] = "auto"
        shared["message_task"] = asyncio.create_task(periodic_auto_messages(shared, texts, interval))


async def run_slava_test(shared, chat, ip, port, nick):
    snapshots = []
    result = "timeout"
    entry = None
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def capture():
        if entry is not None:
            current = read_status(entry)
            if current and (not snapshots or snapshots[-1]["status"] != current):
                snapshots.append({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                  "status": current})
                if len(snapshots) > 180:
                    del snapshots[20]
            return current
        return {}

    try:
        snapshot = resource_snapshot(shared)
        if snapshot is not None and snapshot[-1] == 0:
            result = "insufficient_memory"
        elif shared["stop_launch"]:
            result = "cancelled"
        else:
            shared["batch_attempted"] = 1
            process, status = await asyncio.to_thread(rakbot.launch, ip, port, nick, "auto", None, None, True, tutorial_test=True, auto_upgrade=False)
            entry = {"process": process, "status": status, "nick": nick,
                     "endpoint": f"{ip}:{port}", "proxy": False, "proxy_slot": None,
                     "mode": "auto", "tutorial_enabled": True}
            shared["bots"][1] = entry
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 1200
            last_progress_at = loop.time()
            previous_progress = None
            while True:
                details = capture()
                if shared["stop_launch"]:
                    result = "cancelled"
                    break
                if process.poll() is not None:
                    result = "process_exited"
                    break
                stage = details.get("tutorial")
                if stage in ("kiosk_hint_close_failed", "walk_failed", "interaction_failed", "kiosk_pickup_failed"):
                    result = stage
                    break
                character = details.get("character") or {}
                position = character.get("position")
                rounded = tuple(round(v, 1) for v in position) if isinstance(position, (list, tuple)) and len(position) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in position) else None
                progress = (details.get("state"), details.get("tutorial_task"), stage,
                            rounded, character.get("sync"), character.get("interior"))
                now = loop.time()
                if progress != previous_progress:
                    previous_progress = progress
                    last_progress_at = now
                if now >= deadline:
                    break
                idle_limit = 75 if details.get("tutorial_task") else 120
                if now - last_progress_at >= idle_limit:
                    result = (stage or "waiting_quest") + "_timeout"
                    break
                await asyncio.sleep(1)
    except Exception as exc:
        result = "error:" + type(exc).__name__
    finally:
        if entry is not None:
            capture()
            try:
                await stop_process(entry)
            except Exception as exc:
                result += ":stop_error:" + type(exc).__name__
            capture()
        report = {"test": "slava", "endpoint": f"{ip}:{port}", "nick": nick,
                  "started_at": started, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "result": result, "snapshots": snapshots}
        document = BytesIO(json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))
        await chat.send_document(document=document, filename="slava_test.json",
                                 caption="Тест дяди Славы: " + result)


async def begin_slava_test(update, context):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    endpoint = os.environ.get("BOT_TUTORIAL_TEST_ENDPOINT", "").strip()
    try:
        ip, port = parse_server_endpoint(endpoint)
        if port is None or endpoint != f"{ip}:{port}":
            raise ValueError("Invalid endpoint")
    except ValueError:
        await show_screen(update, "Для разрешённого теста задайте BOT_TUTORIAL_TEST_ENDPOINT в формате IP:порт "
                          "в переменных хостинга.", reply_markup=menu())
        return
    context.user_data.clear()
    shared = context.bot_data
    stop_messages(shared)
    bots(context).clear()
    shared.update(batch=secrets.token_hex(4), batch_total=1, batch_attempted=0, stop_launch=False)
    nick = rakbot.random_nick(ip, port, set())
    shared["launch_task"] = asyncio.create_task(run_slava_test(shared, update.effective_chat, ip, port, nick))
    await show_screen(update, f"Тест запущен: {ip}:{port}, один новый аккаунт, без прокси, автопрокачки и автосообщений. "
                      "После остановки или отсутствия прогресса будет отправлен JSON-отчёт.", reply_markup=menu())


def format_cbt2_upgrade_log(cbt2_info: dict | None, *, max_trace: int | None = None) -> str:
    """Render a detailed step-by-step CBT2 auto-upgrade log with exact failure stage."""
    if not isinstance(cbt2_info, dict) or not cbt2_info.get("enabled"):
        return "Лог автопрокачки CBT2 недоступен (автопрокачка выключена или сервер не относится к CBT2)."
    lines = [
        f"Статус: {cbt2_info.get('summary') or cbt2_info.get('state') or 'неизвестно'}",
        f"Этап: {cbt2_info.get('stage_label') or cbt2_info.get('state') or '—'} ({cbt2_info.get('state') or '—'})",
    ]
    failed_stage = cbt2_info.get("failed_stage")
    failed_label = cbt2_info.get("failed_stage_label") or failed_stage
    failed_reason = cbt2_info.get("failed_reason")
    if failed_stage or failed_reason:
        lines.append(f"❌ На каком моменте упал: {failed_label or 'неизвестно'}" + (f" ({failed_stage})" if failed_stage and failed_stage != failed_label else ""))
        if failed_reason:
            lines.append(f"Причина сбоя: {failed_reason}")
        if cbt2_info.get("failed_at_utc"):
            lines.append(f"Время сбоя: {cbt2_info['failed_at_utc']}")
    vip_state = (
        "✅ активирован"
        if cbt2_info.get("vip_claimed")
        else "⏳ куплен, ожидание забора"
        if cbt2_info.get("vip_purchased")
        else f"⚠️ пропущен ({cbt2_info['vip_skipped_reason']})"
        if cbt2_info.get("vip_skipped_reason")
        else "⏳ не активирован"
    )
    lvl = cbt2_info.get("level") if cbt2_info.get("level") is not None else "?"
    target_lvl = cbt2_info.get("target_level") or 3
    lines.append(
        f"VIP Silver 365д: {vip_state}\n"
        f"Уровень: {lvl}/{target_lvl} • Кейсов открыто: {cbt2_info.get('cases_opened', 0)} • "
        f"Забрано EXP: {cbt2_info.get('exp_claimed_count', 0)} (+{cbt2_info.get('exp_claimed_points', 0)} EXP)"
    )
    if cbt2_info.get("last_sent"):
        lines.append(f"Последняя отправка: {cbt2_info['last_sent']}")
    if cbt2_info.get("last_received"):
        lines.append(f"Последний ответ UI: {cbt2_info['last_received']}")
    trace = cbt2_info.get("trace") or []
    if trace:
        shown = trace[-max_trace:] if (max_trace and len(trace) > max_trace) else trace
        header = (
            f"\n— пошаговый лог (последние {len(shown)} из {len(trace)}) —"
            if len(shown) < len(trace)
            else f"\n— пошаговый лог ({len(trace)} шагов) —"
        )
        lines.append(header)
        lines.extend(str(item) for item in shown)
    else:
        lines.append("\nПошаговый лог пока пуст.")
    return "\n".join(lines)


async def begin_cbt2_upgrade_test(update, context):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    context.user_data.clear()
    ip, port = CBT2_PARALLEL_AUTO_ENDPOINT
    await show_screen(
        update,
        "💎 Тест автопрокачки CBT2\n\n"
        "Создаёт 1 новый аккаунт, пропускает обучение Дяди Славы (/stopq), покупает и забирает "
        "VIP Silver 365д, открывает «Кейс Бомжа» и забирает EXP до 3 уровня.\n"
        "В реальном времени показывает каждый шаг и точный этап, если на каком-то моменте произойдёт сбой, "
        "а после завершения присылает полный отчёт cbt2_upgrade_test.json.",
        reply_markup=keyboard([
            [(f"▶ Запустить на ЗБТ2 ({ip}:{port})", "test:cbt2_upgrade:default")],
            [("🌐 Указать другой IP:порт", "test:cbt2_upgrade:custom")],
            [("↩ К тестам", "section:tests")],
        ]),
    )


async def begin_cbt2_transfer_test(update, context):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    context.user_data.clear()
    ip, port = cbt2_transfer.ZBT2_ENDPOINT
    await show_screen(
        update,
        "🏦 Автоперевод CBT2 / ЗБТ 2\n\n"
        "Запускается ровно один новый аккаунт и один поток только на "
        f"{ip}:{port}. Сначала существующая автопрокачка доводит персонажа до 3 уровня; "
        f"затем целевой маршрут — банкомат вокзала Нижегородск, счёт №1, ровно {cbt2_transfer.TRANSFER_AMOUNT:,} ₽.\n\n"
        "Перевод отправляется только после распознавания экранов банкомата и точного ввода суммы. "
        "Если экран обмена BC не подтверждает известный протокол, запуск остановится до списания BC. "
        "Никакой параллельной очереди или другого сервера не будет.",
        reply_markup=keyboard([
            [(f"▶ Запустить · {ip}:{port}", "test:cbt2_transfer:start")],
            [("↩ К тестам", "section:tests")],
        ]),
    )


async def start_cbt2_transfer_test(update, context):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    ip, port = cbt2_transfer.ZBT2_ENDPOINT
    context.user_data.clear()
    shared = context.bot_data
    stop_messages(shared)
    bots(context).clear()
    nick = rakbot.random_nick(ip, port, set())
    password = rakbot.generate_password()
    shared.update(batch=secrets.token_hex(4), batch_total=1, batch_attempted=1, stop_launch=False)
    await show_screen(
        update,
        f"🏦 Автоперевод запущен: {nick} @ {ip}:{port}\n"
        "Один игровой процесс. Статус уровня и банкомата появится в живом логе; в конце будет JSON-отчёт.",
        reply_markup=menu(),
    )
    progress = await update.effective_chat.send_message(
        f"🏦 CBT2 перевод · {nick} @ {ip}:{port}\n\nПодготовка единственного потока…"
    )
    shared["launch_task"] = asyncio.create_task(
        run_cbt2_upgrade_test(shared, update.effective_chat, ip, port, nick, password, progress,
                              money_transfer=True)
    )


async def start_cbt2_upgrade_test(update, context, ip: str, port: int):
    if running(context):
        await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
        return
    context.user_data.clear()
    brversion.VERSION_ENDPOINTS.add((str(ip).strip(), int(port)))
    shared = context.bot_data
    stop_messages(shared)
    bots(context).clear()
    nick = rakbot.random_nick(ip, port, set())
    password = rakbot.generate_password()
    shared.update(batch=secrets.token_hex(4), batch_total=1, batch_attempted=1, stop_launch=False)
    await show_screen(
        update,
        f"💎 Тест автопрокачки CBT2 запущен: {nick} @ {ip}:{port}\n"
        "Живой лог этапов идёт отдельным сообщением, в конце придёт полный JSON-отчёт.",
        reply_markup=menu(),
    )
    progress = await update.effective_chat.send_message(
        f"💎 Тест автопрокачки CBT2 — {nick} @ {ip}:{port}\n\nПодготовка запуска…"
    )
    shared["launch_task"] = asyncio.create_task(
        run_cbt2_upgrade_test(shared, update.effective_chat, ip, port, nick, password, progress)
    )


async def run_cbt2_upgrade_test(shared, chat, ip: str, port: int, nick: str, password: str, progress,
                               *, money_transfer: bool = False):
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    snapshots = []
    entry = None
    result = "timeout"
    fall_stage = None
    fall_reason = None
    prev_live_text = getattr(progress, "text", "")
    last_edit_at = 0.0

    def capture(details: dict):
        if not details:
            return
        cbt2_part = details.get("cbt2_setup") or {}
        transfer_part = details.get("cbt2_money_transfer") or {}
        compact = {
            "state": details.get("state"),
            "transfer_state": transfer_part.get("state"),
            "transfer_summary": transfer_part.get("summary"),
            "transfer_failed_reason": transfer_part.get("failed_reason"),
            "transfer_confirmed": transfer_part.get("transfer_confirmed"),
            "in_world": details.get("in_world"),
            "failure": details.get("failure"),
            "client_version_endpoint": details.get("client_version_endpoint"),
            "client_version": details.get("client_version"),
            "client_join_variant": details.get("client_join_variant"),
            "last_kick_reason": details.get("last_kick_reason"),
            "tutorial": details.get("tutorial"),
            "cbt2_state": cbt2_part.get("state"),
            "cbt2_stage": cbt2_part.get("stage_label"),
            "cbt2_summary": cbt2_part.get("summary"),
            "failed_stage": cbt2_part.get("failed_stage"),
            "failed_reason": cbt2_part.get("failed_reason"),
            "vip_claimed": cbt2_part.get("vip_claimed"),
            "level": cbt2_part.get("level"),
            "cases_opened": cbt2_part.get("cases_opened"),
        }
        if not snapshots or any(snapshots[-1].get(k) != v for k, v in compact.items()):
            snapshots.append({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **compact})

    async def publish_live(header: str, details: dict, *, force: bool = False):
        nonlocal prev_live_text, last_edit_at
        now = time.monotonic()
        if not force and now - last_edit_at < 1.2:
            return
        cbt2_info = details.get("cbt2_setup")
        transfer_info = details.get("cbt2_money_transfer") or {}
        test_title = "🏦 CBT2 перевод" if money_transfer else "💎 Тест автопрокачки CBT2"
        transfer_lines = (
            "\n\nБанкомат: " + str(transfer_info.get("summary") or "ожидание уровня 3")
            + "\nСумма: " + str(transfer_info.get("transfer_amount") or cbt2_transfer.TRANSFER_AMOUNT)
            + " ₽ → счёт №1"
            if money_transfer else ""
        )
        version = details.get("client_version")
        join_variant = details.get("client_join_variant")
        version_line = (
            f"Сборка клиента CBT2: {version if version is not None else 'не применена'}"
            + (f" · профиль {join_variant}" if join_variant else "")
            + "\n"
        )
        body = (
            f"{test_title} — {nick} @ {ip}:{port}\n"
            f"{header}\n"
            f"Соединение: {details.get('state', 'connecting')}\n"
            + version_line + "\n"
            + format_cbt2_upgrade_log(cbt2_info, max_trace=12)
            + transfer_lines
        )[:3950]
        if body != prev_live_text:
            try:
                await progress.edit_text(body)
                prev_live_text = body
                last_edit_at = now
            except TelegramError:
                pass

    try:
        snapshot = resource_snapshot(shared)
        if snapshot is not None and snapshot[-1] == 0:
            result = "insufficient_ram"
            fall_stage = "launch"
            fall_reason = "недостаточно свободной RAM на хостинге"
        else:
            launch_kwargs = {"auto_upgrade": True}
            if money_transfer:
                launch_kwargs["cbt2_goal"] = "money_transfer"
            process, status_path = await asyncio.to_thread(
                rakbot.launch, ip, port, nick, "auto", password, None, False,
                **launch_kwargs,
            )
            entry = {
                "process": process,
                "status": status_path,
                "nick": nick,
                "endpoint": f"{ip}:{port}",
                "proxy": False,
                "proxy_label": "напрямую",
                "mode": "auto",
                "password": password,
                "tutorial_enabled": False,
            }
            shared["bots"][1] = entry
            loop = asyncio.get_running_loop()
            deadline = loop.time() + (900.0 if money_transfer else 300.0)
            while not shared.get("stop_launch"):
                details = read_status(entry)
                capture(details)
                cbt2_info = details.get("cbt2_setup") or {}
                transfer_info = details.get("cbt2_money_transfer") or {}
                cbt_state = cbt2_info.get("state")
                transfer_state = transfer_info.get("state")
                auth_state = details.get("state", "connecting")
                await publish_live("⏳ Выполнение теста…", details, force=False)
                if (money_transfer and transfer_state == "done") or (not money_transfer and cbt_state == "done"):
                    result = "done"
                    break
                if money_transfer and transfer_state == "partial":
                    fall_stage = transfer_state
                    fall_reason = transfer_info.get("failed_reason") or transfer_info.get("summary")
                    result = "partial:money_transfer"
                    break
                if cbt_state == "partial":
                    fall_stage = cbt2_info.get("failed_stage_label") or cbt2_info.get("failed_stage") or "partial"
                    fall_reason = cbt2_info.get("failed_reason") or cbt2_info.get("summary")
                    result = f"partial:{cbt2_info.get('failed_stage') or 'stopped'}"
                    break
                if process.poll() is not None or auth_state in LAUNCH_TERMINAL_STATES:
                    net_fail = details.get("failure") or {}
                    fall_stage = (
                        cbt2_info.get("failed_stage_label")
                        or (cbt2_info.get("stage_label") if cbt_state and cbt_state != "idle" else None)
                        or net_fail.get("stage")
                        or auth_state
                    )
                    fall_reason = (
                        cbt2_info.get("failed_reason")
                        or net_fail.get("reason")
                        or f"процесс завершился в состоянии {auth_state}"
                    )
                    result = f"dropped:{auth_state}"
                    break
                if loop.time() >= deadline:
                    fall_stage = (transfer_info.get("state") if money_transfer else None) or cbt2_info.get("stage_label") or cbt_state or auth_state
                    limit_sec = 900 if money_transfer else 300
                    fall_reason = f"превышен лимит времени теста ({limit_sec} сек.)"
                    result = f"timeout:{transfer_state if money_transfer else cbt_state or auth_state}"
                    break
                await asyncio.sleep(1.0)
            if shared.get("stop_launch") and result == "timeout":
                details_now = read_status(entry)
                cbt_now = details_now.get("cbt2_setup") or {}
                fall_stage = cbt_now.get("stage_label") or details_now.get("state")
                fall_reason = "остановлено пользователем"
                result = "stopped_by_user"
    except Exception as exc:
        result = "error:" + type(exc).__name__
        fall_stage = fall_stage or "exception"
        fall_reason = fall_reason or type(exc).__name__
    finally:
        final_details = read_status(entry) if entry is not None else {}
        if entry is not None:
            capture(final_details)
            try:
                await stop_process(entry)
            except Exception as exc:
                result += ":stop_error:" + type(exc).__name__
            final_details = read_status(entry) or final_details
            capture(final_details)
        cbt2_final = dict(final_details.get("cbt2_setup") or {})
        if not money_transfer and fall_stage and not cbt2_final.get("failed_stage_label"):
            cbt2_final["failed_stage_label"] = fall_stage
        if not money_transfer and fall_reason and not cbt2_final.get("failed_reason"):
            cbt2_final["failed_reason"] = fall_reason
        if cbt2_final:
            final_details = {**final_details, "cbt2_setup": cbt2_final}
        transfer_final = dict(final_details.get("cbt2_money_transfer") or {})
        if money_transfer and fall_reason and not transfer_final.get("failed_reason"):
            transfer_final["failed_reason"] = fall_reason
            transfer_final["summary"] = "⚠️ Перевод не подтверждён: " + fall_reason
        if transfer_final:
            final_details = {**final_details, "cbt2_money_transfer": transfer_final}

        verdict = (
            (f"✅ Перевод {cbt2_transfer.TRANSFER_AMOUNT:,} ₽ на счёт №1 подтверждён!".replace(",", " ")
             if money_transfer else "✅ Автопрокачка пройдена полностью!")
            if result == "done"
            else f"❌ Упал на этапе: {fall_stage or cbt2_final.get('failed_stage_label') or 'неизвестно'}"
                 + (f" — {fall_reason}" if fall_reason else "")
        )
        await publish_live(verdict, final_details, force=True)

        report = {
            "test": "cbt2_money_transfer" if money_transfer else "cbt2_auto_upgrade",
            "endpoint": f"{ip}:{port}",
            "nick": nick,
            "client_version_endpoint": final_details.get("client_version_endpoint"),
            "client_version": final_details.get("client_version"),
            "client_join_variant": final_details.get("client_join_variant"),
            "last_kick_reason": final_details.get("last_kick_reason"),
            "started_at": started,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "result": result,
            "failed_stage": cbt2_final.get("failed_stage") or fall_stage,
            "failed_stage_label": cbt2_final.get("failed_stage_label") or fall_stage,
            "failed_reason": cbt2_final.get("failed_reason") or fall_reason,
            "cbt2_setup": cbt2_final,
            "cbt2_money_transfer": transfer_final if money_transfer else None,
            "events": final_details.get("events", []),
            "engine_log": final_details.get("engine_log", []),
            "interface_events": final_details.get("interface_events", []),
            "snapshots": snapshots,
        }
        document = BytesIO(json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))
        report_filename = "cbt2_money_transfer_test.json" if money_transfer else "cbt2_upgrade_test.json"
        caption_prefix = "Тест перевода ЗБТ 2" if money_transfer else "Тест автопрокачки CBT2"
        caption = f"{caption_prefix} ({nick}): {verdict}"[:1020]
        try:
            await chat.send_document(document=document, filename=report_filename, caption=caption)
        except TelegramError:
            logging.getLogger(__name__).warning("Failed to send %s", report_filename, exc_info=True)


CBT2_PARALLEL_AUTO_ENDPOINT = ("80.66.82.19", 7030)
CBT2_PARALLEL_AUTO_STREAMS = 5
CBT2_WAVE_COOLDOWN_SEC = 2.0
CBT2_WAVE_STAGGER_SEC = 0.025
CBT2_WAVE_MAX_BACKOFF_SEC = 10.0
CBT2_TRANSIENT_RETRY_LIMIT = 3
LAUNCH_TERMINAL_STATES = (
    "timeout", "closed", "error", "registration_required", "nickname_taken",
    "connection_failed", "disconnected", "stopped", "handshake_timeout",
    "connection_rejected", "transport_error", "server_timeout", "auth_password_rejected",
)
TRANSIENT_PRE_ENTRY_STATES = frozenset({
    "handshake_timeout",
    "connection_failed",
    "server_timeout",
    "transport_error",
    "timeout",
    "disconnected",
    "server_loading",
})

NEW_DODGE_ENDPOINT = ("80.66.82.19", 7030)
NEW_DODGE_STREAMS = 5
NEW_DODGE_LAUNCH_STAGGER_SEC = 0.08
NEW_DODGE_NEXT_ACCOUNT_DELAY_SEC = 0.35
NEW_DODGE_TRANSIENT_BACKOFF_SEC = 1.5
_DODGE_FILE_LOCK = threading.Lock()


def dodge_winners_path():
    return rakbot.DATA / "new_dodge_accounts.json"


def dodge_workers_root():
    return rakbot.DATA / "dodge_workers"


def load_dodge_winners() -> list[dict[str, str]]:
    path = dodge_winners_path()
    with _DODGE_FILE_LOCK:
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    winners: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        nick = item.get("nick")
        password = item.get("password")
        if isinstance(nick, str) and nick.strip() and isinstance(password, str) and password:
            key = nick.strip().casefold()
            if key not in seen:
                seen.add(key)
                winners.append({"nick": nick.strip(), "password": password})
    return winners


def append_dodge_winner(nick: str, password: str) -> bool:
    clean_nick = str(nick or "").strip()
    clean_password = str(password or "")
    if not clean_nick or not clean_password:
        return False
    path = dodge_winners_path()
    with _DODGE_FILE_LOCK:
        existing_raw = []
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    existing_raw = loaded
            except (OSError, ValueError):
                existing_raw = []
        cleaned: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in existing_raw:
            if not isinstance(item, dict):
                continue
            n_val = item.get("nick")
            p_val = item.get("password")
            if isinstance(n_val, str) and n_val.strip() and isinstance(p_val, str) and p_val:
                k = n_val.strip().casefold()
                if k not in seen:
                    seen.add(k)
                    cleaned.append({"nick": n_val.strip(), "password": p_val})
        target_key = clean_nick.casefold()
        added = target_key not in seen
        if added:
            cleaned.append({"nick": clean_nick, "password": clean_password})
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False, indent=2)
        tmp.replace(path)
        return added


def is_dodge_running(shared) -> bool:
    runner = shared.get("dodge_runner")
    if not isinstance(runner, dict):
        return False
    task = runner.get("task")
    if task is not None and not task.done():
        return True
    active_entries = runner.get("active_entries") or {}
    return any(
        entry.get("process") is not None and entry["process"].poll() is None
        for entry in active_entries.values()
    )


def dodge_keyboard(shared):
    if is_dodge_running(shared):
        return keyboard([
            [("⏹ Стоп", "dodge:stop"), ("📥 Выслать json", "dodge:json")],
            [("↩ Назад", "section:accounts")],
        ])
    runner = shared.get("dodge_runner")
    has_history = bool(
        (isinstance(runner, dict) and (runner.get("registered_count", 0) > 0 or runner.get("cars_won", 0) > 0))
        or load_dodge_winners()
    )
    rows = [[("▶ Старт", "dodge:start")]]
    if has_history:
        rows.append([("📥 Выслать json", "dodge:json")])
    rows.append([("↩ Назад", "section:accounts")])
    return keyboard(rows)


def format_dodge_screen(shared) -> str:
    ip, port = NEW_DODGE_ENDPOINT
    running_now = is_dodge_running(shared)
    runner = shared.get("dodge_runner")
    winners = load_dodge_winners()
    if not running_now and not isinstance(runner, dict) and not winners:
        return (
            "🏎 New Dodge\n\n"
            f"🌐 Сервер: {ip}:{port} (CBT2, напрямую)\n"
            f"⚡ Потоков: {NEW_DODGE_STREAMS}\n"
            "🎁 Кейс: «КЕЙС: СЕРДЦЕ ПРАЗДНИКА» (на все BC: 1-е x10 = 8550 BC, 2-е x10 = 9000 BC + остаток по 900 BC)\n"
            "⚙️ Автопрокачка из настроек игнорируется, машина с /reward не забирается."
        )
    reg_count = int(runner.get("registered_count", 0)) if isinstance(runner, dict) else 0
    cars_won = max(
        int(runner.get("cars_won", 0)) if isinstance(runner, dict) else 0,
        len(winners),
    )
    state_title = "🟢 В работе" if running_now else "⏹ Остановлено"
    lines = [
        f"🏎 New Dodge — {state_title}",
        "",
        f"🌐 Сервер: {ip}:{port} ({NEW_DODGE_STREAMS} потоков)",
        "🎁 Кейс: «КЕЙС: СЕРДЦЕ ПРАЗДНИКА»",
        f"🏎 Выбито машин (Dodge SRT Tomahawk): {cars_won}",
        f"👤 Зарегистрировано аккаунтов: {reg_count}",
        f"✅ Завершено аккаунтов: {int(runner.get('completed_accounts', 0)) if isinstance(runner, dict) else 0}"
        f" • ⚠️ Ошибок: {int(runner.get('failed_accounts', 0)) if isinstance(runner, dict) else 0}",
        f"🎲 Прокручено призов: {int(runner.get('finished_prizes_rolled', 0)) if isinstance(runner, dict) else 0}",
    ]
    if isinstance(runner, dict) and runner.get("last_reward_samples"):
        samples = ", ".join(str(name) for name in runner["last_reward_samples"][:6])
        lines.append(f"🎁 Последние награды /reward: {samples}")
    if isinstance(runner, dict) and runner.get("last_fail_reason") and not running_now:
        lines.append(f"⚠️ Последняя ошибка: {runner['last_fail_reason']}")
    if running_now and isinstance(runner, dict):
        active_map = runner.get("active_entries") or {}
        alive_slots = [
            (slot, item)
            for slot, item in sorted(active_map.items())
            if item.get("process") is not None and item["process"].poll() is None
        ]
        lines.append(f"⚡ Активных потоков: {len(alive_slots)}/{NEW_DODGE_STREAMS}")
        for slot, item in alive_slots:
            st_info = read_state_info(item)
            cbt_st = st_info.get("cbt2_state") or st_info.get("state") or "connecting"
            opened = int(st_info.get("cbt2_cases_opened") or 0)
            rolled = int(st_info.get("cbt2_prizes_rolled") or 0)
            opened_part = f" (кейсов: {opened}, призов: {rolled})" if opened or rolled else ""
            lines.append(f"  • #{slot} {item['nick']} — {cbt_st}{opened_part}")
    elif isinstance(runner, dict) and runner.get("stop_reason"):
        lines.append(f"\n⚠️ {runner['stop_reason']}")
    return "\n".join(lines)


async def show_dodge_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    shared = context.bot_data
    text = format_dodge_screen(shared)
    markup = dodge_keyboard(shared)
    msg = await show_screen(update, text, reply_markup=markup)
    if msg is None and update.callback_query is not None:
        msg = update.callback_query.message
    runner = shared.get("dodge_runner")
    if isinstance(runner, dict) and is_dodge_running(shared) and msg is not None:
        runner["status_message"] = msg
        runner["last_published_text"] = text


async def send_dodge_winners_json(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat is None:
        return
    winners = [
        {"nick": item["nick"], "password": item["password"]}
        for item in load_dodge_winners()
    ]
    payload = json.dumps(winners, ensure_ascii=False, indent=2).encode("utf-8")
    doc = BytesIO(payload)
    caption = f"🏎 Dodge SRT Tomahawk — аккаунтов: {len(winners)}"
    try:
        await chat.send_document(
            document=doc,
            filename="new_dodge_accounts.json",
            caption=caption,
        )
    except TelegramError:
        logging.getLogger(__name__).warning("Failed to send new_dodge_accounts.json", exc_info=True)


async def stop_dodge_runner(shared) -> None:
    runner = shared.get("dodge_runner")
    if not isinstance(runner, dict):
        return
    runner["stop"] = True
    task = runner.get("task")
    if task is not None and not task.done():
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=8.0)
        except asyncio.TimeoutError:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        except (asyncio.CancelledError, Exception):
            pass
    active_entries = list((runner.get("active_entries") or {}).values())
    runner["active_entries"] = {}
    if active_entries:
        await stop_all_processes(active_entries)
    shutil.rmtree(dodge_workers_root(), ignore_errors=True)
    runner["running"] = False


async def run_dodge_farmer(shared, runner: dict) -> None:
    ip, port = NEW_DODGE_ENDPOINT
    worker_root = dodge_workers_root()
    worker_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    nick_lock = asyncio.Lock()
    launch_lock = asyncio.Lock()
    publish_lock = asyncio.Lock()
    last_publish_at = 0.0
    backoff_until = 0.0
    last_launch_mono = 0.0

    async def publish_status(*, force: bool = False) -> None:
        nonlocal last_publish_at, backoff_until
        msg = runner.get("status_message")
        if msg is None:
            return
        now = time.monotonic()
        if now < backoff_until:
            return
        if not force and (publish_lock.locked() or now - last_publish_at < 2.0):
            return
        async with publish_lock:
            msg = runner.get("status_message")
            if msg is None:
                return
            now = time.monotonic()
            if now < backoff_until or (not force and now - last_publish_at < 2.0):
                return
            text = format_dodge_screen(shared)
            if text == runner.get("last_published_text") and not force:
                return
            last_publish_at = now
            try:
                await msg.edit_text(text, reply_markup=dodge_keyboard(shared))
                runner["last_published_text"] = text
            except RetryAfter as exc:
                retry_sec = float(getattr(exc, "retry_after", 3.0) or 3.0)
                backoff_until = time.monotonic() + min(30.0, max(1.0, retry_sec))
            except BadRequest as exc:
                if "message is not modified" in str(exc).casefold():
                    runner["last_published_text"] = text
                else:
                    runner["status_message"] = None
            except TelegramError:
                pass

    async def _stream_loop(slot_no: int) -> None:
        nonlocal last_launch_mono
        if slot_no > 1 and NEW_DODGE_LAUNCH_STAGGER_SEC > 0:
            await asyncio.sleep((slot_no - 1) * NEW_DODGE_LAUNCH_STAGGER_SEC)
        while not runner["stop"]:
            snap = resource_snapshot(shared)
            if snap is not None and snap[-1] == 0 and not runner["active_entries"]:
                runner["stop_reason"] = "Остановлено: недостаточно свободной RAM с учётом резерва."
                runner["stop"] = True
                break
            async with nick_lock:
                nick = rakbot.random_nick(ip, port, runner["used_nicks"])
                runner["used_nicks"].add(nick.casefold())
            password = rakbot.generate_password()
            entry = None
            status_path = None
            transient_drop = False
            recorded_dodge_for_bot = 0
            account_registered = False

            def _sync_dodge_hits(curr_entry) -> bool:
                nonlocal recorded_dodge_for_bot
                st_snap = read_state_info(curr_entry)
                hits = int(st_snap.get("cbt2_dodge_count") or 0)
                if not st_snap.get("cbt2_reward_verified"):
                    return False
                cbt2_full = read_status(curr_entry).get("cbt2_setup") or {}
                if not cbt2_full.get("reward_verified"):
                    return False
                hits = max(hits, int(cbt2_full.get("dodge_count") or 0))
                if hits > recorded_dodge_for_bot:
                    runner["cars_won"] += (hits - recorded_dodge_for_bot)
                    recorded_dodge_for_bot = hits
                    append_dodge_winner(nick, password)
                    return True
                return False

            try:
                async with launch_lock:
                    if runner["stop"]:
                        break
                    now_m = time.monotonic()
                    due_at = max(now_m, last_launch_mono + NEW_DODGE_LAUNCH_STAGGER_SEC)
                    last_launch_mono = due_at
                wait_gap = due_at - time.monotonic()
                if wait_gap > 0:
                    await asyncio.sleep(wait_gap)
                if runner["stop"]:
                    break
                try:
                    process, status_path = await asyncio.to_thread(
                        rakbot.launch,
                        ip,
                        port,
                        nick,
                        "auto",
                        password,
                        None,
                        False,
                        auto_upgrade=False,
                        cbt2_goal="holiday_dodge",
                        profile_root=worker_root,
                    )
                except Exception as exc:
                    logging.getLogger(__name__).error("New Dodge launch failed: %s", type(exc).__name__)
                    transient_drop = True
                    process = None

                if process is None:
                    await asyncio.sleep(NEW_DODGE_TRANSIENT_BACKOFF_SEC)
                    continue

                entry = {
                    "process": process,
                    "status": status_path,
                    "nick": nick,
                    "endpoint": f"{ip}:{port}",
                    "proxy": False,
                    "proxy_slot": None,
                    "proxy_label": "напрямую",
                    "mode": "auto",
                    "password": password,
                    "tutorial_enabled": False,
                }
                runner["active_entries"][slot_no] = entry
                await publish_status(force=False)

                loop = asyncio.get_running_loop()
                started_mono = loop.time()
                auth_deadline = started_mono + 45.0
                full_deadline = started_mono + 150.0

                while not runner["stop"] and process.poll() is None:
                    st_info = read_state_info(entry)
                    state = st_info.get("state", "connecting")
                    if not account_registered and (
                        state in ("authenticated", "submitted") or world_evidence(st_info)
                    ):
                        account_registered = True
                        runner["registered_count"] += 1
                        await publish_status(force=True)

                    if _sync_dodge_hits(entry):
                        await publish_status(force=True)

                    cbt2_state = st_info.get("cbt2_state")
                    if cbt2_state in ("done", "partial"):
                        break
                    if state in LAUNCH_TERMINAL_STATES:
                        if not account_registered and state in TRANSIENT_PRE_ENTRY_STATES:
                            transient_drop = True
                        break
                    now_loop = loop.time()
                    if not account_registered and now_loop >= auth_deadline:
                        transient_drop = True
                        break
                    if now_loop >= full_deadline:
                        break
                    await publish_status(force=False)
                    await asyncio.sleep(0.2)
            finally:
                final_state = {}
                final_cbt2 = {}
                if entry is not None:
                    final_state = read_state_info(entry)
                    final_cbt2 = read_status(entry).get("cbt2_setup") or {}
                    if not account_registered:
                        if final_state.get("state") in ("authenticated", "submitted") or world_evidence(final_state):
                            account_registered = True
                            runner["registered_count"] += 1
                    _sync_dodge_hits(entry)
                    rolled = int(final_state.get("cbt2_prizes_rolled") or final_cbt2.get("total_prizes_rolled") or 0)
                    if final_state.get("cbt2_state") == "done" or final_cbt2.get("state") == "done":
                        runner["completed_accounts"] += 1
                        runner["finished_prizes_rolled"] += rolled
                        runner["last_reward_samples"] = list(
                            final_state.get("cbt2_reward_sample_names") or final_cbt2.get("reward_sample_names") or []
                        )
                    elif not runner.get("stop"):
                        runner["failed_accounts"] += 1
                        terminal_state = final_state.get("state")
                        cbt2_summary = str(final_cbt2.get("summary") or "").strip()
                        runner["last_fail_reason"] = (
                            final_cbt2.get("failed_reason")
                            or (terminal_state if terminal_state in LAUNCH_TERMINAL_STATES else None)
                            or cbt2_summary
                            or final_state.get("cbt2_state")
                            or terminal_state
                            or "worker завершился без подтверждения результата"
                        )
                    runner["active_entries"].pop(slot_no, None)
                    try:
                        await stop_process(entry)
                    except Exception:
                        pass
                elif not runner.get("stop"):
                    runner["failed_accounts"] += 1
                    runner["last_fail_reason"] = "не удалось запустить CBT2 worker"
                if status_path is not None:
                    shutil.rmtree(status_path.parent, ignore_errors=True)

            if runner["stop"]:
                break
            delay_sec = NEW_DODGE_TRANSIENT_BACKOFF_SEC if transient_drop else NEW_DODGE_NEXT_ACCOUNT_DELAY_SEC
            if delay_sec > 0:
                await asyncio.sleep(delay_sec)

    try:
        await asyncio.gather(*(_stream_loop(slot) for slot in range(1, NEW_DODGE_STREAMS + 1)))
    finally:
        active_left = list((runner.get("active_entries") or {}).values())
        runner["active_entries"] = {}
        if active_left:
            await stop_all_processes(active_left)
        shutil.rmtree(worker_root, ignore_errors=True)
        runner["running"] = False
        await publish_status(force=True)


async def start_dodge_runner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    shared = context.bot_data
    if is_dodge_running(shared):
        await show_dodge_menu(update, context)
        return
    snapshot = resource_snapshot(shared)
    if snapshot is not None and snapshot[-1] == 0:
        await show_screen(
            update,
            "Недостаточно свободной RAM для запуска New Dodge.\n\n" + resource_summary(shared),
            reply_markup=dodge_keyboard(shared),
        )
        return
    winners = load_dodge_winners()
    used_nicks = {item["nick"].casefold() for item in winners}
    runner = {
        "running": True,
        "stop": False,
        "stop_reason": None,
        "task": None,
        "active_entries": {},
        "used_nicks": used_nicks,
        "registered_count": 0,
        "completed_accounts": 0,
        "failed_accounts": 0,
        "last_fail_reason": None,
        "finished_prizes_rolled": 0,
        "last_reward_samples": [],
        "cars_won": len(winners),
        "status_message": None,
        "last_published_text": None,
    }
    shared["dodge_runner"] = runner
    runner["task"] = asyncio.create_task(run_dodge_farmer(shared, runner))
    await show_dodge_menu(update, context)


def batch_launch_concurrency(ip, port, mode):
    """Return 5 simultaneous connection streams strictly for CBT2 80.66.82.19:7030 in 'auto' mode; 1 otherwise."""
    try:
        endpoint = (str(ip).strip(), int(port))
    except (TypeError, ValueError):
        return 1
    if mode == "auto" and endpoint == CBT2_PARALLEL_AUTO_ENDPOINT:
        return CBT2_PARALLEL_AUTO_STREAMS
    return 1


async def run_batch(shared, accounts, ip, port, mode, progress, tutorial=False):
    entries = shared["bots"]
    previous = progress.text
    concurrency = batch_launch_concurrency(ip, port, mode)
    last_publish_at = 0.0
    publish_backoff_until = 0.0
    publish_busy = False

    async def publish(header="Поочерёдный запуск", *, force=True):
        nonlocal previous, last_publish_at, publish_backoff_until, publish_busy
        now = time.monotonic()
        if now < publish_backoff_until:
            return
        if not force and (publish_busy or now - last_publish_at < 2.2):
            return
        text = "📡 Статус подключений\n\n" + header + "\n\n" + batch_summary(shared)
        if text != previous:
            publish_busy = True
            last_publish_at = now
            try:
                await progress.edit_text(text)
                previous = text
            except RetryAfter as exc:
                retry_sec = float(getattr(exc, "retry_after", 3.0) or 3.0)
                publish_backoff_until = time.monotonic() + min(30.0, max(1.0, retry_sec))
            except TelegramError:
                pass
            finally:
                publish_busy = False

    try:
        pending = list(accounts)
        number = 0
        shared["batch_pending_count"] = len(pending)
        shared["batch_connecting_count"] = 0
        shared["batch_queue_settled"] = (len(pending) == 0)

        if concurrency > 1:
            active_connects = {}
            fatal_stop_header = None
            queue_done_published = False
            wave_index = 0

            def _scan_dropped_entered_bots() -> int:
                nonlocal queue_done_published
                requeued_now = 0
                for slot_id, item in list(entries.items()):
                    target = shared.get("spawn_target")
                    if (
                        item.get("stop_requested")
                        or item.get("spawn_relogging")
                        or item.get("launch_pending")
                        or item.get("queued_retry")
                        or item.get("requeued")
                        or (target and item.get("spawn_ok_target") != target)
                    ):
                        continue
                    dead = item["process"].poll() is not None
                    if not dead:
                        continue
                    cur_state = read_state(item)
                    if cur_state in (
                        "authenticated",
                        "submitted",
                        "stopped",
                        "connection_rejected",
                        "nickname_taken",
                        "registration_required",
                        "auth_password_rejected",
                    ):
                        continue
                    retryable = item.get("entered") or cur_state == "server_loading"
                    if retryable:
                        item["requeued"] = True
                        item["queued_retry"] = True
                        pending.append((item["nick"], item.get("password"), True, slot_id, 0))
                        requeued_now += 1
                        queue_done_published = False
                        shared["batch_pending_count"] = len(pending)
                        shared["batch_queue_settled"] = False
                return requeued_now

            async def _connect_wave_item(head, stagger_idx: int, wave_no: int, wave_total: int, wave_stats: dict):
                nonlocal number, fatal_stop_header
                nick, password = head[0], head[1]
                use_existing = bool(len(head) > 2 and head[2])
                reuse_slot = head[3] if len(head) > 3 else None
                transient_retries = int(head[4]) if len(head) > 4 else 0
                launch_mode = "existing" if use_existing else mode
                if stagger_idx > 0 and CBT2_WAVE_STAGGER_SEC > 0:
                    await asyncio.sleep(stagger_idx * CBT2_WAVE_STAGGER_SEC)
                if shared["stop_launch"] or fatal_stop_header is not None:
                    return
                snapshot = resource_snapshot(shared)
                if snapshot is not None and snapshot[-1] == 0:
                    fatal_stop_header = "Очередь остановлена: недостаточно свободной RAM с учётом резерва"
                    return
                if reuse_slot is not None:
                    my_num = int(reuse_slot)
                    prev_requeued = bool((entries.get(my_num) or {}).get("requeued"))
                else:
                    number += 1
                    my_num = number
                    shared["batch_attempted"] = number
                    prev_requeued = False
                active_connects[my_num] = nick
                shared["batch_connecting_count"] = len(active_connects)
                shared["batch_pending_count"] = len(pending)
                shared["batch_queue_settled"] = False
                entry = None
                try:
                    await publish(
                        f"🚀 Партия #{wave_no} ({wave_stats['entered']}/{wave_total} зашли, в процессе {len(active_connects)}): "
                        + ", ".join(f"#{n} {nk}" for n, nk in sorted(active_connects.items())),
                        force=False,
                    )
                    if shared["stop_launch"]:
                        return
                    try:
                        process, status = await asyncio.to_thread(
                            rakbot.launch, ip, port, nick, launch_mode, password, None, tutorial
                        )
                    except Exception as exc:
                        logging.getLogger(__name__).error("RakBot launch failed: %s", type(exc).__name__)
                        wave_stats["transient_drops"] += 1
                        if transient_retries < CBT2_TRANSIENT_RETRY_LIMIT:
                            pending.append((nick, password, use_existing, my_num, transient_retries + 1))
                            shared["batch_pending_count"] = len(pending)
                        return
                    entry = {
                        "process": process, "status": status, "nick": nick,
                        "endpoint": f"{ip}:{port}", "proxy": False,
                        "proxy_slot": None, "proxy_label": "напрямую",
                        "mode": launch_mode, "password": password, "tutorial_enabled": tutorial,
                        "launch_pending": True, "queued_retry": False,
                        "requeued": prev_requeued,
                        "transient_retries": transient_retries,
                    }
                    entries[my_num] = entry
                    loop = asyncio.get_running_loop()
                    deadline = loop.time() + 65.0
                    auth_since = None
                    while not shared["stop_launch"] and process.poll() is None:
                        await publish(
                            f"🚀 Партия #{wave_no} ({wave_stats['entered']}/{wave_total} зашли 100%, ждём {len(active_connects)}): "
                            + ", ".join(f"#{n} {nk}" for n, nk in sorted(active_connects.items())),
                            force=False,
                        )
                        st_info = read_state_info(entry)
                        state = st_info.get("state", "connecting")
                        if world_evidence(st_info):
                            entry["entered"] = True
                            entry["account_ready"] = True
                            wave_stats["entered"] += 1
                            if shared.get("follow_target") or shared.get("repeat_target"):
                                broadcast_manage(shared)
                            break
                        if state in ("authenticated", "submitted"):
                            entry["entered"] = True
                            entry["account_ready"] = True
                            if auth_since is None:
                                auth_since = loop.time()
                            # Wait for full 100% world entry (`in_world=True`) before releasing the wave
                            # (shorter settle cap when no further waves are queued behind this one).
                            world_wait_cap = 8.0 if pending else 0.35
                            if loop.time() - auth_since >= world_wait_cap:
                                wave_stats["entered"] += 1
                                if shared.get("follow_target") or shared.get("repeat_target"):
                                    broadcast_manage(shared)
                                break
                        elif state in LAUNCH_TERMINAL_STATES:
                            await stop_process(entry)
                            break
                        if loop.time() >= deadline:
                            entry["launch_timeout"] = True
                            await stop_process(entry)
                            break
                        await asyncio.sleep(0.25)

                    if not shared["stop_launch"] and not entry.get("entered"):
                        end_state = read_state(entry)
                        is_transient = (
                            entry.get("launch_timeout")
                            or end_state in TRANSIENT_PRE_ENTRY_STATES
                        ) and end_state not in (
                            "connection_rejected",
                            "nickname_taken",
                            "registration_required",
                            "auth_password_rejected",
                        )
                        if is_transient:
                            wave_stats["transient_drops"] += 1
                            if transient_retries < CBT2_TRANSIENT_RETRY_LIMIT:
                                entry["queued_retry"] = True
                                pending.append((
                                    nick,
                                    password,
                                    bool(entry.get("account_ready") or use_existing),
                                    my_num,
                                    transient_retries + 1,
                                ))
                                shared["batch_pending_count"] = len(pending)
                finally:
                    if entry is not None:
                        entry.pop("launch_pending", None)
                    active_connects.pop(my_num, None)
                    shared["batch_connecting_count"] = len(active_connects)
                    shared["batch_pending_count"] = len(pending)
                    if not pending and not active_connects:
                        shared["batch_queue_settled"] = True

            while True:
                requeued_cnt = _scan_dropped_entered_bots()
                if requeued_cnt > 0:
                    await publish(
                        f"🔁 Возвращено в очередь вылетевших аккаунтов: {requeued_cnt} (зайдут повторно тем же ником)",
                        force=True,
                    )

                if shared["stop_launch"] or fatal_stop_header is not None:
                    if fatal_stop_header is not None and not shared["stop_launch"]:
                        await publish(fatal_stop_header, force=True)
                        return
                    break

                if pending:
                    wave_batch = []
                    while pending and len(wave_batch) < concurrency:
                        wave_batch.append(pending.pop(0))
                    wave_index += 1
                    shared["batch_pending_count"] = len(pending)
                    shared["batch_queue_settled"] = False
                    wave_stats = {"entered": 0, "transient_drops": 0}
                    wave_tasks = [
                        asyncio.create_task(
                            _connect_wave_item(item_head, idx, wave_index, len(wave_batch), wave_stats)
                        )
                        for idx, item_head in enumerate(wave_batch)
                    ]
                    # Strictly wait until ALL bots in this wave of 5 enter 100% (or finish) before launching next wave!
                    await asyncio.gather(*wave_tasks, return_exceptions=True)

                    if shared["stop_launch"] or fatal_stop_header is not None:
                        if fatal_stop_header is not None and not shared["stop_launch"]:
                            await publish(fatal_stop_header, force=True)
                            return
                        break

                    _scan_dropped_entered_bots()
                    if pending and CBT2_WAVE_COOLDOWN_SEC > 0:
                        drops = wave_stats["transient_drops"]
                        cooldown = min(
                            CBT2_WAVE_MAX_BACKOFF_SEC,
                            CBT2_WAVE_COOLDOWN_SEC + (drops * 1.5 if drops > 0 else 0.0),
                        )
                        cd_deadline = asyncio.get_running_loop().time() + cooldown
                        cd_reason = (
                            f"⏳ Анти-флуд пауза {cooldown:.1f} сек. после партии #{wave_index} (переподключений: {drops})…"
                            if drops > 0
                            else f"⏳ Пауза {cooldown:.1f} сек. после партии #{wave_index} ({wave_stats['entered']}/{len(wave_batch)} зашли 100%)…"
                        )
                        await publish(cd_reason, force=False)
                        while not shared["stop_launch"]:
                            rem = cd_deadline - asyncio.get_running_loop().time()
                            if rem <= 0:
                                break
                            await asyncio.sleep(min(0.25, rem))
                    continue

                shared["batch_pending_count"] = 0
                shared["batch_connecting_count"] = 0
                shared["batch_queue_settled"] = True
                if not any(item["process"].poll() is None for item in entries.values()):
                    break
                if not queue_done_published:
                    queue_done_published = True
                    await publish(f"Очередь запуска завершена (партиями по {concurrency})", force=True)
                await asyncio.sleep(1.0)

            await publish("Запуск остановлен" if shared["stop_launch"] else "Очередь запуска завершена", force=True)
            return

        while True:
            if mode in ("existing", "auto"):
                for item in list(entries.values()):
                    target = shared.get("spawn_target")
                    if (item.get("stop_requested") or item.get("spawn_relogging")
                            or (target and item.get("spawn_ok_target") != target)):
                        continue
                    dead = item["process"].poll() is not None
                    retryable = item.get("entered") or read_state(item) == "server_loading"
                    if retryable and dead and not item.get("requeued"):
                        item["requeued"] = True
                        pending.append((item["nick"], item.get("password"), True))
                        shared["batch_pending_count"] = len(pending)
                        shared["batch_queue_settled"] = False
                        await publish(f"🔁 Аккаунт {item['nick']} вылетел — тот же аккаунт идёт в конец очереди, "
                                      "новый создавать не нужно")
            if shared["stop_launch"]:
                break
            if not pending:
                shared["batch_pending_count"] = 0
                shared["batch_connecting_count"] = 0
                shared["batch_queue_settled"] = True
                if mode not in ("existing", "auto") or not any(
                        item["process"].poll() is None for item in entries.values()):
                    break
                await asyncio.sleep(2)
                continue
            head = pending.pop(0)
            shared["batch_pending_count"] = len(pending)
            shared["batch_connecting_count"] = 1
            shared["batch_queue_settled"] = False
            nick, password = head[0], head[1]
            # Возврат в очередь — тот же аккаунт: логин, а не новая регистрация.
            launch_mode = "existing" if (len(head) > 2 and head[2]) else mode
            number += 1
            if number > 1 and not shared["stop_launch"]:
                deadline = asyncio.get_running_loop().time() + 3
                while not shared["stop_launch"]:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    await publish(f"Следующий бот #{number} через {math.ceil(remaining)} сек.")
                    await asyncio.sleep(min(1, max(0, deadline - asyncio.get_running_loop().time())))
            snapshot = resource_snapshot(shared)
            if snapshot is not None and snapshot[-1] == 0:
                await publish("Очередь остановлена: недостаточно свободной RAM с учётом резерва")
                return
            direct_only = brversion.is_direct_only_endpoint(ip, port)
            tried = set()
            slot = {"index": 0, "address": None, "used": 0, "label": "напрямую"} if direct_only else None
            while not direct_only and not shared["stop_launch"]:
                slot = pick_proxy(shared, exclude=tried)
                if slot is None or slot["address"] is None:
                    break
                results = None
                for attempt in (1, 2):
                    await publish(f"Проверка SOCKS5 перед ботом #{number} — {slot['label']}"
                                  + (" (повтор — не спешу списывать)" if attempt == 2 else ""))
                    results = await asyncio.to_thread(configured_test, slot["address"])
                    if len(results) == 4 and all(line.startswith("✅") for line in results):
                        break
                if len(results) == 4 and all(line.startswith("✅") for line in results):
                    break
                tried.add(slot["address"])
                await publish(f"Прокси {slot['label']} не прошёл UDP-проверку и после повтора — пробую следующий")
            if shared["stop_launch"]:
                break
            if slot is None:
                if proxy_enabled() and shared.get("auto_proxy_refreshes", 0) < 2:
                    shared["auto_proxy_refreshes"] = shared.get("auto_proxy_refreshes", 0) + 1
                    await publish("🔄 Пул прокси исчерпался в середине очереди — автоматически ищу "
                                  "бесплатные прокси и продолжу запуск…")
                    source_state = {}
                    candidates = await asyncio.to_thread(free_proxies.gather, source_state)
                    state = {"done": 0, "total": 0, "passed": []}
                    passed = await asyncio.to_thread(
                        free_proxies.verify, candidates,
                        free_proxies.udp_check_factory(configured_test), state,
                        time.monotonic() + 120, None, 25)
                    existing = proxy_pool()
                    pings = proxy_pings()
                    added = []
                    for address, ping_ms in sorted(passed, key=lambda item: item[1]):
                        normalized = normalize_proxy(address)
                        pings[normalized] = ping_ms
                        if normalized not in existing and normalized not in added:
                            added.append(normalized)
                    if added:
                        save_settings(proxy_pool=existing + added, proxy_pings=pings)
                        await publish(f"🔄 Автопоиск: добавлено {len(added)} прокси с рабочим UDP "
                                      f"(пинг каждого учтён, но на выбор не влияет) — "
                                      f"продолжаю очередь с тем же аккаунтом")
                        pending.insert(0, (nick, password))
                        shared["batch_pending_count"] = len(pending)
                        shared["batch_connecting_count"] = 0
                        continue
                    await publish("🔄 Автопоиск не нашёл ни одного прокси с рабочим UDP")
                if proxy_enabled() and not proxy_pool():
                    await publish(f"Очередь остановлена: своё IP занято ({proxy_cap()}), "
                                  "прокси не найдены. Нажми «🆓 Найти прокси» в настройках "
                                  "или останови работающих ботов")
                elif tried:
                    await publish(f"Очередь остановлена: ни один из {len(proxy_slots())} адресов "
                                  "не прошёл UDP-проверку")
                else:
                    await publish(f"Очередь остановлена: все IP заняты (своё + прокси, "
                                  f"лимит {proxy_cap()} на IP). "
                                  "Останови работающих ботов или добавь прокси через «🆓 Найти прокси»")
                return
            proxy = slot["address"]
            await publish(f"Подключение бота #{number} — {nick} ({slot['label']}), в пакете {len(accounts)} акк.")
            if shared["stop_launch"]:
                break
            shared["batch_attempted"] = number
            try:
                process, status = await asyncio.to_thread(rakbot.launch, ip, port, nick, launch_mode, password, proxy, tutorial)
            except Exception as exc:
                logging.getLogger(__name__).error("RakBot launch failed: %s", type(exc).__name__)
            else:
                entry = {"process": process, "status": status, "nick": nick,
                         "endpoint": f"{ip}:{port}", "proxy": bool(proxy),
                         "proxy_slot": slot["address"], "proxy_label": slot["label"],
                         "mode": launch_mode, "password": password, "tutorial_enabled": tutorial,
                         "launch_pending": True}
                entries[number] = entry
                deadline = asyncio.get_running_loop().time() + 60
                while not shared["stop_launch"] and process.poll() is None:
                    await publish(f"Подключение бота #{number} — {nick}")
                    state = read_state(entry)
                    if state in ("authenticated", "submitted"):
                        entry["entered"] = True
                        entry["account_ready"] = True
                        break
                    if state in LAUNCH_TERMINAL_STATES:
                        await stop_process(entry)
                        break
                    if asyncio.get_running_loop().time() >= deadline:
                        entry["launch_timeout"] = True
                        await stop_process(entry)
                        break
                    await asyncio.sleep(1)
                entry.pop("launch_pending", None)
            shared["batch_connecting_count"] = 0
            shared["batch_pending_count"] = len(pending)
            if not pending:
                shared["batch_queue_settled"] = True
        await publish("Запуск остановлен" if shared["stop_launch"] else "Очередь запуска завершена")
    except Exception as exc:
        logging.getLogger(__name__).error("Batch launch failed: %s", type(exc).__name__)
        await publish("Ошибка очереди запуска")
    finally:
        shared["batch_pending_count"] = 0
        shared["batch_connecting_count"] = 0
        shared["batch_queue_settled"] = True
        accounts.clear()


async def cancel_launch(shared):
    shared["stop_launch"] = True
    shared["spawn_target"] = None
    spawn_task = shared.get("spawn_task")
    if spawn_task is not None and not spawn_task.done():
        await spawn_task
    task = shared.get("launch_task")
    if task is not None and not task.done():
        await task


def scan_guard(update, context, ip=None, port=None):
    """Common launch checks for scan modes; returns (proxy, ok)."""
    if running(context):
        return None, False
    if ip is not None and port is not None and brversion.is_direct_only_endpoint(ip, port):
        return None, True
    slot = pick_proxy(context.bot_data)
    if slot is None:
        return None, False
    return slot["address"], True


async def launch_nick_check(update, context):
    data = context.user_data
    proxy, ok = scan_guard(update, context, data.get("ip"), data.get("port"))
    if not ok:
        data.clear()
        await show_screen(update, "Запуск недоступен. Проверьте лимит, прокси и остановите текущие процессы.", reply_markup=menu())
        return
    entries = bots(context)
    stop_messages(context.bot_data)
    entries.clear()
    shared = context.bot_data
    shared["batch"] = secrets.token_hex(4)
    nicks = data.pop("nicks")
    ip, port = data["ip"], data["port"]
    data.clear()
    shared.update(batch_total=len(nicks), batch_attempted=0, stop_launch=False)
    await show_screen(update, f"🔍 Чек ник: проверяю {len(nicks)} ников одним ботом, строго по очереди. "
                              "Прогресс — отдельным сообщением.",
                      reply_markup=menu())
    progress = await update.effective_chat.send_message(
        f"🔍 Чек ник\n\n{ip}:{port}\n\nПодготовка запуска\n\n" + batch_summary(shared)
    )
    shared["launch_task"] = asyncio.create_task(
        run_nick_check(shared, update.effective_chat, ip, port, nicks, proxy, progress)
    )


async def launch_secret(update, context):
    data = context.user_data
    proxy, ok = scan_guard(update, context, data.get("ip"), data.get("port"))
    if not ok:
        data.clear()
        await show_screen(update, "Запуск недоступен. Проверьте лимит, прокси и остановите текущие процессы.", reply_markup=menu())
        return
    entries = bots(context)
    stop_messages(context.bot_data)
    entries.clear()
    shared = context.bot_data
    shared["batch"] = secrets.token_hex(4)
    nick, code = data.pop("pending_nick"), data.pop("code")
    method = data.pop("method", "mail")
    method_label = SECRET_METHOD_LABELS.get(method, "Почта")
    ip, port = data["ip"], data["port"]
    data.clear()
    shared.update(batch_total=1, batch_attempted=0, stop_launch=False)
    await show_screen(update, f"🔐 Secret: {nick} @ {ip}:{port}\nСпособ сброса: {method_label}\n"
                              f"Код принят и будет отправлен серверу: {code}\n"
                              "Отчёты придут отдельными сообщениями.", reply_markup=menu())
    progress = await update.effective_chat.send_message(
        f"🔐 Secret — {nick} @ {ip}:{port}\nСпособ сброса: {method_label}\n"
        f"Попытка: 1\nКод: {code}\n\nПодготовка запуска"
    )
    shared["launch_task"] = asyncio.create_task(
        run_secret(shared, update.effective_chat, ip, port, nick, code, proxy, progress,
                   method=method)
    )


async def safe_send(chat, text):
    """Telegram errors must never kill a long scan: log and move on."""
    try:
        await chat.send_message(text)
        return True
    except TelegramError:
        logging.getLogger(__name__).warning("Telegram send failed", exc_info=True)
        return False


async def send_chunked(chat, body, limit=4000):
    """Send a long report as several Telegram messages, split on line edges."""
    block = ""
    for line in body.splitlines(keepends=True):
        if len(line) > limit:
            line = line[:limit]
        if block and len(block) + len(line) > limit:
            if not await safe_send(chat, block):
                await asyncio.sleep(2)
                await safe_send(chat, block)
            block = ""
        block += line
    if block:
        if not await safe_send(chat, block):
            await asyncio.sleep(2)
            await safe_send(chat, block)


async def run_nick_check(shared, chat, ip, port, nicks, proxy, progress):
    entries = shared["bots"]
    results = []
    previous = progress.text
    live = None
    live_text = None

    async def set_live(text):
        nonlocal live, live_text
        if text == live_text:
            return
        live_text = text
        try:
            if live is None:
                live = await chat.send_message(text)
            else:
                await live.edit_text(text)
        except TelegramError:
            logging.getLogger(__name__).warning("Live nick status update failed", exc_info=True)

    async def publish(header):
        nonlocal previous
        tail = ""
        if results:
            shown = results[-15:]
            tail = "\n\n" + "\n".join(check_result_line(item) for item in shown)
            if len(results) > 15:
                tail += f"\n… и ещё {len(results) - 15} готовых"
        text = (f"🔍 Чек ник — {ip}:{port}\n\n{header}\n\n"
                + batch_summary(shared) + tail)
        text = text[:4000]
        if text != previous:
            try:
                await progress.edit_text(text)
                previous = text
            except TelegramError:
                pass

    try:
        current = None
        for number, nick in enumerate(nicks, 1):
            if shared["stop_launch"]:
                break
            current = nick
            try:
                snapshot = resource_snapshot(shared)
                if snapshot is not None and snapshot[-1] == 0:
                    await publish("Проверка остановлена: недостаточно свободной RAM с учётом резерва")
                    return
                if proxy and not brversion.is_direct_only_endpoint(ip, port) and number == 1:
                    await publish("Проверка SOCKS5 перед запуском")
                    check = await asyncio.to_thread(configured_test, proxy)
                    if shared["stop_launch"]:
                        break
                    if len(check) != 4 or not all(line.startswith("✅") for line in check):
                        await publish("Проверка остановлена: прокси не прошёл UDP-проверку")
                        return
                await publish(f"Подключение бота #{number} из {len(nicks)} — {nick}")
                shared["batch_attempted"] = number
                try:
                    process, status = await asyncio.to_thread(rakbot.launch, ip, port, nick, "check", None, proxy)
                except Exception as exc:
                    logging.getLogger(__name__).error("Nick check launch failed: %s", type(exc).__name__)
                    results.append({"nick": nick, "recover": None, "note": "ошибка запуска"})
                    continue
                entry = {"process": process, "status": status, "nick": nick,
                         "endpoint": f"{ip}:{port}", "proxy": bool(proxy), "mode": "check"}
                entries[number] = entry
                deadline = asyncio.get_running_loop().time() + 90
                scan = {}
                while process.poll() is None and asyncio.get_running_loop().time() < deadline \
                        and not shared["stop_launch"]:
                    scan = read_status(entry).get("scan") or {}
                    await set_live(f"{nick} - {scan.get('stage') or read_state(entry)}")
                    await publish(f"Подключение бота #{number} из {len(nicks)} — {nick}\n"
                                  f"Этап: {scan.get('stage') or '…'}")
                    await asyncio.sleep(1)
                if process.poll() is None:
                    await stop_process(entry)
                scan = read_status(entry).get("scan") or {}
                result = {"nick": nick, "recover": scan.get("recover_button"),
                          "registered": scan.get("registered"),
                          "in_game": scan.get("in_game"),
                          "banned": scan.get("banned"),
                          "banned_reason": scan.get("banned_reason"),
                          "state": read_state(entry),
                          "note": scan.get("note") or scan.get("recover_source"),
                          "details": read_status(entry)}
                results.append(result)
                await set_live(f"{nick} - {check_outcome_label(result)}")
                if result["recover"]:
                    await safe_send(chat, f"🔔 {nick}: найдена кнопка «Сбросить пароль».\n"
                                          f"Источник: {result['note'] or 'меню регистрации'}")
            except Exception as exc:
                logging.getLogger(__name__).error("Nick check item failed for %s: %s", nick, type(exc).__name__)
                results.append({"nick": nick, "recover": None,
                                "note": f"ошибка обработки ({type(exc).__name__})"})
            await asyncio.sleep(1)
        banned_list = [item for item in results if item.get("banned")]
        found_list = [item for item in results if not item.get("banned") and item.get("recover")]
        no_game = [item for item in results if not item.get("banned") and not item.get("recover")
                   and item.get("in_game") is not True]
        no_button = [item for item in results if not item.get("banned") and not item.get("recover")
                     and item.get("in_game") is True]
        body = (f"🔍 Чек ник завершён\n\n"
                f"Кнопка «Сбросить пароль» найдена: {len(found_list)}\n"
                f"Не зашли: {len(no_game)}\n"
                f"Заблокированы: {len(banned_list)}\n"
                f"Кнопка не найдена: {len(no_button)}\n\n"
                "Проверка шла одним ботом, строго по очереди.")
        await send_chunked(chat, body)
        if found_list:
            await send_chunked(chat, f"🔐 Кнопка сброса найдена ({len(found_list)}):\n"
                                     + "\n".join(item["nick"] for item in found_list))
        if banned_list:
            diagnostics = []
            for item in banned_list:
                reason = item.get("banned_reason") or item.get("note") or ""
                diagnostics.append(f"🔎 Диагностика — {item['nick']}:\n"
                                   + (reason + "\n\n" if reason else "")
                                   + scan_diagnostics(item.get("details") or {}))
            await send_chunked(chat, "\n\n".join(diagnostics))
    except Exception as exc:
        logging.getLogger(__name__).error("Nick check failed: %s", type(exc).__name__)
        where = f" на нике {current}" if current else ""
        await safe_send(chat, f"🔍 Чек ник: ошибка проверки ({type(exc).__name__}){where}. "
                              "Подробности — в /logs (без номера покажу логи последнего бота).")
    finally:
        try:
            await publish("Проверка остановлена" if shared["stop_launch"] else "Проверка завершена")
        except Exception:
            logging.getLogger(__name__).warning("Final nick-check publish failed", exc_info=True)


def check_result_line(result):
    if result.get("banned"):
        reason = result.get("banned_reason") or result.get("note") or ""
        return f"🚫 {result['nick']} — заблокирован" + (f" ({reason})" if reason else "")
    recover = result.get("recover")
    if result.get("in_game") is False:
        reason = result.get("note") or result.get("state") or "нет данных"
        return f"❌ {result['nick']} — в игру не зашёл ({reason})"
    icon = "✅" if recover else "➖" if recover is False else "❓"
    if recover is None:
        reason = result.get("note") or result.get("state") or "нет данных"
        return f"{icon} {result['nick']} ({reason})"
    registered = result.get("registered")
    tag = ("зарегистрирован" if registered else "не зарегистрирован") if registered is not None else "меню без данных об аккаунте"
    button = "кнопка «Сбросить пароль» найдена" if recover else "кнопка сброса не найдена"
    detail = f" — {result['note']}" if result.get("note") else ""
    return f"{icon} {result['nick']} ({tag}; {button}){detail}"


def check_outcome_label(result):
    """Short state word for the live «Ник - состояние» line."""
    if result.get("banned"):
        return "заблокирован"
    if result.get("recover"):
        return "кнопка найдена"
    if result.get("recover") is False and result.get("in_game") is True:
        return "кнопка сброса не найдена"
    return str(result.get("state") or "нет данных")


def scan_diagnostics(details):
    scan = details.get("scan") or {}
    lines = []
    failure = details.get("failure")
    if isinstance(failure, dict):
        lines.append(f"Сбой: {failure.get('code')} / {failure.get('stage')} — {failure.get('reason')}")
    events = (scan.get("events") or details.get("events") or [])[-8:]
    if events:
        lines.append("События:")
        lines.extend("  " + str(event)[:160] for event in events)
    captured = scan.get("captured") or []
    if captured:
        lines.append("Интерфейсы:")
        lines.extend(f"  {item.get('id')}: {str(item.get('json', ''))[:160]}" for item in captured[-8:])
    return "\n".join(lines) or "Данных пока нет."


SECRET_RETRY = {"kicked", "timeout", "connect_failed", "disconnected", "transport_error",
                "handshake_timeout", "server_timeout", "connection_failed", "connection_rejected",
                "connecting"}

SECRET_METHOD_LABELS = {"mail": "Почта", "vk": "ВКонтакте", "tg": "Телеграм"}


async def run_secret(shared, chat, ip, port, nick, code, proxy, progress, method="mail"):
    entries = shared["bots"]
    attempt = 0
    relayed = 0
    sent_codes = set()
    previous = progress.text
    method_label = SECRET_METHOD_LABELS.get(method, "Почта")

    async def publish(header):
        nonlocal previous
        text = (f"🔐 Secret — {nick} @ {ip}:{port}\nСпособ сброса: {method_label}\n"
                f"Попытка: {attempt}\nКод: {code}\n\n"
                f"{header}\n\n" + batch_summary(shared))
        text = text[:4000]
        if text != previous:
            try:
                await progress.edit_text(text)
                previous = text
            except TelegramError:
                pass

    async def relay(scan):
        nonlocal relayed
        scan_events = scan.get("events") or []
        fresh = scan_events[relayed:]
        relayed = len(scan_events)
        if fresh:
            await safe_send(chat, "🔐 Secret:\n" + "\n".join("• " + str(line) for line in fresh)[:3500])
        for token in scan.get("found_codes") or []:
            if str(token) not in sent_codes:
                sent_codes.add(str(token))
                await safe_send(chat, f"📩 Код с экрана сервера: {token}")

    try:
        while not shared["stop_launch"]:
            attempt += 1
            shared["batch_attempted"] = 1
            snapshot = resource_snapshot(shared)
            if snapshot is not None and snapshot[-1] == 0:
                await publish("Остановлено: недостаточно свободной RAM с учётом резерва")
                return
            if brversion.is_direct_only_endpoint(ip, port):
                proxy = None
            if proxy:
                await publish(f"Проверка SOCKS5 (попытка {attempt})")
                check = await asyncio.to_thread(configured_test, proxy)
                if shared["stop_launch"]:
                    break
                if len(check) != 4 or not all(line.startswith("✅") for line in check):
                    await publish("Остановлено: прокси не прошёл UDP-проверку")
                    return
            await publish(f"Попытка {attempt}: подключение")
            relayed = 0
            try:
                process, status = await asyncio.to_thread(
                    rakbot.launch, ip, port, nick, "secret", None, proxy, False, False, code,
                    method=method
                )
            except Exception as exc:
                logging.getLogger(__name__).error("Secret launch failed: %s", type(exc).__name__)
                await publish("Ошибка запуска процесса")
                return
            entry = {"process": process, "status": status, "nick": nick,
                     "endpoint": f"{ip}:{port}", "proxy": bool(proxy), "mode": "secret",
                     "attempt": attempt}
            entries[1] = entry
            deadline = asyncio.get_running_loop().time() + 180
            scan = {}
            while process.poll() is None and asyncio.get_running_loop().time() < deadline \
                    and not shared["stop_launch"]:
                scan = read_status(entry).get("scan") or {}
                await relay(scan)
                await publish(f"Попытка {attempt}: {scan.get('stage') or '…'}")
                await asyncio.sleep(1)
            killed = process.poll() is None
            if killed:
                await stop_process(entry)
            scan = read_status(entry).get("scan") or {}
            await relay(scan)
            state = read_state(entry)
            outcome = scan.get("outcome") or ("timeout" if killed else state)
            if outcome == "accepted":
                await safe_send(chat, f"✅ Secret: код подошёл — восстановление выполнено "
                                        f"(попытка {attempt}).\nКод: {code}")
                await publish("Завершено: код принят")
                return
            fail_note = scan.get("note") or ""
            if outcome in ("no_button", "no_click"):
                body = "⏹ Secret: кнопка «Восстановить пароль» не найдена или её нельзя нажать."
                if fail_note:
                    body += "\n" + fail_note
                await safe_send(chat, body + "\n\n" + scan_diagnostics(read_status(entry)))
                await publish("Завершено: кнопка недоступна")
                return
            if outcome == "method_error":
                await safe_send(chat, f"⏹ Secret: {fail_note or f'способ сброса «{method_label}» недоступен'}.\n\n"
                                        + scan_diagnostics(read_status(entry)))
                await publish(f"Завершено: способ «{method_label}» недоступен")
                return
            if outcome == "no_code_input":
                await safe_send(chat, f"⏹ Secret: {fail_note or 'поле ввода кода не найдено'}.\n\n"
                                        + scan_diagnostics(read_status(entry)))
                await publish("Завершено: нет поля ввода кода")
                return
            if outcome == "no_method":
                await safe_send(chat, f"⏹ Secret: {fail_note or f'в списке способов сброса нет «{method_label}»'}.\n"
                                        "Проверь список методов вручную и запусти Secret с другим способом "
                                        "сброса.\n\n" + scan_diagnostics(read_status(entry)))
                await publish(f"Завершено: нет способа «{method_label}»")
                return
            if outcome == "stopped":
                await safe_send(chat, "⏹ Secret: остановлено пользователем.")
                await publish("Завершено: остановлено")
                return
            if outcome not in SECRET_RETRY:
                body = f"⏹ Secret: остановлено ({outcome})."
                if fail_note:
                    body += " " + fail_note
                await safe_send(chat, body + "\n\n" + scan_diagnostics(read_status(entry)))
                await publish(f"Завершено: {outcome}")
                return
            if shared["stop_launch"]:
                break
            await safe_send(chat, f"🔁 Secret: {scan.get('note') or outcome} — переподключение, "
                                    f"попытка {attempt + 1} через 5 сек.")
            deadline = asyncio.get_running_loop().time() + 5
            while asyncio.get_running_loop().time() < deadline and not shared["stop_launch"]:
                await asyncio.sleep(1)
        await publish("Secret остановлен")
    except Exception as exc:
        logging.getLogger(__name__).error("Secret run failed: %s", type(exc).__name__)
        await safe_send(chat, f"🔐 Secret: ошибка ({type(exc).__name__}). Подробности — в /logs.")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE, page=0) -> None:
    if not allowed(update) or update.effective_chat is None or update.effective_chat.type != "private":
        return
    entries = bots(context)
    if context.args:
        entry = selected_bot(context, context.args)
        if entry is None:
            await show_screen(update, "Укажите номер бота из /status.", reply_markup=menu())
            return
        number = next(number for number, item in entries.items() if item is entry)
        await show_screen(update, format_private_status(number, entry), parse_mode="HTML", reply_markup=bot_keyboard(context, number, entry))
        return
    shared = context.bot_data
    if not entries and not shared.get("batch_total"):
        await show_screen(update, "RakBot не запущен. /start — подключение.", reply_markup=menu())
        return
    items = list(entries.items())
    last_page = max(0, (len(items) - 1) // 20)
    page = min(max(0, page), last_page)
    rows = []
    for number, entry in items[page * 20:(page + 1) * 20]:
        snapshot = read_state_info(entry)
        icon = "🔴" if entry["process"].poll() is not None else "🟢" if world_evidence(snapshot) or snapshot.get("state") == "authenticated" else "🟡"
        rows.append([(f"{icon} #{number} — {entry['nick']}", f"b:{shared['batch']}:{number}:status")])
    navigation = []
    if page:
        navigation.append(("◀", f"status:page:{page - 1}"))
    if page < last_page:
        navigation.append(("▶", f"status:page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([("🎛 Управление", "manage")])
    rows.append([("🔄 Обновить", f"status:page:{page}"), ("↩ Меню", "menu")])
    body = "📊 Статус ботов\n\n🌐 Подключения\n" + batch_summary(shared) + "\n\n📈 Ресурсы\n" + resource_summary(shared) + memory_summary(shared) + "\n\nВыберите бота для просмотра аккаунта и обучения."
    if last_page:
        body += f"\nСтраница {page + 1}/{last_page + 1}"
    await show_screen(update, body, reply_markup=keyboard(rows))


def bot_keyboard(context, number, entry):
    prefix = f"{context.bot_data['batch']}:{number}"
    scan_mode = entry.get("mode") in ("check", "secret")
    details = None if scan_mode else read_status(entry)
    rows = [[("🔄 Обновить", f"b:{prefix}:status"), ("📋 Логи", f"b:{prefix}:logs")]]
    if not scan_mode:
        rows.append([("🎮 Управление", f"b:{prefix}:control")])
        cbt2_info = (details or {}).get("cbt2_setup")
        if is_cbt2_entry(entry) or (isinstance(cbt2_info, dict) and cbt2_info.get("enabled")):
            rows.append([("📋 Лог автопрокачки", f"b:{prefix}:cbt2_logs")])
    if entry.get("tutorial_enabled"):
        rows.append([("📋 Этапы обучения", f"b:{prefix}:tutorial")])
    if entry["process"].poll() is None:
        if not scan_mode:
            active = context.bot_data.get("message_bot") == number and message_running(context.bot_data)
            rows.append([(("⏹ Стоп автотекста" if active else "▶ Автотекст"), f"b:{prefix}:autotext")])
        rows.append([("⏹ Остановить", f"b:{prefix}:stop")])
        options = None if scan_mode else (details or {}).get("spawn_options")
        if isinstance(options, list):
            for item in options:
                if type(item) is int and 0 <= item <= 999999999:
                    rows.append([(f"Спавн {item}", f"b:{prefix}:spawn:{item}")])
    rows.append([("↩ Все боты", "status"), ("↩ Меню", "menu")])
    return keyboard(rows)


def format_private_status(number, entry):
    headings = ("🤖 Бот #", "🌐 Подключение", "📚 Дядя Слава", "💎 Автопрокачка CBT2", "👤 Персонаж", "🔎")
    text = "\n".join(f"<b>{escape(line)}</b>" if line.startswith(headings) else escape(line)
                     for line in format_status(number, entry).splitlines())
    proc = entry.get("process")
    mem_account = getattr(proc, "account_snapshot", None)
    if isinstance(mem_account, dict):
        account = mem_account
    else:
        try:
            account = json.loads(entry["status"].with_name("account.json").read_text())
        except (OSError, ValueError, AttributeError):
            account = {}
    if entry.get("mode") == "check":
        password_line = "Пароль не используется: режим «Чек ник» только смотрит меню."
    elif entry.get("mode") == "secret":
        code = account.get("code")
        password_line = ('Код: "<tg-spoiler>' + escape(str(code)) + '</tg-spoiler>"'
                         if isinstance(code, str) and code else "Код: недоступен")
    else:
        password = account.get("password")
        if account.get("nick") != entry["nick"] or not isinstance(password, str) or not password:
            password_line = "Пароль: недоступен"
        else:
            password_line = 'Пароль: "<tg-spoiler>' + escape(password) + '</tg-spoiler>"'
    return text.replace("\n<b>🌐 Подключение</b>", "\n" + password_line + "\n\n<b>🌐 Подключение</b>", 1)


def world_evidence(details):
    if details.get("state") not in ("authenticated", "submitted"):
        return False
    if "in_world" in details:
        return details["in_world"] is True
    # Compatibility with snapshots from workers started before this update.
    return details.get("position") is not None and (
        bool(details.get("tutorial_task")) or
        any(isinstance(line, str) and line.startswith("Задание: ") for line in (details.get("screen_text") or []))
    )


def tutorial_summary(details, enabled):
    state = details.get("tutorial")
    task = details.get("tutorial_task")
    labels = {
        "waiting_quest": "⏳ Ожидание задания",
        "waiting_checkpoint": "⏳ Поиск точки задания",
        "walk_started": "🚶 Движение запрошено",
        "interaction_requested": "⏳ Взаимодействие передано движку; ждём диалог NPC",
        "interaction_failed": "⚠️ Ошибка вызова взаимодействия",
        "npc_answered": "💬 Ответ NPC отправлен",
        "kiosk_wait_button": "⏳ У киоска; кнопка взаимодействия не подтверждена",
        "kiosk_pickup_requested": "⏳ Взаимодействие с киоском; ждём меню еды",
        "kiosk_pickup_failed": "⚠️ Ошибка взаимодействия с киоском",
        "kiosk_hint_open": "⏳ Открыта подсказка о еде (интерфейс 87, ID 23)",
        "kiosk_hint_close_requested": "⏳ Запрошено закрытие подсказки 87; ждём меню",
        "kiosk_hint_closed": "⏳ Сервер подтвердил закрытие интерфейса 87; ждём меню",
        "kiosk_hint_close_failed": "⚠️ Не подтверждена доставка закрытия подсказки 87",
        "kiosk_reopen_requested": "⏳ Повторное взаимодействие с киоском; ждём меню еды",
        "kiosk_hint_reopened": "⏳ Сервер повторно открыл подсказку о еде; ждём меню",
        "kiosk_menu_open": "🍔 Получено меню еды; требуется выбор",
        "walk_failed": "⚠️ Ошибка запуска движения",
        "car_wait_assignment": "⏳ Поиск Ласточки Дяди Славы",
        "car_wait_npc": "⏳ Ожидание закрытия NPC",
        "car_wait_sync": "⏳ Ожидание пешей синхронизации",
        "car_wait_unfreeze": "⏳ Ожидание разморозки",
        "car_wait_dialog": "⏳ Ожидание закрытия диалога",
        "engine_wait_prompt": "⏳ Ожидание уведомления о запуске двигателя",
        "engine_wait_driver": "⏳ Ожидание состояния водителя",
        "engine_wait_npc": "⏳ Ожидание закрытия NPC",
        "engine_wait_match": "⏳ Формат уведомления о запуске не подтверждён",
        "engine_start_requested": "🔑 Команда /e отправлена; ждём следующее задание",
        "shop_drive_wait": "⏳ Ожидание начала поездки в 24/7",
        "shop_drive_moving": "🚗 Поездка в 24/7 по записанному маршруту",
        "shop_call_wait": "📞 Ожидание звонка Дяди Славы",
        "shop_call_answered": "📞 Ответ в очереди; ждём подтверждение доставки",
        "shop_call_ack": "📞 Ответ доставлен; ждём указание ехать дальше",
        "shop_call_failed": "⚠️ Ошибка обработки звонка",
        "shop_call_wait_quest": "📞 Звонок завершён; ждём повторное открытие задания",
        "shop_drive_arrived": "⏳ На парковке; ждём разрешение сервера на вход",
        "shop_drive_parking": "🚗 Подъезд к GPS-метке парковки",
        "shop_entry_wait": "⏳ Ожидание входа в магазин",
        "shop_entry_parked": "🚗 Машина остановлена; выход через 2 секунды",
        "shop_entry_exit": "🚶 Выход из автомобиля запрошен",
        "shop_entry_marker": "⏳ Поиск GPS-метки входа",
        "shop_entry_walk": "🚶 Подход к GPS-метке 24/7",
        "shop_entry_fallback": "🚶 Пеший маршрут до двери по PCAP",
        "shop_entry_door": "⏳ У двери; ждём переход в интерьер",
        "shop_entry_progress": "✅ Прогресс у входа сохранён; подтверждение отправлено",
        "shop_entry_inside": "✅ Интерьер магазина получен",
        "shop_entry_failed": "⚠️ Ошибка входа в магазин",
        "shop_med_wait": "⏳ Ожидание управления в магазине",
        "shop_med_walk": "🚶 Подход к списку товаров",
        "shop_med_buy": "🛒 Покупка аптечки",
        "shop_med_hint": "📖 Подсказка аптечки",
        "shop_med_inv": "🎒 Открытие инвентаря",
        "shop_med_use": "🩹 Применение аптечки",
        "shop_med_exit": "🚶 Выход из магазина",
        "shop_med_call": "📞 Второй звонок Дяди Славы",
        "shop_med_failed": "⚠️ Ошибка этапа аптечки",
        "shop_drive_failed": "⚠️ Маршрут до 24/7 остановлен",
        "styling_wait": "⏳ Ожидание поездки в стайлинг-центр",
        "styling_moving": "🚗 Поездка в стайлинг-центр по PCAP",
        "styling_line": "💬 Завершение реплики Дяди Славы",
        "styling_notice": "✅ Подтверждение уведомления",
        "styling_arrived": "⏳ У стайлинг-центра; ждём гараж",
        "styling_inside": "✅ Прибытие в стайлинг-центр",
        "styling_paint": "🎨 Бесплатная покраска автомобиля",
        "styling_exit": "🚗 Автоматический выезд из гаража",
        "styling_after_call": "📞 Звонок Дяди Славы после покраски",
        "styling_failed": "⚠️ Поездка в стайлинг-центр остановлена",
        "engine_start_failed": "⚠️ Ошибка подтверждения запуска двигателя",
        "car_hint_wait": "⏳ Закрытие обучения посадке в авто",
        "car_hint_failed": "⚠️ Не закрылась подсказка о посадке",
        "car_walk_started": "🚶 Подход к машине",
        "car_entry_requested": "🚗 Посадка запрошена; ждём новое задание",
        "car_entry_failed": "⚠️ Ошибка посадки в машину",
        "car_walk_failed": "⚠️ Ошибка подхода к машине",
        "manual_stage": "✋ Требуется ручное действие",
        "skip_attempted": "⏳ Запрошен пропуск обучения",
        "confirmation_sent": "💬 Подтверждение пропуска отправлено",
        "confirmation_failed": "⚠️ Ошибка подтверждения пропуска",
        "skip_error": "⚠️ Ошибка пропуска",
        "waiting_button": "⏳ Ожидание кнопки пропуска",
    }
    character = details.get("character") or {}
    if state == "walk_started":
        action = ("🚶 Движется к цели" if character.get("target") is not None else
                  "⏳ Движение остановилось, ждём игровое событие")
    else:
        action = labels.get(state, "⏳ Ожидание данных" if enabled else "Автопрохождение выключено")
    lines = ["📚 Дядя Слава", "Автопрохождение: " + ("включено" if enabled else "выключено")]
    if task:
        lines.append("Задание: " + str(task)[:300])
    lines.append("Этап: " + action)
    if enabled:
        refs = details.get("story_reference") or []
        if refs:
            lines.append("Видео (возможные места): " + ", ".join(
                f"{item['at_seconds'] // 60}:{item['at_seconds'] % 60:02d} — {item['description']}"
                for item in refs[:3]))
    trace = details.get("tutorial_trace") or []
    if enabled and trace:
        lines.append("Последнее событие: " + " ".join(str(trace[-1]).split())[:250])
    return "\n".join(lines)


def scan_summary(details, entry):
    scan = details.get("scan") or {}
    if not scan:
        return "🔎 Проверка\nДанные ещё не получены."
    lines = ["🔎 " + ("Чек ник" if scan.get("mode") == "check" else "Secret")]
    flags = scan.get("auth_flags") or {}
    if flags:
        shown = {key: value for key, value in flags.items() if key != "o"}
        lines.append("Флаги AUTH: " + json.dumps(shown, ensure_ascii=False))
    if scan.get("mode") == "check":
        recover = scan.get("recover_button")
        lines.append("Кнопка «Сбросить пароль»: " + (
            "найдена" if recover else "не найдена" if recover is False else "нет данных"))
        if scan.get("recover_source"):
            lines.append("Источник: " + str(scan["recover_source"])[:150])
        registered = scan.get("registered")
        if registered is not None:
            lines.append("Аккаунт зарегистрирован: " + ("да" if registered else "нет"))
    else:
        lines.append("Попытка ввода кода: " + str(scan.get("code_submit_count", 0)))
        mail = scan.get("method_selected")
        if mail is not None:
            label = SECRET_METHOD_LABELS.get(scan.get("method") or "mail", "Почта")
            lines.append(f"Способ «{label}»: " + ("выбран" if mail else "не выбран"))
        if scan.get("code_sent"):
            lines.append("Код отправлен серверу")
    codes = scan.get("found_codes") or []
    if codes:
        lines.append("Коды с экрана: " + ", ".join(map(str, codes))[:120])
    if scan.get("note"):
        lines.append("Примечание: " + str(scan["note"])[:200])
    events = scan.get("events") or []
    if events:
        lines.append("Последнее событие: " + " ".join(str(events[-1]).split())[:250])
    captured = scan.get("captured") or []
    if captured:
        lines.append("Интерфейсы (последние):")
        for item in captured[-6:]:
            lines.append(f"  {item.get('id')}: {str(item.get('json', ''))[:180]}")
    return "\n".join(lines)


def format_status(number, entry):
    process = entry["process"]
    details = read_status(entry)
    state = details.get("state", "connecting")
    alive = process.poll() is None
    in_world = alive and world_evidence(details)
    labels = {
        "connecting": "Устанавливается соединение",
        "idle": "Ожидается авторизация",
        "registering": "Регистрация персонажа",
        "logging_in": "Авторизация",
        "authenticated": "Вход подтверждён протоколом",
        "submitted": "Регистрация отправлена",
        "closed": "Диалог авторизации закрыт",
        "timeout": "Тайм-аут авторизации",
        "connection_failed": "Не удалось подключиться",
        "handshake_timeout": "Тайм-аут рукопожатия",
        "connection_rejected": "Соединение отклонено",
        "transport_error": "Ошибка сетевого транспорта",
        "server_timeout": "Сервер перестал присылать пакеты",
        "disconnected": "Соединение потеряно",
        "stopped": "Остановлен",
        "error": "Ошибка движка",
        "registration_required": "Требуется регистрация",
        "auth_password_rejected": "Сервер отклонил пароль",
        "nickname_taken": "Ник уже занят",
        "waiting_menu": "Ожидание меню регистрации",
        "scanning": "Проверка меню",
        "method_select": "Выбор способа сброса",
        "code_sent": "Код отправлен, ожидание ответа",
        "accepted": "Код принят",
        "kicked": "Сервер разорвал соединение",
        "no_button": "Кнопка «Восстановить пароль» не найдена",
        "no_click": "Кнопка недоступна для нажатия",
        "no_code_input": "Поле ввода кода не найдено",
        "no_game": "В игру не зашёл",
        "no_menu": "Меню регистрации не получено",
        "method_error": "Способ сброса недоступен",
        "no_method": "В списке нет способа сброса",
        "done": "Проверка завершена",
    }
    if not alive:
        heading = f"🔴 Процесс завершён (код {process.returncode})"
    elif in_world:
        heading = "🟢 В игре — получены координаты и игровые задания"
    elif state == "authenticated":
        heading = "🟢 Авторизован — ожидаются игровые данные"
    elif state in ("idle", "registering", "logging_in", "submitted"):
        heading = "🟡 Соединение установлено — ожидание игровых данных"
    elif state in ("connecting",):
        heading = "🟡 Подключение"
    else:
        heading = "🔴 " + labels.get(state, "Неизвестное состояние")
    route = entry.get("proxy_label") or ("SOCKS5" if entry.get("proxy") else "напрямую")
    lines = [f"🤖 Бот #{number}", f"Ник: {entry['nick']}", f"Сервер: {entry['endpoint']}",
             "🌐 Подключение", heading, "Транспорт: " + route,
             "Авторизация: " + labels.get(state, "Неизвестное состояние")]
    if state == "submitted" and in_world:
        lines[-1] += " (игровые данные уже получены)"
    if entry.get("spawn_note"):
        lines.append("🚉 " + entry["spawn_note"])
    if details.get("spawn_queued") and not in_world:
        lines.append("Запрос спавна передан движку")
    if details.get("spawn_options") is not None:
        lines.append("Выбор спавна: " + json.dumps(details["spawn_options"], ensure_ascii=False)[:500])
    failure = details.get("failure")
    if isinstance(failure, dict):
        lines.append(f"Ошибка: {failure.get('stage', '?')} — {failure.get('reason', '?')}"[:350])
    if entry.get("launch_timeout"):
        lines.append("Превышено время ожидания входа (60 сек.)")
    if entry.get("mode") in ("check", "secret"):
        summary = scan_summary(details, entry)
        if summary:
            lines.extend(["", summary])
    else:
        lines.extend(["", tutorial_summary(details, entry.get("tutorial_enabled"))])
        cbt2_info = details.get("cbt2_setup")
        if isinstance(cbt2_info, dict) and cbt2_info.get("enabled"):
            lines.extend(["", "💎 Автопрокачка CBT2", str(cbt2_info.get("summary") or "выполняется")])
            if cbt2_info.get("failed_stage") or cbt2_info.get("failed_reason"):
                fail_label = cbt2_info.get("failed_stage_label") or cbt2_info.get("failed_stage") or "неизвестно"
                lines.append(f"❌ На каком моменте упал: {fail_label}")
                if cbt2_info.get("failed_reason"):
                    lines.append(f"Причина: {cbt2_info['failed_reason']}")
    character = details.get("character") or {}
    coords = character.get("position") or details.get("position")
    if character or coords is not None:
        lines.extend(["", "👤 Персонаж"])
        if isinstance(coords, list) and len(coords) == 3 and all(isinstance(v, (int, float)) for v in coords):
            best = stations.nearest_station(coords)
            if best[1] <= stations.SPAWN_RADIUS:
                lines.append(f"Вокзал: {best[0]} (~{int(best[1])} м от центра)")
            else:
                lines.append(f"Вокзал: вне вокзалов (ближайший — {best[0]}, {int(best[1])} м)")
        if character.get("level") is not None:
            lines.append(f"Уровень: {character['level']}")
        if character.get("health") is not None:
            lines.append(f"Здоровье: {character['health']}")
        if character.get("money") is not None:
            lines.append(f"Баланс: {character['money']}")
    if alive:
        rss = bot_memory_kib(process)
        if rss is not None:
            lines.extend(["", f"📈 RAM бота: ~{rss / 1024:.1f} МиБ"])
    return "\n".join(lines)


def read_state_info(entry):
    proc = entry.get("process")
    mem_state = getattr(proc, "state_snapshot", None)
    if isinstance(mem_state, dict):
        return mem_state
    path = entry["status"].with_name("state.json")
    if not path.is_file():
        path = entry["status"]
    try:
        info = path.stat()
        stamp = (path, info.st_ino, info.st_mtime_ns, info.st_size)
    except OSError:
        return {"state": "connecting"}
    cached = entry.get("state_cache")
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        state = json.loads(path.read_text())
        if not isinstance(state, dict):
            return {"state": "connecting"}
    except (OSError, ValueError, AttributeError):
        return {"state": "connecting"}
    if "in_world" not in state and path.name == "state.json" and state.get("state") in ("submitted", "authenticated"):
        details = read_status(entry)
        state["in_world"] = world_evidence(details)
        # Legacy worker snapshots can change without rewriting state.json.
        return state
    entry["state_cache"] = (stamp, state)
    return state


def read_state(entry):
    return read_state_info(entry).get("state", "connecting")


def read_status(entry):
    if not isinstance(entry, dict):
        return {}
    proc = entry.get("process")
    snap_fn = getattr(proc, "get_status_snapshot", None)
    if callable(snap_fn):
        snap = snap_fn()
        if isinstance(snap, dict):
            return snap
    mem_status = getattr(proc, "status_snapshot", None)
    if isinstance(mem_status, dict):
        return mem_status
    path = entry.get("status")
    if path is None:
        return {}
    try:
        info = path.stat()
        stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
    except OSError:
        return {}
    cached = entry.get("status_cache")
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        parsed = json.loads(path.read_text())
        if not isinstance(parsed, dict):
            return {}
        entry["status_cache"] = (stamp, parsed)
        return parsed
    except (OSError, ValueError, KeyError):
        return {}


async def mapexport_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    endpoint = map_capture.configured_endpoint()
    if not endpoint:
        await update.effective_message.reply_text("Укажите разрешённый тестовый сервер в BOT_MAP_CAPTURE_ENDPOINT (IP:порт) и перезапустите приложение.")
        return
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "map_objects.zip"
        try:
            counts = await asyncio.to_thread(map_capture.export_map, rakbot.DATA, endpoint, output)
        except (OSError, map_capture.sqlite3.Error):
            await update.effective_message.reply_text("Не удалось прочитать базу карты.")
            return
        if counts is None:
            await update.effective_message.reply_text("Данных пока нет. Войдите существующим аккаунтом на разрешённый сервер.")
            return
        with output.open("rb") as document:
            await update.effective_message.reply_document(
                document=document, filename=output.name,
                caption=f"3D-тексты: {counts['labels']} | Пикапы: {counts['pickups']}\nТолько объекты, полученные при стриминге карты."
            )


async def logs_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entries = bots(context)
    note = ""
    if context.args:
        entry = selected_bot(context, context.args)
        if entry is None:
            await show_screen(update, "Укажите /logs НОМЕР_БОТА. Номера доступны в /status.")
            return
    elif entries:
        entry = entries[max(entries)]
        note = f"Показаны логи последнего бота. Для другого: /logs НОМЕР (номера — в /status).\n\n"
    else:
        await show_screen(update, "Укажите /logs НОМЕР_БОТА. Номера доступны в /status.")
        return
    status = read_status(entry)
    events = status.get("events", [])
    engine_log = status.get("engine_log", [])
    cbt2_info = status.get("cbt2_setup")
    body = "\n".join(events) if events else "Событий пока нет."
    if isinstance(cbt2_info, dict) and cbt2_info.get("enabled"):
        body += "\n\n— автопрокачка CBT2 —\n" + format_cbt2_upgrade_log(cbt2_info)
    if engine_log:
        body += "\n\n— журнал движка (рукопожатие/сеть) —\n" + "\n".join(engine_log)
    number = next(number for number, item in entries.items() if item is entry)
    await show_long_screen(update, f"📋 Логи — #{number} {entry['nick']}",
                           note + body,
                           bot_keyboard(context, number, entry))


async def spawn_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    args = context.args
    entry = selected_bot(context, args[:-1]) if args else None
    if entry is None or entry["process"].poll() is not None:
        await show_screen(update, "Укажите /spawn НОМЕР_БОТА ID. Номера доступны в /status.")
        return
    options = read_status(entry).get("spawn_options")
    if not isinstance(options, list):
        await show_screen(update, "Сервер пока не прислал меню выбора спавна.")
        return
    ids = [item for item in options if type(item) is int]
    if not re.fullmatch(r"[0-9]{1,9}", args[-1]) or int(args[-1]) not in ids:
        await show_screen(update, "Используйте /spawn НОМЕР_БОТА ID из числовых вариантов меню. /status — посмотреть меню.")
        return
    spawn_id = int(args[-1])
    proc = entry.get("process")
    enq_spawn = getattr(proc, "enqueue_spawn", None)
    if callable(enq_spawn):
        enq_spawn(spawn_id)
    else:
        path = entry["status"].with_name("spawn_request.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"id": spawn_id}))
        tmp.replace(path)
    number = next(number for number, item in bots(context).items() if item is entry)
    await show_screen(update, "Выбор передан движку.", reply_markup=bot_keyboard(context, number, entry))


async def stop_process(data):
    process = data.get("process")
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            await asyncio.to_thread(process.wait, 5)
        except TimeoutExpired:
            process.kill()
            await asyncio.to_thread(process.wait)


async def stop_all_processes(entries_iter):
    """Signal all active bots to stop simultaneously, then wait in one thread-pool worker (zero executor starvation)."""
    active_procs = []
    for item in entries_iter:
        item["stop_requested"] = True
        proc = item.get("process")
        if proc is not None and proc.poll() is None:
            proc.terminate()
            active_procs.append(proc)
    if not active_procs:
        return

    def _wait_all():
        deadline = time.monotonic() + 5.0
        for proc in active_procs:
            rem = max(0.02, deadline - time.monotonic())
            try:
                proc.wait(rem)
            except TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(0.5)
                except Exception:
                    pass

    await asyncio.to_thread(_wait_all)


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    entries = bots(context)
    if context.args:
        entry = selected_bot(context, context.args)
        if entry is None:
            await show_screen(update, "Укажите номер бота из /status.")
            return
        if context.bot_data.get("message_bot") in entries and entries[context.bot_data["message_bot"]] is entry:
            stop_messages(context.bot_data)
        entry["stop_requested"] = True
        await stop_process(entry)
        number = next(number for number, item in entries.items() if item is entry)
        await show_screen(update, f"⏹ Бот #{number} — {entry['nick']} остановлен.", reply_markup=bot_keyboard(context, number, entry))
        return
    stop_messages(context.bot_data)
    await cancel_launch(context.bot_data)
    await stop_all_processes(list(entries.values()))
    context.user_data.pop("step", None)
    await show_screen(update, "Все RakBot остановлены.", reply_markup=menu())


def control_keyboard(prefix):
    return keyboard([
        [("📝 Текст", f"b:{prefix}:text"), ("🔘 Кнопки", f"b:{prefix}:buttons")],
        [("💬 Чат / команды", f"b:{prefix}:chat"), ("🚶 Ходьба", f"b:{prefix}:walk")],
        [("🛑 Стоп движения", f"b:{prefix}:halt"), ("📍 Координаты", f"b:{prefix}:coords")],
        [("📋 Диалоги", f"b:{prefix}:dialog"), ("👤 Персонаж", f"b:{prefix}:character")],
        [("👥 Игроки", f"b:{prefix}:players"), ("🎒 Инвентарь", f"b:{prefix}:inventory")],
        [("🔧 Интерфейсы", f"b:{prefix}:interfaces")],
        [("↩ К боту", f"b:{prefix}:status"), ("↩ Меню", "menu")],
    ])


async def queue_control(update, context, entry, number, action, value=None, dialog=None, snapshot=None):
    prefix = f"{context.bot_data['batch']}:{number}"
    markup = control_keyboard(prefix)
    proc = entry["process"]
    if proc.poll() is not None:
        await show_screen(update, "Процесс не работает.", reply_markup=markup)
        return
    job = {"action": action, "value": value, "time": time.time()}
    if dialog:
        job.update(dialog_id=dialog.get("dialog_id"), dialog_updated=dialog.get("updated_at"))
    enq = getattr(proc, "enqueue_control", None)
    if callable(enq):
        if not enq(job):
            await show_screen(update, "Предыдущее действие ещё ожидает обработки.", reply_markup=markup)
            return
    else:
        path = entry["status"].with_name("control_request.json")
        if path.exists():
            await show_screen(update, "Предыдущее действие ещё ожидает обработки.", reply_markup=markup)
            return
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(job, ensure_ascii=False))
            tmp.replace(path)
        except OSError:
            await show_screen(update, "Не удалось записать запрос движку.", reply_markup=markup)
            return
    body = "Действие поставлено в очередь. Результат — в логах или разделе управления."
    if snapshot is not None:
        body += "\n\nПоследние полученные данные:\n" + str(snapshot)[:1800]
    await show_screen(update, body, reply_markup=markup)


async def receive_control(update, context, value):
    data = context.user_data
    number, action = data.get("control_number"), data.get("control_action")
    entry = selected_bot(context, [number]) if isinstance(number, str) else None
    if entry is None or data.get("control_batch") != context.bot_data.get("batch"):
        data.clear()
        await show_screen(update, "Выбор устарел.", reply_markup=menu())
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
        await show_screen(update, "Некорректный ввод. Повторите или вернитесь в меню.")
        return
    data.clear()
    await queue_control(update, context, entry, number, action, value, dialog)


async def show_control(update, context, number, action):
    entry = selected_bot(context, [number])
    if entry is None:
        await show_screen(update, "Бот не найден.", reply_markup=menu())
        return
    prefix = f"{context.bot_data['batch']}:{number}"
    markup = control_keyboard(prefix)
    title = f"Бот #{number} — {entry['nick']}"
    if context.user_data.get("step") == "control_input":
        context.user_data.clear()
    details = read_status(entry)
    result = details.get("control_result")
    character = details.get("character") or {}
    if action == "control":
        await show_screen(update, title + "\nВыберите действие:" + (f"\nПоследний результат: {result}" if result else ""), reply_markup=markup)
        return
    if action in ("halt", "players", "inventory"):
        snapshot = details.get("inventory" if action == "inventory" else "players_view") if action != "halt" else None
        await queue_control(update, context, entry, number, action, snapshot=snapshot)
        return
    if action in ("coords", "character"):
        if action == "coords":
            values = {"Позиция движка": character.get("position"), "Позиция от сервера": details.get("position"),
                      "Цель движения": character.get("target"), "Контрольная точка (x,y,z,радиус)": details.get("checkpoint"),
                      "Race checkpoint": details.get("race_checkpoint"),
                      "Метки карты": details.get("map_icons"),
                      "Ближайшие 3D-надписи": details.get("nearby_labels"),
                      "Проверка pickup (ok/error, всего, до 25 м)": details.get("pickup_scan"),
                      "Ближайшие pickup (до 25 м)": details.get("nearby_pickups"),
                      "Режим синхронизации": character.get("sync"),
                      "Управление заблокировано": details.get("frozen"),
                      "Диагностика взаимодействия": details.get("tutorial_interaction_check"),
                      "Транспорт обучения (UTC)": details.get("tutorial_transport")}
        else:
            cbt2_info = details.get("cbt2_setup")
            values = {"ID": character.get("id"), "Уровень": character.get("level"),
                      "Здоровье": character.get("health"),
                      "Броня": character.get("armour"), "Баланс": character.get("money"),
                      "Скин": character.get("skin"), "Интерьер": character.get("interior"),
                      "Состояние": character.get("sync"), "Управление заблокировано": details.get("frozen")}
            if isinstance(cbt2_info, dict) and cbt2_info.get("enabled"):
                values["Автопрокачка CBT2"] = cbt2_info.get("summary")
        body = "\n".join(f"{key}: {value if value is not None else 'нет данных'}" for key, value in values.items())
        await show_long_screen(update, title, body, markup)
        return
    if action in ("chat", "walk", "dialog", "buttons"):
        if entry["process"].poll() is not None:
            await show_screen(update, "Процесс не работает.", reply_markup=markup)
            return
        dialog = character.get("dialog") if action == "dialog" else None
        if action == "dialog":
            if not dialog or dialog.get("dialog_id") in (None, -1, 65535):
                await show_screen(update, "Движок не видит открытого диалога.", reply_markup=markup)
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
        await show_screen(update, title + "\n" + prompt[:2700], reply_markup=markup)
        return
    key, heading = {
        "text": ("screen_text", "Последний полученный текст (включая историю)"),
        "buttons": ("screen_buttons", "Последние распознанные кнопки (актуальность не гарантирована)"),
        "interfaces": ("interface_events", "Последние входящие интерфейсы (UTC, известные события и структура неизвестных)"),
    }[action]
    values = details.get(key)
    if action == "interfaces" and isinstance(values, list):
        unknown = details.get("interaction_events") or []
        values = [
            f"{event['time']} UTC | ID {event['id']} | {event['name']}\n{event['json']}"
            for event in values
        ]
        values.append("Неизвестные интерфейсы при первом задании:\n" + ("\n\n".join(
            f"{event['time']} UTC | ID {event['id']}\n{event['json']}" for event in unknown
        ) if unknown else "не обнаружены"))
        rpc = details.get("unknown_rpcs")
        if rpc is not None:
            values.append("Нераспознанные входящие RPC (ID, размер, количество, последнее время UTC):\n" + ("\n".join(
                f"{item['id']} | {item['bytes']} байт | {item['count']} | {item['last']}" for item in rpc
            ) if rpc else "не обнаружены"))
    if values is None:
        body = "Данные пока не получены. Перезапустите игровой процесс после обновления."
    elif not values:
        body = "Движок пока не получил соответствующих элементов."
    else:
        body = "\n\n".join(str(value) for value in values)
    await show_long_screen(update, title + "\n" + heading, body, markup)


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
    if action.startswith("secret:method:") and context.user_data.get("step") != "method":
        await query.answer("Кнопка устарела. Откройте /start.", show_alert=True)
        return
    try:
        await query.answer()
    except TelegramError:
        logging.getLogger(__name__).warning("Could not acknowledge Telegram callback")
    if not action.startswith("dodge:"):
        dodge_state = context.bot_data.get("dodge_runner")
        if isinstance(dodge_state, dict):
            dodge_state["status_message"] = None
    context.args = []
    if action == "menu":
        await start(update, context)
    elif action == "dodge:menu":
        await show_dodge_menu(update, context)
    elif action == "dodge:start":
        await start_dodge_runner(update, context)
    elif action == "dodge:stop":
        await stop_dodge_runner(context.bot_data)
        await show_dodge_menu(update, context)
    elif action == "dodge:json":
        await send_dodge_winners_json(update, context)
    elif action == "test:slava":
        await begin_slava_test(update, context)
    elif action == "test:cbt2_upgrade":
        await begin_cbt2_upgrade_test(update, context)
    elif action == "test:cbt2_transfer":
        await begin_cbt2_transfer_test(update, context)
    elif action == "test:cbt2_transfer:start":
        await start_cbt2_transfer_test(update, context)
    elif action == "test:cbt2_upgrade:default":
        ip, port = CBT2_PARALLEL_AUTO_ENDPOINT
        await start_cbt2_upgrade_test(update, context, ip, port)
    elif action == "test:cbt2_upgrade:custom":
        if running(context):
            await show_screen(update, "Сначала остановите запущенные RakBot.", reply_markup=menu())
            return
        context.user_data.clear()
        context.user_data["step"] = "cbt2_test_endpoint"
        await show_screen(
            update,
            "💎 Тест автопрокачки CBT2\n\nВведите IP:порт сервера для теста (например, 80.66.82.19:7030):",
            reply_markup=keyboard([[("↩ К тестам", "section:tests")]]),
        )
    elif action in ("section:accounts", "section:check", "section:secret", "section:tests"):
        await show_section(update, context, action.split(":")[1])
    elif action in ("mode:existing", "mode:auto", "mode:check", "mode:secret"):
        await begin_mode(update, context, action.split(":")[1])
    elif action.startswith("count:"):
        await set_count(update, context, action.split(":", 1)[1])
    elif action.startswith("secret:method:"):
        method = action.rsplit(":", 1)[1]
        if method not in SECRET_METHOD_LABELS or context.user_data.get("step") != "method":
            return
        context.user_data["method"] = method
        context.user_data["step"] = "code"
        await show_screen(update, "Введите код сброса пароля (1–32 символа: буквы, цифры, "
                                  "дефис, подчёркивание). Код будет отправлен серверу и "
                                  "продублирован вам в чат:", reply_markup=keyboard([[("↩ Отмена", "menu")]]))
    elif action == "saved":
        data = context.user_data
        if data.get("step") == "password" and rakbot.profile_path(data["ip"], data["port"], data["pending_nick"]).is_file():
            await accept_password(update, context, None)
    elif action in ("settings", "settings:proxy", "settings:tutorial", "settings:auto_upgrade"):
        await show_settings(
            update,
            context,
            toggle=(action == "settings:proxy"),
            tutorial_toggle=(action == "settings:tutorial"),
            auto_upgrade_toggle=(action == "settings:auto_upgrade"),
        )
    elif action == "settings:version":
        context.user_data.clear()
        context.user_data["step"] = "version"
        current = brversion.override_value()
        await show_screen(update, "🧩 Версия клиента для ЗБТ / тестовых серверов.\n\n"
                                  "По умолчанию используется сборка из brvercheck cbt2 "
                                  f"(резерв: {brversion.CBT2_CLIENT_VERSION}, Android platform=1).\n\n"
                                  "Сейчас: " + (f"вручную: {current}" if current else f"авто (brvercheck cbt2 / {brversion.CBT2_CLIENT_VERSION})")
                          + f"\n\nВведите числовой код версии (например, {brversion.CBT2_CLIENT_VERSION}) — или «auto», "
                            "чтобы брать значение автоматически:",
                          reply_markup=keyboard([[("↩ Назад", "settings")]]))
    elif action == "settings:proxy_free":
        context.user_data.clear()
        if context.bot_data.get("proxy_free_running"):
            await show_screen(update, "Проверка уже выполняется.", reply_markup=keyboard([[("↩ Настройки", "settings")]]))
            return
        context.user_data["step"] = "proxy_count"
        await show_screen(update,
                          "🆓 Сколько рабочих прокси найти?\n\n"
                          "Введи числом от 1 до 200 — проверю кандидатов из открытых списков, "
                          "пока не найду столько прокси с рабочим UDP. Пинг каждого прошедшего "
                          "покажу, но на выбор он не влияет: берётся каждый, кто прошёл UDP:",
                          reply_markup=keyboard([
                              [("25", "settings:proxy_free:25"), ("50", "settings:proxy_free:50")],
                              [("100", "settings:proxy_free:100"), ("200", "settings:proxy_free:200")],
                              [("↩ Настройки", "settings")],
                          ]))
    elif re.fullmatch(r"settings:proxy_free:[0-9]{1,3}", action):
        await start_proxy_refresh(update, context, int(action.rsplit(":", 1)[1]))
    elif action == "settings:proxy_check":
        context.user_data.clear()
        if context.bot_data.get("proxy_free_running"):
            await show_screen(update, "Проверка уже выполняется.", reply_markup=keyboard([[("↩ Настройки", "settings")]]))
            return
        pool = proxy_pool()
        if not pool:
            await show_screen(update, "Пул пуст — сначала нажми «🆓 Найти прокси».",
                              reply_markup=keyboard([[("↩ Настройки", "settings")]]))
            return
        context.bot_data["proxy_free_running"] = True
        progress = await update.effective_chat.send_message(
            f"🔍 Проверка пула ({len(pool)})\n\nПроверяю UDP-ASSOCIATE и меряю пинг…")
        asyncio.create_task(recheck_pool(context.bot_data, progress))
    elif action == "settings:proxy_clear":
        context.user_data.clear()
        try:
            save_settings(proxy_pool=[], proxy_pings={})
        except OSError:
            await show_screen(update, "Не удалось очистить пул.",
                              reply_markup=keyboard([[("↩ Настройки", "settings")]]))
            return
        await show_screen(update, "🗑 Пул очищен.", reply_markup=keyboard([[("↩ Настройки", "settings")]]))
    elif action.startswith("settings:cap:"):
        delta = {"-1": -1, "0": 0, "1": 1}.get(action.rsplit(":", 1)[1], 0)
        await show_settings(update, context, cap_delta=delta)
    elif action in ("settings:texts", "settings:text_list", "settings:text_interval", "settings:text_stop", "settings:text_auto"):
        await show_message_settings(update, context, action)
    elif action == "resources":
        await show_screen(update, "Ресурсы хостинга\n\n" + resource_summary(context.bot_data) + memory_summary(context.bot_data), reply_markup=menu())
    elif action == "manage":
        await show_manage(update, context)
    elif action in ("manage:follow", "manage:repeat"):
        context.user_data.clear()
        context.user_data["step"] = "manage_follow" if action == "manage:follow" else "manage_repeat"
        if action == "manage:follow":
            prompt = ("🚶 Идти за персонажем\n\nПришли ник персонажа, за которым должны идти все боты "
                      "(начнут идти, когда он подойдёт на 10 м). Пришли «Стоп», чтобы выключить.")
        else:
            prompt = ("🔁 Повтор текста\n\nПришли ник своего персонажа — все боты моментально повторят "
                      "каждое его сообщение в чате. Пришли «Стоп», чтобы выключить.")
        await show_screen(update, prompt, reply_markup=manage_keyboard())
    elif action == "manage:spawn" or re.fullmatch(r"manage:spawn:[0-9]{1,2}", action):
        context.user_data.clear()
        context.user_data["step"] = "manage_spawn"
        suffix = action.rsplit(":", 1)[-1]
        if suffix.isdigit() and int(suffix) < len(stations.STATION_NAMES):
            await receive_manage(update, context, stations.STATION_NAMES[int(suffix)])
            return
        await show_screen(update,
                          "🚉 Спавн\n\nВыбери вокзал кнопкой или пришли его название текстом. "
                          "Каждый бот будет перезаходить в игру, пока не окажется в 500 м от "
                          "выбранного вокзала. Пришли «Стоп», чтобы выключить.",
                          reply_markup=spawn_keyboard())
    elif action == "status":
        await status_command(update, context)
    elif re.fullmatch(r"status:page:[0-9]{1,9}", action):
        await status_command(update, context, page=int(action.rsplit(":", 1)[1]))
    elif action == "stop":
        await stop_command(update, context)
    elif action.startswith("b:"):
        parts = action.split(":")
        if len(parts) not in (4, 5) or parts[1] != context.bot_data.get("batch"):
            await show_screen(update, "Эти кнопки устарели. Откройте статус заново.", reply_markup=menu())
            return
        context.args = [parts[2]]
        handler = {"status": status_command, "logs": logs_command, "stop": stop_command}.get(parts[3])
        if parts[3] in ("control", "text", "buttons", "interfaces", "chat", "walk", "halt", "coords", "character", "players", "inventory", "dialog") and len(parts) == 4:
            await show_control(update, context, parts[2], parts[3])
        elif parts[3] == "tutorial" and len(parts) == 4:
            entry = selected_bot(context, context.args)
            if entry is None:
                await show_screen(update, "Бот не найден.", reply_markup=menu())
                return
            trace = read_status(entry).get("tutorial_trace") or []
            body = "\n".join(str(line) for line in trace) or "Этапы пока не получены."
            await show_long_screen(update, "📋 Дядя Слава — этапы", body, bot_keyboard(context, int(parts[2]), entry))
        elif parts[3] == "cbt2_logs" and len(parts) == 4:
            entry = selected_bot(context, context.args)
            if entry is None:
                await show_screen(update, "Бот не найден.", reply_markup=menu())
                return
            cbt2_info = read_status(entry).get("cbt2_setup")
            body = format_cbt2_upgrade_log(cbt2_info)
            await show_long_screen(
                update,
                f"💎 Автопрокачка CBT2 — #{parts[2]} {entry['nick']}",
                body,
                bot_keyboard(context, int(parts[2]), entry),
            )
        elif parts[3] == "autotext" and len(parts) == 4:
            await toggle_messages(update, context, parts[2])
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
    stop_messages(app.bot_data)
    await cancel_launch(app.bot_data)
    await stop_dodge_runner(app.bot_data)
    await stop_all_processes(list(app.bot_data.get("bots", {}).values()))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    int(os.environ["BOT_OWNER_ID"])
    max_bots()
    app = (
        Application.builder()
        .token(os.environ["BOT_TOKEN"])
        .concurrent_updates(True)
        .connection_pool_size(16)
        .get_updates_connection_pool_size(4)
        .post_stop(shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("status", status_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("stop", stop_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("logs", logs_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("mapexport", mapexport_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("spawn", spawn_command, filters=filters.ChatType.PRIVATE))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.Document.ALL, receive_document))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT, receive_text))
    app.add_error_handler(error_handler)
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
