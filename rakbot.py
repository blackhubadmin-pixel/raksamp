"""Run one pinned PyRakBR client as an independent child process."""
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from collections import deque
from threading import Lock
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".bbot"
REVISION = "2aa048da0219124e1c0c5b4cbb81805c45e28338"
ENGINE = DATA / ("PyRakBR-" + REVISION)
BUILD = "diag-3"


def valid_repeat_text(text):
    return isinstance(text, str) and 1 <= len(text) <= 120 and bool(text.strip()) and not text.lstrip().startswith("/") and all(ch.isprintable() for ch in text)


def quest_words(value):
    return re.sub(r"\{[0-9a-fA-F]{6,8}\}", "", str(value or "")).casefold().replace("ё", "е").strip()


def registration_skin_pool(gender):
    # Candidate starter IDs; override with the server's confirmed starter list.
    defaults = "78,79" if gender == 0 else "77,75"
    name = "BOT_STARTER_SKINS_MALE" if gender == 0 else "BOT_STARTER_SKINS_FEMALE"
    raw = os.environ.get(name, defaults)
    ids = tuple(dict.fromkeys(int(item.strip()) for item in raw.split(",") if item.strip()))
    if not ids or any(item < 0 or item > 65535 for item in ids):
        raise ValueError(f"Invalid {name}")
    return ids


def stop_quest_row(title, info, style, button1):
    if quest_words(title) != "управление заданием" or style not in (2, 4, 5) or quest_words(button1) != "выбрать":
        return None
    rows = str(info or "").replace("\r\n", "\n").split("\n")
    if style == 5:
        rows = rows[1:]
    for index, row in enumerate(rows):
        label = re.sub(r"^\d+[.)]\s*", "", quest_words(row.split("\t", 1)[0]))
        if label == "прекратить прохождение":
            return index
    return None


def is_uncle_slava(value):
    return bool(re.search(r"\bдяд(?:я|и|е|ю|ей)\s+слав(?:а|ы|е|у|ой)\b", quest_words(value)))


def quest_exit_label(value):
    label = quest_words(value)
    return bool(re.search(r"(?:хочу|желаю)\s+(?:выйти|прервать|отменить|остановить|прекратить)|(?:выйти|выход|прервать|отменить|остановить|прекратить|покинуть)\s+(?:из\s+)?(?:квест|задани|прохождени)", label)) or label in ("выйти", "выход", "прервать", "отменить", "остановить", "отказаться")


def quest_confirm_context(value):
    label = quest_words(value)
    return bool(re.search(r"квест|задани|дяд[яеию]\s+слав", label)) and bool(re.search(r"отмен|прерва|останов|прекрат|выход|выйти|отказ|покин", label))


def prepare_engine():
    if (ENGINE / "bot.py").is_file():
        return ENGINE
    DATA.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=DATA) as directory:
        temp = Path(directory)
        archive = temp / "source.zip"
        url = f"https://codeload.github.com/Sahiro01/PyRakBR-fork/zip/{REVISION}"
        with urlopen(url, timeout=30) as response:
            archive.write_bytes(response.read(8 * 1024 * 1024 + 1))
        if archive.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Unexpected archive size")
        source = temp / "source"
        with ZipFile(archive) as z:
            for entry in z.infolist():
                parts = PurePosixPath(entry.filename).parts[1:]
                if entry.is_dir() or not parts or ".." in parts:
                    continue
                if parts[0] not in {"core", "logic", "samp", "bot.py", "LICENSE"}:
                    continue
                target = source.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(entry))
        if not (source / "bot.py").is_file():
            raise ValueError("PyRakBR source missing")
        source.rename(ENGINE)
    return ENGINE


def profile_path(ip, port, nick):
    return DATA / "profiles" / f"{ip}_{port}_{nick}" / "account.json"


def random_nick(ip, port, used):
    names = ("Alex", "Mark", "Daniel", "Roman", "Max", "Ivan", "Anton", "Artem", "Leon", "David")
    while True:
        surname = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(8)).capitalize()
        nick = f"{secrets.choice(names)}_{surname}"
        if nick.casefold() not in used and not profile_path(ip, port, nick).exists():
            return nick


def get_profile(ip, port, nick, password=None):
    path = profile_path(ip, port, nick)
    folder = path.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if password is not None or not path.exists():
        if password is None:
            password = str(100000 + secrets.randbelow(900000))
        tmp = path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({"ip": ip, "port": port, "nick": nick, "password": password}, f)
        tmp.replace(path)
    return path


