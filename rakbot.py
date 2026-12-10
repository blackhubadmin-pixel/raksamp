"""Run one pinned PyRakBR client as an independent child process."""
import json
import fcntl
import math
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

CLIENT_VERSIONS = (1547, 1626, 1630)
CBT2_CLIENT_VERSION = 1630
DEFAULT_CLIENT_VERSION = 1547

REPEAT_MIN = 15
REPEAT_MAX = 3600
REPEAT_COUNT_MAX = 100


def valid_repeat_text(value):
    if not isinstance(value, str) or not 1 <= len(value.encode("utf-8")) <= 240 or not all(ch.isprintable() for ch in value):
        return False
    value = value.strip()
    if value.startswith("/"):
        return bool(re.fullmatch(r"/v +\S.*", value))
    return bool(value)


def claim_repeat_slot():
    """Limit aggregate periodic traffic across all local workers."""
    try:
        with (DATA / "repeat_rate.lock").open("a+", encoding="ascii") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            file.seek(0)
            raw = file.read().strip()
            last = float(raw) if raw else None
            now = time.monotonic()
            if last is not None and 0 <= now - last < REPEAT_MIN:
                return False
            file.seek(0)
            file.truncate()
            file.write(str(now))
            file.flush()
            return True
    except (OSError, ValueError):
        return False


def process_identity(pid):
    try:
        # /proc stat field 22 is the process start time; comm may contain spaces.
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] in ("Z", "X"):
            return None
        return fields[19]
    except (OSError, ValueError, IndexError):
        return None


class RecoveredProcess:
    def __init__(self, pid, identity):
        self.pid = pid
        self.identity = identity
        self.returncode = None

    def poll(self):
        if self.returncode is None and process_identity(self.pid) != self.identity:
            self.returncode = "неизвестен"
        return self.returncode

    def _signal(self, sig):
        if self.poll() is not None:
            return
        try:
            if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
                fd = os.pidfd_open(self.pid)
                try:
                    if process_identity(self.pid) == self.identity:
                        signal.pidfd_send_signal(fd, sig)
                finally:
                    os.close(fd)
            elif process_identity(self.pid) == self.identity:
                os.kill(self.pid, sig)
        except ProcessLookupError:
            pass

    def terminate(self):
        self._signal(signal.SIGTERM)

    def kill(self):
        self._signal(signal.SIGKILL)

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("rakbot", timeout)
            time.sleep(0.1)
        return self.returncode


def recover_workers():
    """Find only live workers belonging to this project, never create accounts."""
    entries = []
    profiles = (DATA / "profiles").resolve()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        pid = int(proc.name)
        identity = process_identity(pid)
        if identity is None:
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            args = (proc / "cmdline").read_bytes().split(b"\0")
            if len(args) < 5 or os.fsdecode(args[1]) != str(Path(__file__).resolve()):
                continue
            profile = Path(os.fsdecode(args[2])).resolve()
            if profile.name != "account.json" or profile.parent.parent != profiles or args[3] not in (b"auto", b"existing"):
                continue
            account = json.loads(profile.read_text())
            nick, ip, port = account["nick"], account["ip"], account["port"]
            if process_identity(pid) != identity:
                continue
            number = int(args[4]) if len(args) >= 6 and args[4].isdigit() else 0
            entries.append((number, {"process": RecoveredProcess(pid, identity),
                                     "status": profile.with_name("status.json"), "nick": nick,
                                     "endpoint": f"{ip}:{port}", "recovered": True}))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    restored = {}
    for number, entry in sorted(entries, key=lambda item: (item[0] == 0, item[0], item[1]["process"].pid)):
        if number < 1 or number in restored:
            number = next(i for i in range(1, len(entries) + 1) if i not in restored)
        restored[number] = entry
    return restored


def write_json_atomic(path, payload):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(path)


def repeat_status(status):
    try:
        value = json.loads(status.with_name("repeat_state.json").read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def repeat_busy(status):
    path = status.with_name("repeat_request.json")
    return path.exists() or path.with_suffix(".processing").exists() or bool(repeat_status(status).get("active"))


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


def launch(ip, port, nick, mode, password=None, number=0, client_version=DEFAULT_CLIENT_VERSION):
    if client_version not in CLIENT_VERSIONS:
        raise ValueError("Unsupported client version")
    if client_version == CBT2_CLIENT_VERSION and mode != "existing":
        raise ValueError("CBT2 requires an existing authorized test account")
    engine = prepare_engine()
    profile = get_profile(ip, port, nick, password)
    status = profile.with_name("status.json")
    status.unlink(missing_ok=True)
    status.with_name("state.json").unlink(missing_ok=True)
    status.with_name("spawn_request.json").unlink(missing_ok=True)
    status.with_name("control_request.json").unlink(missing_ok=True)
    for name in ("repeat_request.json", "repeat_request.processing", "repeat_state.json"):
        status.with_name(name).unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in {"BOT_TOKEN", "BOT_OWNER_ID"} and not k.startswith("CLUSTER_")}
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), str(profile), mode, str(number), str(client_version)],
        cwd=engine, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    return process, status


