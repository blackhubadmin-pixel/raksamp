"""Run one pinned PyRakBR client as an independent child process."""
import json
import os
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
    from logic.events import emitter
    from samp.interfaces import InterfaceID
    from samp.sync import PlayerSyncScheduler

    account = json.loads(profile.read_text())
    status = profile.with_name("status.json")
    stopping = False
    request = status.with_name("spawn_request.json")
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

    @emitter.on("OnGameText", sync=True)
    def on_game_text(api, style, duration, text):
        with lock:
            recent_text.append("GameText: " + clean(text))

    @emitter.on("onShowDialog", sync=True)
    def on_dialog(api, dialog_id, style, title, info, button1, button2):
        set_screen("Диалог", f"{title or ''}\n{info or ''}", (button1, button2))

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

    @emitter.on("onDialogNPC", sync=True)
    def on_npc_line(api, duration, text, origin):
        set_screen("Реплика NPC", text)

    @emitter.on("onNotification", sync=True)
    def on_notification(api, text, button, has_button):
        set_screen("Уведомление", text, (button,) if has_button else ())

    @emitter.on("onCallNotification", sync=True)
    def on_call_notification(api, header, text, button, notification_type):
        set_screen("Боковое уведомление", f"{header}\n{text}", (button,))

    @emitter.on("onQuestTask", sync=True)
    def on_quest(api, text):
        set_screen("Задание", text)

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

    @emitter.on("onCinematic", sync=True)
    def on_cinematic(api, name):
        with lock:
            screen["Катсцена"] = clean(name) or "(без названия)"
            note("Получена катсцена")

    @emitter.on("onDisconnect", sync=True)
    def on_disconnect(api):
        nonlocal spawn_options, spawn_queued, server_position
        with lock:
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
                       "screen_text": [f"{key}: {value}" for key, value in screen.items() if value]
                           + [f"TextDraw {key}: {value[0]}" for key, value in list(textdraws.items())[:100] if value[0]]
                           + list(recent_text) + list(unknown_ui),
                       "screen_buttons": [f"{key}: {label}" for key, labels in buttons.items() for label in labels]
                           + [f"TextDraw {key}: {value[0] or '(без названия)'}" for key, value in list(textdraws.items())[:100] if value[1]]
                           + [f"Спавн: {item}" for item in (spawn_options or [])[:50] if type(item) is int]}
        tmp.write_text(json.dumps(details, ensure_ascii=False))
        tmp.replace(status)

    bot = None
    try:
        report("connecting")
        bot = Bot(
            account["ip"], account["port"], account["nick"],
            sync_scheduler=PlayerSyncScheduler(), fps=50,
            registration=RegistrationConfig(
                enabled=True, auto_login=(mode == "existing"), password=account["password"]
            ),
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
        if not bot.connect():
            if not (bot.session.is_reconnecting() or bot.session.is_handshake_recovery_pending()):
                report("connection_failed")
                return 1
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
                report(bot.session.registration.status()["state"])
            elif bot.session.is_handshake_recovery_pending():
                report("connecting")
            else:
                report("disconnected")
                return 1
            time.sleep(1)
        report("stopped")
        return 0
    except Exception:
        report("error")
        return 1
    finally:
        if bot is not None:
            bot.close()


if __name__ == "__main__":
    sys.exit(worker(Path(sys.argv[1]), sys.argv[2]))