def launch(ip, port, nick, mode, password=None):
    engine = prepare_engine()
    profile = get_profile(ip, port, nick, password)
    status = profile.with_name("status.json")
    status.unlink(missing_ok=True)
    status.with_name("spawn_request.json").unlink(missing_ok=True)
    status.with_name("repeat_request.json").unlink(missing_ok=True)
    status.with_name("repeat_request.processing").unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in {"BOT_TOKEN", "BOT_OWNER_ID"}}
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), str(profile), mode],
        cwd=engine, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return process, status


def worker(profile, mode):
    sys.path.insert(0, str(ENGINE))
    from bot import Bot
    from logic.registration import RegistrationConfig
    from logic.json_ui import JsonUIConfig
    from logic.events import emitter
    from samp.interfaces import InterfaceID
    from samp.sync import PlayerSyncScheduler

    account = json.loads(profile.read_text())
    status = profile.with_name("status.json")
    stopping = False
    request = status.with_name("spawn_request.json")
    repeat_request = status.with_name("repeat_request.json")
    repeat = None
    quest = {"registered": False, "submitted_at": None, "seen": False,
             "sent_at": None, "response": None, "state": "",
             "uncle_seen": False, "exit_pending": None, "exit_count": 0, "last_exit": 0.0,
             "quest_ui_at": None, "quest_ui_exit_at": None, "finished": False,
             "cinematic_at": None, "cinematic_count": 0}
    events = deque(maxlen=12)
    lock = Lock()
    spawn_options = None
    spawn_queued = False
    server_position = None
    auth_block = None
    screen = {}
    buttons = {}
    textdraws = {}
    recent_text = deque(maxlen=30)
    unknown_ui = deque(maxlen=15)

    def clean(value):
        return str(value or "").replace(account["password"], "[скрыто]")[:1800]

    def set_screen(key, text, choices=()):
        with lock:
            screen[key] = clean(text)
            buttons[key] = [clean(choice) for choice in choices if choice][:50]

    def strings(value, depth=0):
        if depth > 4:
            return []
        if isinstance(value, str):
            return [clean(value)] if value.strip() else []
        if isinstance(value, dict):
            result = []
            for key, item in list(value.items())[:30]:
                if str(key).lower() not in {"password", "pass", "token", "email", "secret", "auth"}:
                    result.extend(strings(item, depth + 1))
            return result[:20]
        if isinstance(value, list):
            return [text for item in value[:20] for text in strings(item, depth + 1)][:20]
        return []

    @emitter.on("onShowChat", sync=True)
    def on_chat(api, message):
        with lock:
            recent_text.append("Чат: " + clean(message))
            if re.search(r"прохождение\s+пролога\s+прекращено", quest_words(message)):
                quest["finished"] = True
                quest["response"] = None
                quest["exit_pending"] = None
                quest["state"] = "Сервер подтвердил отмену пролога"
                note(quest["state"])

    @emitter.on("OnGameText", sync=True)
    def on_game_text(api, style, duration, text):
        with lock:
            recent_text.append("GameText: " + clean(text))

    @emitter.on("onShowDialog", sync=True)
    def on_dialog(api, dialog_id, style, title, info, button1, button2):
        set_screen("Диалог", f"{title or ''}\n{info or ''}", (button1, button2))
        with lock:
            quest["response"] = None
            if quest["finished"]:
                return
            row = stop_quest_row(title, info, style, button1)
            recent_registration = quest["submitted_at"] is not None and time.monotonic() - quest["submitted_at"] <= 180
            if row is not None and (quest["uncle_seen"] or recent_registration):
                quest["response"] = ("list", row)
                quest["state"] = "Найден пункт «Прекратить прохождение»"
                note("Меню управления заданием: выбран пункт прекращения, не перезапуск")
                return
            if quest["sent_at"] is None or time.monotonic() - quest["sent_at"] > 30 or quest["state"] != "Команда /stopq отправлена":
                return
            context = f"{title or ''}\n{info or ''}"
            if not quest_confirm_context(context):
                return
            for index, label in ((1, button1), (0, button2)):
                if quest_exit_label(label) or quest_words(label) in ("да", "подтвердить", "согласен", "да, хочу", "да, выйти"):
                    quest["response"] = ("dialog", index)
                    break
            if quest["response"] is None and style in (2, 4, 5):
                rows = str(info or "").splitlines()
                if style == 5:
                    rows = rows[1:]
                for index, row in enumerate(rows):
                    if quest_exit_label(row.split("\t", 1)[0]):
                        quest["response"] = ("list", index)
                        break

    @emitter.on("OnShowTextDraw", sync=True)
    def on_textdraw(api, textdraw_id, info):
        with lock:
            textdraws[textdraw_id] = (clean(info.get("text")), bool(info.get("selectable")))

    @emitter.on("OnTextDrawSetString", sync=True)
    def on_textdraw_update(api, textdraw_id, text):
        with lock:
            if textdraw_id in textdraws:
                textdraws[textdraw_id] = (clean(text), textdraws[textdraw_id][1])

    @emitter.on("onHideTextDraw", sync=True)
    def on_textdraw_hide(api, textdraw_id):
        with lock:
            textdraws.pop(textdraw_id, None)

    @emitter.on("onNpcDialog", sync=True)
    def on_npc(api, name, text, model, choices):
        labels = [f"{item.get('text') or '(без названия)'} (ID {item.get('key')})"
                  for item in choices if isinstance(item, dict)]
        set_screen("NPC", f"{name}\n{text}", labels)
        with lock:
            if is_uncle_slava(name) or is_uncle_slava(text):
                quest["uncle_seen"] = True
                note("Распознан диалог Дяди Славы (интерфейс 63)")
                if quest["exit_count"] < 3 and not quest_confirm_context(f"{name}\n{text}"):
                    for item in choices:
                        if isinstance(item, dict) and type(item.get("key")) is int and quest_exit_label(item.get("text")):
                            quest["exit_pending"] = ("npc", item["key"], time.monotonic())
                            break
            quest["response"] = None
            if quest["sent_at"] is None or time.monotonic() - quest["sent_at"] > 30 or quest["state"] != "Команда /stopq отправлена":
                return
            context = f"{name}\n{text}"
            for item in choices:
                if not isinstance(item, dict) or type(item.get("key")) is not int:
                    continue
                label = item.get("text")
                if quest_confirm_context(context) and (quest_exit_label(label) or quest_words(label) in ("да", "подтвердить", "да, хочу")):
                    quest["response"] = ("npc", item["key"])
                    break

    @emitter.on("onDialogNPC", sync=True)
    def on_npc_line(api, duration, text, origin):
        set_screen("Реплика NPC", text)
        with lock:
            if is_uncle_slava(text):
                quest["uncle_seen"] = True
                note("Распознана реплика Дяди Славы (интерфейс 114)")
                if quest["exit_count"] < 3 and not quest_confirm_context(text):
                    quest["exit_pending"] = ("line", None, time.monotonic())

    @emitter.on("onNotification", sync=True)
    def on_notification(api, text, button, has_button):
        set_screen("Уведомление", text, (button,) if has_button else ())

    @emitter.on("onCallNotification", sync=True)
    def on_call_notification(api, header, text, button, notification_type):
        set_screen("Боковое уведомление", f"{header}\n{text}", (button,))

    @emitter.on("onQuestTask", sync=True)
    def on_quest(api, text):
        set_screen("Задание", text)
        with lock:
            if quest["registered"]:
                quest["seen"] = True
            if is_uncle_slava(text):
                quest["uncle_seen"] = True
                quest["quest_ui_at"] = time.monotonic()
                note("Распознано задание Дяди Славы (интерфейс 39)")

    @emitter.on("onReceiveJSON", sync=True)
    def on_ui(api, interface_id, data):
        if interface_id == InterfaceID.AUTH or not isinstance(data, dict):
            return
        names = {InterfaceID.NPC_DIALOG: "NPC", InterfaceID.DIALOG_NPC: "Реплика NPC",
                 InterfaceID.NOTIFICATION: "Уведомление", InterfaceID.CALL_NOTIFICATION: "Боковое уведомление",
                 InterfaceID.QUEST_TASK: "Задание", InterfaceID.CINEMATIC: "Катсцена",
                 InterfaceID.DIALOG_MENU: "Диалог"}
        with lock:
            if data.get("c") == 1 and data.get("o") != 1 and interface_id in names:
                pending = quest["exit_pending"]
                if pending is not None and ((pending[0] == "npc" and interface_id == InterfaceID.NPC_DIALOG) or (pending[0] == "line" and interface_id == InterfaceID.DIALOG_NPC)):
                    quest["exit_pending"] = None
                screen.pop(names[interface_id], None)
                buttons.pop(names[interface_id], None)
            if interface_id not in names or interface_id in (InterfaceID.CINEMATIC, InterfaceID.DIALOG_MENU):
                values = strings(data)
                if values:
                    unknown_ui.append(f"Интерфейс {interface_id}: " + " | ".join(values)[:1800])

    def note(message):
        events.append(message)

    @emitter.on("onReceiveJSON", key=InterfaceID.SPAWN_SELECT, sync=True)
    def on_spawn_menu(api, interface_id, data):
        nonlocal spawn_options
        if not isinstance(data, dict):
            return
        with lock:
            if data.get("c") == 1:
                spawn_options = None
                note("Меню спавна закрыто сервером")
            elif isinstance(data.get("m"), list):
                spawn_options = data["m"]
                note("Получено меню выбора спавна")

    @emitter.on("onSpawn", sync=True)
    def on_spawn(api):
        nonlocal spawn_queued, spawn_options
        with lock:
            spawn_queued = True
            spawn_options = None
            note("Движок отправил RPC_SPAWN и запустил синхронизацию")

    @emitter.on("OnSetPosition", sync=True)
    def on_position(api, x, y, z):
        nonlocal server_position
        with lock:
            server_position = [x, y, z]
            note("Сервер прислал координаты")

    @emitter.on("onRegistrationState", sync=True)
    def on_registration(api, state):
        with lock:
            note("Авторизация: " + str(state))
            if mode == "auto" and state == "registering":
                quest["registered"] = True
            if quest["registered"] and state == "submitted":
                quest["submitted_at"] = time.monotonic()
                quest["state"] = "Ожидается начало квеста"

    @emitter.on("onCinematic", sync=True)
    def on_cinematic(api, name):
        with lock:
            screen["Катсцена"] = clean(name) or "(без названия)"
            quest["cinematic_at"] = time.monotonic()
            quest["cinematic_count"] += 1
            note(f"Катсцена #{quest['cinematic_count']} получена; автоматический пропуск движком включён")

    @emitter.on("onSendJSON", sync=True)
    def on_send_ui(api, interface_id, data):
        if interface_id == InterfaceID.CINEMATIC and isinstance(data, dict) and data.get("t") == 1:
            with lock:
                note("Отправлен запрос пропуска катсцены (76)")

    @emitter.on("onDisconnect", sync=True)
    def on_disconnect(api):
        nonlocal spawn_options, spawn_queued, server_position, repeat
        with lock:
            repeat = None
            repeat_request.unlink(missing_ok=True)
            quest["response"] = None
            quest["exit_pending"] = None
            quest["uncle_seen"] = False
            quest["exit_count"] = 0
            quest["last_exit"] = 0.0
            quest["quest_ui_at"] = None
            quest["quest_ui_exit_at"] = None
            quest["cinematic_at"] = None
            quest["cinematic_count"] = 0
            quest["sent_at"] = None
            if quest["state"] == "Команда /stopq отправлена":
                quest["state"] = "Соединение прервано; отмена не подтверждена"
            spawn_options = None
            spawn_queued = False
            server_position = None
            screen.clear()
            buttons.clear()
            textdraws.clear()
            recent_text.clear()
            unknown_ui.clear()
            note("Соединение закрыто")

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def report(state):
        tmp = status.with_suffix(".tmp")
        with lock:
            details = {"state": state, "spawn_options": spawn_options,
                       "spawn_queued": spawn_queued, "position": server_position,
                       "events": list(events),
                       "build": BUILD,
                       "engine_error": engine_error,
                       "quest_cancel": quest["state"],
                       "repeat_active": repeat is not None,
                       "repeat_remaining": repeat["remaining"] if repeat else 0,
                       "screen_text": [f"{key}: {value}" for key, value in screen.items() if value]
                           + [f"TextDraw {key}: {value[0]}" for key, value in list(textdraws.items())[:100] if value[0]]
                           + list(recent_text) + list(unknown_ui),
                       "screen_buttons": [f"{key}: {label}" for key, labels in buttons.items() for label in labels]
                           + [f"TextDraw {key}: {value[0] or '(без названия)'}" for key, value in list(textdraws.items())[:100] if value[1]]
                           + [f"Спавн: {item}" for item in (spawn_options or [])[:50] if type(item) is int]}
        tmp.write_text(json.dumps(details, ensure_ascii=False))
        tmp.replace(status)

    bot = None
    phase = "configuration"
    engine_error = None
    try:
        report("connecting")
        gender = secrets.randbelow(2) if mode == "auto" else 0
        skin = secrets.choice(registration_skin_pool(gender)) if mode == "auto" else 78
        if mode == "auto":
            with lock:
                note(f"Выбран пол: {gender}; стартовый скин: {skin}")
        phase = "engine constructor"
        bot = Bot(
            account["ip"], account["port"], account["nick"],
            sync_scheduler=PlayerSyncScheduler(), fps=50,
            registration=RegistrationConfig(
                enabled=True, auto_login=(mode == "existing"), password=account["password"],
                gender=gender, skin=skin
            ),
            json_ui=JsonUIConfig(auto_close_cinematic=True),
        )
        original_handle = bot.session.registration.handle

        def handle_auth(packet):
            nonlocal auth_block
            if packet.get("interface_id") == InterfaceID.AUTH:
                payload = packet.get("json")
                if isinstance(payload, dict):
                    if mode == "existing" and (
                        (payload.get("o") == 1 and payload.get("r") == 0)
                        or (payload.get("t") == 3 and bot.session.registration.status()["pending"] == "login")
                    ):
                        auth_block = "registration_required"
                        return
                    if mode == "auto" and payload.get("o") == 1 and payload.get("r") == 1:
                        auth_block = "nickname_taken"
                        return
            if auth_block is None:
                original_handle(packet)

        bot.session.registration.handle = handle_auth
        phase = "connect"
        if not bot.connect():
            if not (bot.session.is_reconnecting() or bot.session.is_handshake_recovery_pending()):
                report("connection_failed")
                return 1
        phase = "game loop"
        while not stopping:
            if auth_block is not None:
                report(auth_block)
                return 1
            if bot.session.is_reconnecting():
                report("connecting")
            elif bot.api.is_connected():
                if request.exists():
                    try:
                        spawn_id = json.loads(request.read_text())["id"]
                    finally:
                        request.unlink(missing_ok=True)
                    with lock:
                        offered = spawn_options is not None and any(
                            type(item) is int and item == spawn_id for item in spawn_options
                        )
                    if offered:
                        sent = bot.api.select_spawn(spawn_id)
                        with lock:
                            note(f"Выбор спавна {spawn_id}: " + ("поставлен в очередь" if sent else "не отправлен"))
                    else:
                        with lock:
                            note("Выбор спавна отклонён: ID не подтверждён меню")
                state = bot.session.registration.status()["state"]
                now = time.monotonic()
                with lock:
                    pending = quest["exit_pending"]
                    exit_action = None
                    if pending is not None and now - pending[2] > 5:
                        quest["exit_pending"] = None
                    elif pending is not None and quest["exit_count"] < 3 and now - quest["last_exit"] >= 2 and state in ("submitted", "authenticated"):
                        exit_action = pending
                        quest["exit_pending"] = None
                        quest["exit_count"] += 1
                        quest["last_exit"] = now
                    # Wait until the intro skip was requested before handling the quest UI.
                    cinematic_ready = quest["cinematic_at"] is None or now - quest["cinematic_at"] >= 2
                    try_quest_exit = (not quest["finished"] and state in ("submitted", "authenticated")
                                      and quest["quest_ui_at"] is not None and quest["quest_ui_exit_at"] is None
                                      and quest["response"] is None and quest["sent_at"] is None
                                      and exit_action is None and cinematic_ready)
                    if try_quest_exit:
                        quest["quest_ui_exit_at"] = now
                        quest["state"] = "Запрошен выход из интерфейса задания"
                    ui_wait = quest["quest_ui_exit_at"] is not None and now - quest["quest_ui_exit_at"] < 6
                    should_cancel = (not quest["finished"] and quest["sent_at"] is None and state in ("submitted", "authenticated")
                                     and not try_quest_exit and not ui_wait and cinematic_ready
                                     and quest["response"] is None
                                     and quest["state"] != "Ответ на диалог отправлен"
                                     and exit_action is None and now - quest["last_exit"] >= 2
                                     and (quest["uncle_seen"] or (mode == "auto" and quest["submitted_at"] is not None
                                     and (quest["seen"] or spawn_queued or now - quest["submitted_at"] >= 12))))
                    if should_cancel:
                        quest["sent_at"] = now
                        quest["state"] = "Команда /stopq отправлена"
                    response = quest["response"]
                    quest["response"] = None
                    if response is None and quest["sent_at"] is not None and now - quest["sent_at"] > 30 and quest["state"] == "Команда /stopq отправлена":
                        quest["state"] = "Диалог подтверждения не распознан"
                        response = None
                if try_quest_exit:
                    # Generic interface close is supported by the engine; exact quest icon packet is not documented.
                    sent = bot.api.close_interface(InterfaceID.QUEST_TASK)
                    with lock:
                        note("Запрос закрытия интерфейса 39: " + ("в очереди" if sent else "не отправлен"))
                if exit_action is not None:
                    kind, value, _ = exit_action
                    try:
                        if kind == "npc":
                            bot.api.send_npc_dialog_response(value)
                            sent = True
                        else:
                            sent = bot.api.close_npc_dialog()
                    except (ValueError, TypeError):
                        sent = False
                    with lock:
                        note("Выход из диалога Дяди Славы: " + ("запрос отправлен" if sent else "не отправлен"))
                if should_cancel:
                    bot.api.sendchat("/stopq")
                    with lock:
                        note("Отправлена команда /stopq")
                if response is not None:
                    kind, value = response
                    try:
                        if kind == "npc":
                            bot.api.send_npc_dialog_response(value)
                            sent = True
                        elif kind == "list":
                            sent = bot.api.SendDialogResponse(r=1, l=value)
                        else:
                            sent = bot.api.SendDialogResponse(r=value)
                    except (ValueError, TypeError):
                        sent = False
                    with lock:
                        quest["state"] = "Ответ на диалог отправлен" if sent else "Не удалось ответить на диалог"
                        note("Отмена квеста: " + quest["state"])
                claimed = repeat_request.with_suffix(".processing")
                if repeat_request.exists():
                    try:
                        repeat_request.replace(claimed)
                        payload = json.loads(claimed.read_text())
                    except (OSError, ValueError):
                        payload = {}
                    with lock:
                        if isinstance(payload, dict) and payload.get("stop") is True:
                            repeat = None
                            note("Периодическая отправка остановлена")
                        elif (isinstance(payload, dict) and repeat is None and state in ("authenticated", "submitted")
                              and spawn_queued and valid_repeat_text(payload.get("text"))
                              and type(payload.get("interval")) is int and 15 <= payload["interval"] <= 3600
                              and type(payload.get("count")) is int and 1 <= payload["count"] <= 999999999):
                            repeat = {"text": payload["text"], "interval": payload["interval"],
                                      "remaining": payload["count"], "next": now + payload["interval"]}
                            note("Периодическая отправка запланирована")
                outgoing = None
                with lock:
                    if repeat is not None:
                        if state not in ("authenticated", "submitted") or not spawn_queued:
                            repeat = None
                        elif now >= repeat["next"] and not repeat_request.exists():
                            outgoing = repeat["text"]
                            repeat["remaining"] -= 1
                            repeat["next"] = now + repeat["interval"]
                            if repeat["remaining"] <= 0:
                                repeat = None
                if outgoing is not None and bot.api.is_connected():
                    bot.api.sendchat(outgoing)
                report(state)
                claimed.unlink(missing_ok=True)
            elif bot.session.is_handshake_recovery_pending():
                report("connecting")
            else:
                report("disconnected")
                return 1
            time.sleep(1)
        report("stopped")
        return 0
    except Exception as exc:
        # Keep passwords, tokens and raw exception text out of Telegram logs.
        trace = exc.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        location = ""
        if trace is not None:
            frame = trace.tb_frame
            location = f" ({Path(frame.f_code.co_filename).name}:{trace.tb_lineno}, {frame.f_code.co_name})"
        engine_error = f"{type(exc).__name__}{location}; этап: {phase}"
        with lock:
            note(f"Ошибка движка: {engine_error}")
        report("error")
        return 1
    finally:
        if bot is not None:
            bot.close()


if __name__ == "__main__":
    profile = Path(sys.argv[1])
    try:
        exit_code = worker(profile, sys.argv[2])
    except Exception as exc:
        # Capture failures before the worker's own status reporting starts.
        trace = exc.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        location = ""
        if trace is not None:
            frame = trace.tb_frame
            location = f" ({Path(frame.f_code.co_filename).name}:{trace.tb_lineno}, {frame.f_code.co_name})"
        error = f"{type(exc).__name__}{location}; этап: initialization/cleanup"
        status = profile.with_name("status.json")
        tmp = status.with_suffix(".tmp")
        tmp.write_text(json.dumps({"state": "error", "build": BUILD, "engine_error": error,
                                   "events": ["Ошибка движка: " + error]}, ensure_ascii=False))
        tmp.replace(status)
        exit_code = 1
    sys.exit(exit_code)