def is_tutorial_confirmation(dialog):
    if not isinstance(dialog, dict) or dialog.get("dialog_id") in (None, -1, 65535):
        return False

    def normalize(value):
        return " ".join(re.sub(r"\{[0-9A-Fa-f]{6,8}\}", "", str(value or "")).casefold().split())

    return (
        normalize(dialog.get("dialog_title")) == "прекратить обучение?"
        and normalize(dialog.get("dialog_button1")) == "прекратить"
        and normalize(dialog.get("dialog_button2")) == "вернуться в обучение"
        and "прекратить обучение" in normalize(dialog.get("dialog_info"))
    )


def worker(profile, mode, client_version=DEFAULT_CLIENT_VERSION):
    sys.path.insert(0, str(ENGINE))
    from bot import Bot
    from core import logger
    from logic.json_ui import JsonUIConfig
    from logic.registration import RegistrationConfig
    from logic.events import emitter
    from samp.interfaces import InterfaceID
    from samp.constants import PacketID
    from samp.sync import PlayerSyncScheduler
    from samp.packets import RPC_BUILDERS

    # Candidate build field inferred from the pinned engine's client-join header.
    # Preserve the rest of the original packet and keep its authorization unchanged.
    if client_version not in CLIENT_VERSIONS:
        raise ValueError("Unsupported client version")
    if client_version == CBT2_CLIENT_VERSION and mode != "existing":
        raise ValueError("CBT2 requires an existing authorized test account")

    def configure_client_version():
        rpc_id, original = RPC_BUILDERS["client_join"]
        expected = bytes.fromhex("874A8B6B020B06000000")
        def payload(nickname, server_challenge=None):
            data, bit_length = original(nickname, server_challenge)
            if not data.startswith(expected):
                raise ValueError("Unexpected client-join header")
            return data[:5] + client_version.to_bytes(4, "little") + data[9:], bit_length
        if client_version != DEFAULT_CLIENT_VERSION:
            RPC_BUILDERS["client_join"] = (rpc_id, payload)

    # Console output is discarded by the parent; keep structured diagnostics instead.
    logger.configure(info=False, debug=False, packet=False, event=False,
                     chat=False, dialog=False, gametext=False)

    class HeadlessBot(Bot):
        def _start_window_title_updater(self):
            pass

    account = json.loads(profile.read_text())
    status = profile.with_name("status.json")
    stopping = False
    request = status.with_name("spawn_request.json")
    control_request = status.with_name("control_request.json")
    repeat_request = status.with_name("repeat_request.json")
    repeat_file = status.with_name("repeat_state.json")
    repeat = None
    promo = None
    promo_next_index = 0
    promo_auto_started = False
    cuffsoff_sent = False
    tutorial_finished = False
    events = deque(maxlen=12)
    lock = Lock()
    spawn_options = None
    spawn_queued = False
    server_position = None
    auth_block = None
    network_failure = None
    last_failure = None
    connection_stage = "initialization"
    disconnect_reason = None
    screen = {}
    buttons = {}
    textdraws = {}
    recent_text = deque(maxlen=30)
    unknown_ui = deque(maxlen=15)
    interface_events = deque(maxlen=20)
    tutorial_seen = False
    tutorial_quest_active = False
    tutorial_skip_attempted = False
    tutorial_skip_error = False
    tutorial_confirmation_attempted = False
    tutorial_confirmation_sent = False
    npc_keys = set()
    frozen = None
    checkpoint = None
    inventory = None
    players_view = None
    control_result = None
    character = None

    def clean(value):
        text = str(value or "")
        password = account.get("password")
        return (text.replace(password, "[скрыто]") if password else text)[:1800]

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

    def observe_tutorial_end(text):
        nonlocal tutorial_finished, tutorial_quest_active
        normalized = " ".join(re.sub(r"\{[0-9A-Fa-f]{6,8}\}", "", str(text or "")).casefold().split())
        if "прохождение пролога прекращено" not in normalized:
            return
        with lock:
            if tutorial_skip_attempted and not tutorial_finished:
                tutorial_finished = True
                tutorial_quest_active = False
                note("Пролог: сервер подтвердил прекращение")

    @emitter.on("onShowChat", sync=True)
    def on_chat(api, message):
        observe_tutorial_end(message)
        with lock:
            recent_text.append("Чат: " + clean(message))

    @emitter.on("OnGameText", sync=True)
    def on_game_text(api, style, duration, text):
        observe_tutorial_end(text)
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
        with lock:
            npc_keys.clear()
            npc_keys.update(item["key"] for item in choices if isinstance(item, dict) and type(item.get("key")) is int)

    @emitter.on("onDialogNPC", sync=True)
    def on_npc_line(api, duration, text, origin):
        set_screen("Реплика NPC", text)

    @emitter.on("onNotification", sync=True)
    def on_notification(api, text, button, has_button):
        observe_tutorial_end(text)
        set_screen("Уведомление", text, (button,) if has_button else ())

    @emitter.on("onCallNotification", sync=True)
    def on_call_notification(api, header, text, button, notification_type):
        observe_tutorial_end(f"{header or ''} {text or ''}")
        set_screen("Боковое уведомление", f"{header}\n{text}", (button,))

    @emitter.on("OnFreeze", sync=True)
    def on_freeze(api, value):
        nonlocal frozen
        with lock:
            frozen = bool(value)

    @emitter.on("OnSetCheckpoint", sync=True)
    def on_checkpoint(api, x, y, z, radius):
        nonlocal checkpoint
        with lock:
            checkpoint = [x, y, z, radius]

    @emitter.on("OnDisableCheckpoint", sync=True)
    def on_checkpoint_off(api):
        nonlocal checkpoint
        with lock:
            checkpoint = None

    @emitter.on("OnOpenInventory", sync=True)
    def on_inventory(api, items, skin):
        nonlocal inventory
        with lock:
            inventory = clean(json.dumps(items, ensure_ascii=False))

    @emitter.on("OnCoordMoveEnd", sync=True)
    def on_move_end(api, movement, state):
        with lock:
            note("Движение завершено: " + clean(state))

    @emitter.on("onQuestTask", sync=True)
    def on_quest(api, text):
        nonlocal tutorial_seen, tutorial_quest_active
        observe_tutorial_end(text)
        set_screen("Задание", text)
        with lock:
            tutorial_quest_active = " ".join(str(text).casefold().split()) == "подойти к дяде славе"
            if tutorial_quest_active:
                tutorial_seen = True

    def safe_interface_value(value, depth=0):
        if depth > 12:
            return "[ограничение вложенности]"
        if isinstance(value, dict):
            return {
                str(key).replace(account["password"], "[скрыто]"): (
                    "[скрыто]" if str(key).casefold() in
                    {"password", "pass", "token", "email", "secret", "auth", "authorization", "pwd", "p"}
                    else safe_interface_value(item, depth + 1)
                )
                for key, item in list(value.items())[:100]
            }
        if isinstance(value, list):
            return [safe_interface_value(item, depth + 1) for item in value[:100]]
        if isinstance(value, str):
            return value.replace(account["password"], "[скрыто]")[:1800]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if str(value) == account["password"]:
                return "[скрыто]"
        return value

    @emitter.on("onReceiveJSON", sync=True)
    def on_ui(api, interface_id, data):
        nonlocal tutorial_quest_active
        if interface_id == InterfaceID.AUTH or not isinstance(data, dict):
            return
        if interface_id in (InterfaceID.NOTIFICATION, InterfaceID.CALL_NOTIFICATION, InterfaceID.QUEST_TASK):
            for value in strings(data):
                observe_tutorial_end(value)
        names = {InterfaceID.NPC_DIALOG: "NPC", InterfaceID.DIALOG_NPC: "Реплика NPC",
                 InterfaceID.NOTIFICATION: "Уведомление", InterfaceID.CALL_NOTIFICATION: "Боковое уведомление",
                 InterfaceID.QUEST_TASK: "Задание", InterfaceID.CINEMATIC: "Катсцена",
                 InterfaceID.DIALOG_MENU: "Диалог"}
        with lock:
            if interface_id in (InterfaceID.QUEST_TASK, InterfaceID.CINEMATIC,
                                InterfaceID.DIALOG_MENU, InterfaceID.NPC_DIALOG,
                                InterfaceID.DIALOG_NPC):
                payload = json.dumps(safe_interface_value(data), ensure_ascii=False, separators=(",", ":"))
                if len(payload) > 2400:
                    payload = payload[:2400] + " … [сокращено]"
                event = {"id": interface_id, "name": names[interface_id], "json": payload}
                if not interface_events or any(interface_events[-1][key] != value for key, value in event.items()):
                    event["time"] = time.strftime("%H:%M:%S", time.gmtime())
                    interface_events.append(event)
            if data.get("c") == 1 and data.get("o") != 1 and interface_id in names:
                if interface_id == InterfaceID.QUEST_TASK:
                    tutorial_quest_active = False
                if interface_id == InterfaceID.NPC_DIALOG:
                    npc_keys.clear()
                screen.pop(names[interface_id], None)
                buttons.pop(names[interface_id], None)
            if interface_id not in names or interface_id in (InterfaceID.CINEMATIC, InterfaceID.DIALOG_MENU):
                values = strings(data)
                if values:
                    unknown_ui.append(f"Интерфейс {interface_id}: " + " | ".join(values)[:1800])

    def note(message):
        events.append(message)

    def record_failure(code, stage, reason):
        nonlocal network_failure, last_failure
        with lock:
            network_failure = code
            last_failure = {"code": code, "stage": clean(stage), "reason": clean(reason)}
            note(f"{code}: {last_failure['stage']} — {last_failure['reason']}")

    @emitter.on("onHandshakeFailed", sync=True)
    def on_handshake_failed(api, stage, reason, ip, port):
        if stage == "transport":
            code = "transport_error"
        elif stage == "invalid_password":
            code = "connection_rejected"
        elif str(reason).lower().startswith("no "):
            code = "handshake_timeout"
        else:
            code = "connection_failed"
        record_failure(code, stage, reason)

    @emitter.on("onKick", sync=True)
    def on_kick(api, reason_code):
        reasons = {1: "Несовместимая версия", 2: "Ник уже подключён",
                   3: "Несовместимая версия мода", 4: "Нет свободных слотов"}
        record_failure("connection_rejected", "CONNECTION_REJECTED",
                       f"{reason_code}: {reasons.get(reason_code, 'Неизвестный код отказа')}")

    @emitter.on("onServerTimeout", sync=True)
    def on_server_timeout(api, elapsed, timeout):
        record_failure("server_timeout", "receive", f"Нет пакетов {elapsed:.1f} с (лимит {timeout:.1f} с)")

    @emitter.on("onRequestConnect", sync=True)
    def on_request_connect(api):
        nonlocal connection_stage, disconnect_reason
        with lock:
            disconnect_reason = None
            connection_stage = "handshake"
            note("Запрошено сетевое соединение")

    @emitter.on("onconnect", sync=True)
    def on_connected(api):
        nonlocal network_failure, connection_stage
        with lock:
            network_failure = None
            connection_stage = "INIT_GAME"
            note("INIT_GAME получен: сетевое соединение установлено")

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
        nonlocal connection_stage
        with lock:
            connection_stage = "registration:" + str(state)
            note("Авторизация: " + str(state))

    @emitter.on("onCinematic", sync=True)
    def on_cinematic(api, name):
        nonlocal tutorial_seen
        with lock:
            if str(name).casefold().startswith("cin_ftue"):
                tutorial_seen = True
            screen["Катсцена"] = clean(name) or "(без названия)"
            note("Получена катсцена")

    @emitter.on("onReceivePacket", key=PacketID.DISCONNECTION_NOTIFICATION, sync=True)
    def on_disconnect_packet(api, packet_id, body):
        nonlocal disconnect_reason
        # The engine's generic disconnect callback drops the packet's reason.
        raw = bytes(body or b"")
        decoded = raw.decode("utf-8", errors="replace").strip("\x00 \r\n\t")
        decoded = "".join(ch for ch in decoded if ch.isprintable())
        with lock:
            disconnect_reason = (clean(decoded[:240]) if decoded else
                                 f"Текст причины отсутствует ({len(raw)} байт)")
    
    @emitter.on("disconnect", sync=True)
    def on_disconnect(api):
        nonlocal spawn_options, spawn_queued, server_position, network_failure, last_failure
        nonlocal tutorial_seen, tutorial_quest_active, tutorial_skip_attempted, tutorial_skip_error
        nonlocal tutorial_confirmation_attempted, tutorial_confirmation_sent, tutorial_finished, cuffsoff_sent
        nonlocal frozen, checkpoint, inventory, character, control_result, players_view
        with lock:
            frozen = checkpoint = inventory = character = control_result = players_view = None
            npc_keys.clear()
            tutorial_seen = False
            tutorial_quest_active = False
            tutorial_skip_attempted = False
            tutorial_skip_error = False
            tutorial_confirmation_attempted = False
            tutorial_confirmation_sent = False
            tutorial_finished = False
            cuffsoff_sent = False
            if network_failure is None:
                network_failure = "disconnected"
                stage = connection_stage
                if stage in ("initialization", "handshake"):
                    handshake = getattr(api.session, "_handshake_stage", None)
                    if handshake in ("open_connection_reply", "auth_key", "connection_request_accepted", "init_game"):
                        stage = "handshake:" + handshake
                last_failure = {"code": "disconnected", "stage": stage,
                                "reason": disconnect_reason or "Движок сообщил об отключении; причина сервера не получена"}
                note("Отключение на этапе " + stage + ": " + last_failure["reason"])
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

    def execute_control(api, auth_state):
        nonlocal control_result, players_view, promo, promo_auto_started
        if not control_request.exists():
            return
        try:
            job = json.loads(control_request.read_text())
        except (OSError, ValueError):
            return
        finally:
            control_request.unlink(missing_ok=True)
        try:
            if time.time() - job["time"] > 15:
                raise ValueError("Запрос устарел")
            if auth_state not in ("authenticated", "submitted"):
                raise ValueError("Авторизация ещё не завершена")
            action = job["action"]
            value = job.get("value")
            if action == "promo":
                if promo is not None:
                    raise ValueError("Промокоды уже выполняются")
                if promo_next_index >= 2:
                    raise ValueError("Оба кода уже отправлены в этом процессе; проверьте ответ сервера")
                if (mode == "auto" or tutorial_seen) and not tutorial_finished:
                    raise ValueError("Ожидается подтверждение прекращения пролога")
                if not spawn_queued or repeat is not None:
                    raise ValueError("Дождитесь спавна и остановите периодическую отправку")
                promo_auto_started = True
                promo = {"index": promo_next_index, "stage": "open", "deadline": time.monotonic() + 20}
                result = "Запущена последовательность промокодов"
            elif promo is not None:
                raise ValueError("Сначала дождитесь окончания промокодов")
            elif action == "chat":
                if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > 240:
                    raise ValueError("Некорректный текст")
                manual_sendchat(value)
                result = "Сообщение передано движку"
            elif action == "walk":
                if not isinstance(value, list) or len(value) != 3 or not all(type(v) in (float, int) and math.isfinite(v) for v in value):
                    raise ValueError("Некорректные координаты")
                with lock:
                    blocked = frozen
                if blocked is True:
                    raise ValueError("Сервер заблокировал управление")
                if api.getbotsyncstate() != "onfoot":
                    raise ValueError("Персонаж не пешком")
                movement_id = api.MoveToCoord(*value, mode="walk", stop_on_dialog=True)
                result = f"Движение запущено: ID {movement_id}"
            elif action == "halt":
                result = "Движение остановлено" if api.StopMoveToCoord() else "Нет активного движения"
            elif action == "players":
                names = api.getallplayers()
                nearby = api.getplayers()
                with lock:
                    players_view = clean(f"Известно игроков: {len(names)}. В зоне стрима: {len(nearby)}.\n"
                                         + "\n".join(f"{pid}: {player.name}" for pid, player in list(nearby.items())[:30]))
                result = "Список игроков обновлён"
            elif action == "inventory":
                if not api.open_inventory():
                    raise ValueError("Инвентарь не запрошен")
                result = "Инвентарь запрошен; обновите просмотр"
            elif action == "npc":
                with lock:
                    offered = type(value) is int and value in npc_keys
                if not offered:
                    raise ValueError("NPC не предлагает эту кнопку")
                api.send_npc_dialog_response(value)
                result = "Ответ NPC передан движку"
            elif action == "textdraw":
                with lock:
                    offered = type(value) is int and value in textdraws and textdraws[value][1]
                if not offered:
                    raise ValueError("TextDraw не доступен для выбора")
                api.sendClickTextdraw(value)
                result = "Нажатие передано движку"
            elif action == "dialog":
                dialog = api.GetDialog()
                if not dialog or dialog.get("dialog_id") in (None, -1, 65535) or dialog.get("dialog_id") != job.get("dialog_id") or dialog.get("updated_at") != job.get("dialog_updated"):
                    raise ValueError("Диалог изменился или закрыт")
                style = dialog.get("dialog_style")
                if value == -1:
                    sent = api.SendDialogResponse(r=0, i="")
                elif style in (2, 4, 5) and type(value) is int and value >= 0:
                    sent = api.SendDialogResponse(r=1, l=value)
                elif style == 0 and value == 0:
                    sent = api.SendDialogResponse(r=1, i="")
                else:
                    raise ValueError("Этот тип ответа не поддержан")
                result = "Ответ диалогу передан движку" if sent else "Ответ не отправлен"
            else:
                raise ValueError("Неизвестное действие")
        except Exception as exc:
            result = "Действие не выполнено: " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        with lock:
            control_result = clean(result)
            note(control_result)

    def execute_promo(api, auth_state):
        nonlocal promo, control_result, promo_next_index
        if promo is None:
            return

        def finish(message):
            nonlocal promo, control_result
            promo = None
            with lock:
                control_result = message
                note(message)

        def normalize(value):
            return " ".join(re.sub(r"\{[0-9A-Fa-f]{6,8}\}", "", str(value or "")).casefold().split())

        def advance(stage):
            promo.update(stage=stage, deadline=time.monotonic() + 20)

        try:
            if auth_state not in ("authenticated", "submitted") or not spawn_queued:
                finish("Промокоды: соединение или спавн потерян")
                return
            now = time.monotonic()
            if now > promo["deadline"]:
                finish("Промокоды: тайм-аут этапа " + promo["stage"] + "; проверьте диалоги")
                return
            codes = ("lux#promo", "testik")
            dialog = api.GetDialog() or {}
            key = (dialog.get("dialog_id"), dialog.get("updated_at"))
            active = key[0] not in (None, -1, 65535)
            stage = promo["stage"]
            if stage == "open":
                # GetDialog caches the last dialog even after a response.
                # Only react to a new dialog after sending /promo.
                promo["previous"] = key
                manual_sendchat("/promo")
                with lock:
                    note("Промокоды: /promo передана движку")
                advance("menu")
                return
            fresh = active and key != promo.get("previous")
            if stage == "result":
                if now < promo["not_before"]:
                    return
                if fresh:
                    title = normalize(dialog.get("dialog_title"))
                    info = normalize(dialog.get("dialog_info"))
                    if dialog.get("dialog_style") == 0 and ("промокод" in title + " " + info):
                        if normalize(dialog.get("dialog_button1")) not in ("ок", "ok", "закрыть", "понятно", "далее", "принять", "хорошо"):
                            finish("Промокоды: неизвестная кнопка результата; проверьте диалог")
                            return
                        if not api.SendDialogResponse(r=1, i=""):
                            finish("Промокоды: не удалось закрыть результат")
                            return
                        promo["previous"] = key
                    else:
                        finish("Промокоды: неожиданный диалог после ввода; проверьте результат")
                        return
                promo["index"] = promo_next_index
                if promo["index"] == len(codes):
                    finish("Промокоды lux#promo и testik отправлены; активацию проверьте в чате")
                else:
                    advance("open")
                return
            if not fresh:
                return
            style = dialog.get("dialog_style")
            title = normalize(dialog.get("dialog_title"))
            info = normalize(dialog.get("dialog_info"))
            if stage == "menu" and style == 1 and "промокод" in title + " " + info:
                # The server may show the input directly for the first activation.
                stage = "input"
            if stage == "menu":
                if style in (2, 4, 5):
                    rows = str(dialog.get("dialog_info") or "").split("\n")
                    if style == 5:
                        rows = rows[1:]
                    matches = [i for i, row in enumerate(rows)
                               if re.fullmatch(r"(?:#?\d+[.)]?\s+)?активировать промокод", normalize(row.split("\t")[0]))]
                    if len(matches) != 1:
                        finish("Промокоды: пункт «Активировать промокод» не найден однозначно")
                        return
                    sent = api.SendDialogResponse(r=1, l=matches[0])
                elif style == 0 and normalize(dialog.get("dialog_button1")) == "активировать промокод":
                    sent = api.SendDialogResponse(r=1, i="")
                else:
                    finish("Промокоды: неизвестный формат меню")
                    return
                if not sent:
                    finish("Промокоды: выбор меню не отправлен")
                    return
                promo["previous"] = key
                advance("input")
            elif stage == "input":
                if style != 1 or "промокод" not in title + " " + info:
                    finish("Промокоды: ожидаемое поле ввода не найдено")
                    return
                if not api.SendDialogResponse(r=1, i=codes[promo["index"]]):
                    finish("Промокоды: код не отправлен")
                    return
                promo_next_index = promo["index"] + 1
                with lock:
                    note("Промокоды: код " + codes[promo["index"]] + " отправлен; ожидается ответ")
                promo["previous"] = key
                promo["not_before"] = now + 6
                advance("result")
        except Exception as exc:
            finish("Промокоды: ошибка " + type(exc).__name__)

    def publish_repeat():
        write_json_atomic(repeat_file, {"supported": True, "group_supported": True, "active": repeat is not None,
                                        "remaining": repeat["remaining"] if repeat else 0})

    def clear_repeat():
        nonlocal repeat
        repeat = None
        publish_repeat()

    def execute_repeat(api, auth_state):
        nonlocal repeat
        now = time.monotonic()
        claimed = repeat_request.with_suffix(".processing")
        if repeat_request.exists():
            try:
                repeat_request.replace(claimed)
                job = json.loads(claimed.read_text())
                if isinstance(job, dict) and job.get("stop") is True:
                    repeat = None
                    with lock:
                        note("Периодическая отправка остановлена")
                elif (repeat is None and isinstance(job, dict) and auth_state in ("authenticated", "submitted")
                      and spawn_queued and promo is None and valid_repeat_text(job.get("text"))
                      and type(job.get("interval")) is int and REPEAT_MIN <= job["interval"] <= REPEAT_MAX
                      and type(job.get("initial_delay", job["interval"])) is int
                      and REPEAT_MIN <= job.get("initial_delay", job["interval"]) <= job["interval"]
                      and type(job.get("count")) is int and 1 <= job["count"] <= REPEAT_COUNT_MAX
                      and 0 <= time.time() - job.get("time", 0) <= 15):
                    repeat = {"text": job["text"], "interval": job["interval"],
                              "remaining": job["count"], "next": now + job.get("initial_delay", job["interval"])}
                    with lock:
                        note("Периодическая отправка запущена")
            except (OSError, ValueError, TypeError):
                pass
            finally:
                publish_repeat()
                claimed.unlink(missing_ok=True)
        if repeat is None:
            return
        if auth_state not in ("authenticated", "submitted") or not spawn_queued:
            clear_repeat()
            return
        if now >= repeat["next"] and not repeat_request.exists() and claim_repeat_slot():
            api.sendchat(repeat["text"])
            repeat["remaining"] -= 1
            repeat["next"] = now + repeat["interval"]
            if repeat["remaining"] <= 0:
                repeat = None
                with lock:
                    note("Периодическая отправка завершена")
            publish_repeat()

    last_report = None
    last_state = None
    last_snapshot_at = 0.0
    state_path = status.with_name("state.json")

    def report(state):
        nonlocal last_report, last_state, last_snapshot_at
        now = time.monotonic()
        changed = state != last_state
        if changed:
            state_tmp = state_path.with_suffix(".tmp")
            state_tmp.write_text(json.dumps({"state": state}, separators=(",", ":")))
            state_tmp.replace(state_path)
            last_state = state
        elif now - last_snapshot_at < 3.0:
            return
        last_snapshot_at = now
        tmp = status.with_suffix(".tmp")
        with lock:
            details = {"state": state, "failure": last_failure, "spawn_options": spawn_options,
                       "tutorial": ("finished" if tutorial_finished else
                                    "skip_error" if tutorial_skip_error else
                                    "confirmation_sent" if tutorial_confirmation_sent else
                                    "confirmation_failed" if tutorial_confirmation_attempted else
                                    "skip_attempted" if tutorial_skip_attempted else "waiting_quest")
                                   if tutorial_seen and mode == "auto" else None,
                       "cuffsoff_sent": cuffsoff_sent, "promo_sent_count": promo_next_index,
                       "promo_active": promo is not None,
                       "promo_ready": (state in ("authenticated", "submitted") and spawn_queued
                                       and promo is None and repeat is None and promo_next_index < 2
                                       and (tutorial_finished or (mode != "auto" and not tutorial_seen))),
                       "spawn_queued": spawn_queued, "position": server_position,
                       "events": list(events), "client_version": client_version,
                       "character": character, "frozen": frozen, "checkpoint": checkpoint,
                       "inventory": inventory, "players_view": players_view, "control_result": control_result,
                       "interface_events": list(interface_events),
                       "screen_text": [f"{key}: {value}" for key, value in screen.items() if value]
                           + [f"TextDraw {key}: {value[0]}" for key, value in list(textdraws.items())[:100] if value[0]]
                           + list(recent_text) + list(unknown_ui),
                       "screen_buttons": [f"{key}: {label}" for key, labels in buttons.items() for label in labels]
                           + [f"TextDraw {key}: {value[0] or '(без названия)'}" for key, value in list(textdraws.items())[:100] if value[1]]
                           + [f"Спавн: {item}" for item in (spawn_options or [])[:50] if type(item) is int]}
        payload = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
        if payload == last_report:
            return
        tmp.write_text(payload)
        tmp.replace(status)
        last_report = payload

    bot = None
    try:
        publish_repeat()
        report("connecting")
        configure_client_version()
        with lock:
            note(f"Выбранная версия: {client_version}; принятие сервером не подтверждено")
        bot = HeadlessBot(
            account["ip"], account["port"], account["nick"],
            sync_scheduler=PlayerSyncScheduler(), fps=50,
            json_ui=JsonUIConfig(console_output=False),
            registration=RegistrationConfig(
                enabled=True, auto_login=(mode == "existing"), password=account["password"]
            ),
        )
        # Manual chat stays available; unsolicited /cuffson must never be sent.
        manual_sendchat = bot.api.sendchat
        def automatic_sendchat(message):
            parts = message.strip().split(maxsplit=1) if isinstance(message, str) else []
            if parts and parts[0].casefold() == "/cuffson":
                with lock:
                    note("Автоматическая команда /cuffson отключена")
                return
            return manual_sendchat(message)
        bot.api.sendchat = automatic_sendchat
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
        if not bot.api.connect():
            if not (bot.session.is_reconnecting() or bot.session.is_handshake_recovery_pending()):
                if network_failure is None:
                    record_failure("connection_failed", connection_stage, "Движок вернул отказ подключения без подробной причины")
                report(network_failure or "connection_failed")
                return 1
        while not stopping:
            if auth_block is not None:
                report(auth_block)
                return 1
            if bot.session.is_reconnecting():
                if repeat is not None:
                    clear_repeat()
                if promo is not None:
                    promo = None
                    with lock:
                        control_result = "Промокоды прерваны переподключением"
                        note(control_result)
                report("connecting")
            elif network_failure is not None:
                report(network_failure)
                return 1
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
                auth_state = bot.session.registration.status()["state"]
                with lock:
                    send_stopq = (mode == "auto" and tutorial_quest_active
                                  and not tutorial_skip_attempted
                                  and auth_state in ("submitted", "authenticated"))
                    if send_stopq:
                        tutorial_skip_attempted = True
                if send_stopq:
                    try:
                        bot.api.sendchat("/stopq")
                        with lock:
                            note("Пролог: команда /stopq передана движку; результат не подтверждён")
                    except Exception as exc:
                        with lock:
                            tutorial_skip_error = True
                            note("Пролог: ошибка отправки /stopq (" + type(exc).__name__ + ")")
                if (mode == "auto" and tutorial_skip_attempted and not tutorial_skip_error
                        and not tutorial_confirmation_attempted
                        and auth_state in ("submitted", "authenticated")):
                    dialog = bot.api.GetDialog()
                    if is_tutorial_confirmation(dialog):
                        tutorial_confirmation_attempted = True
                        try:
                            tutorial_confirmation_sent = bool(bot.api.SendDialogResponse(r=1, i=""))
                            with lock:
                                note("Пролог: подтверждение «Прекратить» передано движку"
                                     if tutorial_confirmation_sent else "Пролог: подтверждение не отправлено")
                        except Exception as exc:
                            with lock:
                                note("Пролог: ошибка подтверждения (" + type(exc).__name__ + ")")
                if (mode == "auto" and tutorial_finished and spawn_queued
                        and auth_state in ("submitted", "authenticated")):
                    if not cuffsoff_sent:
                        cuffsoff_sent = True
                        try:
                            manual_sendchat("/cuffsoff")
                            with lock:
                                note("Пролог: /cuffsoff передана движку")
                        except Exception as exc:
                            with lock:
                                note("Пролог: ошибка /cuffsoff (" + type(exc).__name__ + ")")
                    elif not promo_auto_started and promo is None and repeat is None and promo_next_index < 2:
                        promo_auto_started = True
                        promo = {"index": promo_next_index, "stage": "open", "deadline": time.monotonic() + 20}
                        with lock:
                            note("Промокоды: автоматический запуск после пролога")
                execute_control(bot.api, auth_state)
                execute_promo(bot.api, auth_state)
                execute_repeat(bot.api, auth_state)
                api = bot.api
                dialog = api.GetDialog()
                character = {
                    "id": api.getbotid(), "position": api.getbotposition(),
                    "target": api.getbottargetposition(), "interior": api.getbotinterior(),
                    "health": api.getbothealth(), "armour": api.getbotarmour(),
                    "money": api.getbotmoney(), "skin": api.getbotskin(),
                    "sync": api.getbotsyncstate(),
                    "dialog": safe_interface_value(dialog) if dialog else None,
                }
                report(auth_state)
            elif bot.session.is_handshake_recovery_pending():
                report("connecting")
            else:
                if network_failure is None:
                    record_failure("disconnected", connection_stage, "Движок сообщил об отсутствии соединения; причина сервера неизвестна")
                report("disconnected")
                return 1
            time.sleep(1)
        report("stopped")
        return 0
    except Exception as exc:
        record_failure("error", "worker", type(exc).__name__)
        report("error")
        return 1
    finally:
        try:
            clear_repeat()
            repeat_request.unlink(missing_ok=True)
        except OSError:
            pass
        if bot is not None:
            bot.close()


if __name__ == "__main__":
    sys.exit(worker(Path(sys.argv[1]), sys.argv[2], int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_CLIENT_VERSION))
