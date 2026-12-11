"""Scan worker for «Чек ник» and «Secret»: one connection, registration-menu inspection.

Modes:
  check  — connect without a password, open the registration menu, look for the
           «Восстановить пароль» button, record where it came from, exit.
  secret — connect without a password, click «Восстановить пароль», choose the
           «Почта» (e-mail) reset method, submit the user-supplied code, watch
           the outcome. The process covers ONE attempt; the Telegram runner
           relaunches it after a kick until the code fits.
"""
import json
import os
import re
import signal
import sys
import threading
import time
from collections import deque
from pathlib import Path
from threading import Lock
import brversion

COLOR_RE = re.compile(r"\{[0-9A-Fa-f]{6}\}")
TILDE_RE = re.compile(r"~[a-zA-Z]~")
# Code-like tokens near the word «код»/«code»: pure digit codes with optional
# dashes (possibly after long captions), and short alnum codes close to the word.
CODE_DIGIT_RE = re.compile(r"(?i)(?:код|code)\D{0,24}(\d[\d\-]{3,18}\d|\d{4,12})")
CODE_ALNUM_RE = re.compile(r"(?i)(?:код|code)\W{0,8}([0-9a-z][0-9a-z\-_]{2,20})")

RECOVER_PATTERNS = (
    "восстанов", "востанов", "забыли пароль", "забыл пароль", "recover",
    "сброс парол", "сбросить парол", "reset password", "reset your password",
)
# Stem «почт» covers «Почта», «Почту», «почтой», «почтовый»; the method row in the
# real client reads «Восстановление через Почту».
MAIL_PATTERNS = ("почт", "e-mail", "e mail", "email", "мейл", "мэйл")
METHOD_PATTERNS = {
    "mail": MAIL_PATTERNS,
    "vk": ("вконтакте", "вконтакт", "vkontakte", "vk"),
    "tg": ("телеграм", "telegram"),
}
METHOD_LABELS = {"mail": "Почта", "vk": "ВКонтакте", "tg": "Телеграм"}
METHOD_ORDER = {"vk": 0, "tg": 1, "mail": 2}
# Target-channel detection in free text (the code-screen hint names the channel).
CHANNEL_RE = {
    "vk": re.compile(r"вконтакт|vkontakte|\bvk\b|(?:^|[^а-яё])вк(?:[^а-яё]|$)"),
    "tg": re.compile(r"телеграм|telegram|(?:^|[^а-яё])тг(?:[^а-яё]|$)"),
    "mail": re.compile(r"почт|e-mail|e mail|email|мейл|мэйл"),
}
CODE_PATTERNS = ("код", "code")
SUCCESS_PATTERNS = ("успеш", "код принят", "код подтвержден", "код подтверждён",
                    "пароль сброшен", "пароль изменен", "пароль изменён",
                    "новый пароль", "доступ восстановлен", "восстановление завершено",
                    "восстановление выполнено", "сброс пароля выполнен")
WRONG_PATTERNS = ("неверн", "не верн", "неправильн", "не подош", "ошибоч",
                  "отклонен", "отклонён")
# A success verdict is void when the same line doubts it. Bare stems like
# «принят»/«восстановлен» are banned: «не принят» and the dialog title
# «Восстановление пароля» both matched them and faked an accepted outcome.
SUCCESS_REJECT = WRONG_PATTERNS + ("не принят", "не подтверд", "ошибк", "не тот")
# A channel failure counts only when the SAME line talks about the channel AND
# about it missing — «Телеграм не привязан» must never be blamed on the mail.
FAIL_MARKS = ("не указан", "не указана", "не указано", "не привяз", "не задан",
              "не задана", "не найден", "не найдена", "нет почт", "отсутств",
              "недоступ", "невозмож")

UI_WAIT = 20.0        # wait for the registration menu to appear

# Ban verdict from the server dialog: «BLACK RUSSIA | Аккаунт заблокирован /
# Ваш игровой аккаунт был заблокирован администрацией...». Future-tense warnings
# («будет заблокирован») do not match.
BANNED_RE = re.compile(r"аккаунт (?:был |была )?заблокирован|заблокирован(?:а)? администрац", re.IGNORECASE)
SETTLE_WAIT = 2.5     # extra time to collect the full UI
CHECK_VERIFY_WAIT = 6.0  # wait for delayed reset-password buttons before reporting absent
STEP_WAIT = 12.0      # wait for the next UI element after a click
OUTCOME_WAIT = 25.0   # wait for the server verdict after the code is sent
PROBE_WAIT = 6.0      # wait for the server to answer a recovery request probe
POLL = 0.4
MAX_RESUBMITS = 5

# The com.br.top client renders «Восстановить пароль» locally on the login form
# and only notifies the server over the JSON channel; the packet is not
# documented anywhere, so the worker probes the plausible shapes in order and
# follows whichever one opens the recovery UI. Method-carrying shapes use both
# index hypotheses (0-based and 1-based rows of the method list).
def recover_triggers(method):
    index = METHOD_ORDER.get(method, 2)
    return (
        (38, {"t": 7}, "t7"),
        (38, {"t": 7, "r": index}, f"t7r{index}"),
        (38, {"t": 7, "r": index + 1}, f"t7r{index + 1}"),
        (38, {"t": 8, "r": index}, f"t8r{index}"),
        (38, {"t": 8, "r": index + 1}, f"t8r{index + 1}"),
        (38, {"p": 1}, "p1"),
        (50, {"t": 1}, "i50t1"),
    )


# «нет привязок»-style refusals are only trusted right after OUR recovery
# request — never as a standalone matcher (the «Телеграм не привязан» lesson).
BINDING_MARKS = ("привяз", "невозмож", "отключено")


def normalize(value):
    text = COLOR_RE.sub(" ", str(value or ""))
    text = TILDE_RE.sub(" ", text)
    return " ".join(text.casefold().replace("ё", "е").split())


def matches(text, patterns):
    norm = normalize(text)
    return any(pattern in norm for pattern in patterns)


def extract_codes(text):
    found = []
    matches_ = list(CODE_DIGIT_RE.finditer(str(text or ""))) + list(CODE_ALNUM_RE.finditer(str(text or "")))
    for match in sorted(matches_, key=lambda item: item.start()):
        token = match.group(1)
        if any(ch.isdigit() for ch in token) and token.casefold() not in {item.casefold() for item in found}:
            found.append(token)
    return found


def context_fail(text, context_patterns):
    """Failure notice for a specific channel: the SAME line must name the
    channel AND its absence — «Телеграм не привязан» never blames the mail."""
    norm = normalize(text)
    return (any(marker in norm for marker in context_patterns)
            and any(marker in norm for marker in FAIL_MARKS))


def mail_fail(text):
    return context_fail(text, MAIL_PATTERNS)


def fail_notice(text):
    """Any channel/binding refusal — such a dialog is a verdict, not an input."""
    norm = normalize(text)
    return (any(context_fail(text, patterns) for patterns in METHOD_PATTERNS.values())
            or ("привяз" in norm and any(marker in norm for marker in FAIL_MARKS)))


def channel_hit(text, method):
    return bool(CHANNEL_RE.get(method, CHANNEL_RE["mail"]).search(normalize(text)))


def dialog_rows(dialog):
    rows = str(dialog.get("info") or "").replace("\r\n", "\n").split("\n")
    while rows and rows[-1] == "":
        rows.pop()
    if dialog.get("style") == 5 and rows:
        rows = rows[1:]
    return rows


def row_label(row):
    return row.split("\t", 1)[0]


def collect_strings(value, depth=0):
    if depth > 4:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        result = []
        for item in list(value.values())[:40]:
            result.extend(collect_strings(item, depth + 1))
        return result[:40]
    if isinstance(value, list):
        return [text for item in value[:40] for text in collect_strings(item, depth + 1)][:40]
    return []


def run(profile_path, mode, engine, *, stop_event=None, proxy_override=None,
        handle=None, http_port_override=None):
    import rakbot
    profile_path = Path(profile_path)
    HeadlessBot = rakbot.ensure_engine_runtime(engine)
    from logic.json_ui import JsonUIConfig
    from logic.registration import RegistrationConfig
    from samp.interfaces import InterfaceID
    from samp.sync import PlayerSyncScheduler

    emitter = rakbot.LocalEventEmitter()
    account = json.loads(profile_path.read_text())
    ip, port, nick = account["ip"], int(account["port"]), account["nick"]
    device_seed = account.get("device_seed") or f"{ip}:{port}:{nick}"
    version_used = None
    code = str(account.get("code") or "")
    raw_method = str(account.get("method") or "mail").strip().lower()
    method = raw_method if raw_method in METHOD_PATTERNS else "mail"
    method_label = METHOD_LABELS[method]
    method_patterns = METHOD_PATTERNS[method]
    proxy = proxy_override if proxy_override is not None else os.environ.pop("_BBOT_WORKER_PROXY", None)
    if brversion.is_direct_only_endpoint(ip, port):
        proxy = None
    status = profile_path.with_name("status.json")
    state_path = profile_path.with_name("state.json")

    lock = Lock()
    stopping = False

    def is_stopping():
        return stopping or (stop_event is not None and stop_event.is_set())

    def sleep_poll(seconds):
        if stop_event is not None:
            stop_event.wait(seconds)
        else:
            time.sleep(seconds)
    textdraws = {}                      # id -> [text, selectable]
    dialog = None                       # latest dialog dict
    dialog_seq = 0
    notifications = []                  # raw button-bearing interface payloads
    strings_seen = deque(maxlen=80)
    captured = deque(maxlen=16)         # raw interface payloads for diagnostics
    auth_info = {"r": None, "opens": 0, "flags": {}, "code_prompt": None}
    connected = False
    network_failure = None
    last_failure = None
    kicked = False
    found_codes = []
    events = deque(maxlen=60)

    scan = {"mode": mode, "nick": nick, "registered": None, "recover_button": None,
            "recover_source": None, "method_selected": None, "method": method,
            "in_game": False, "code_sent": False,
            "code": code, "found_codes": [], "code_submit_count": 0,
            "stage": "подготовка", "outcome": None, "note": None, "events": []}

    def note(message):
        with lock:
            events.append(message)

    def note_codes(text):
        for token in extract_codes(text):
            with lock:
                if token.casefold() not in {item.casefold() for item in found_codes}:
                    found_codes.append(token)
                    events.append(f"Код с экрана сервера: {token}")

    def note_banned(text):
        clean = re.sub(r"\{[0-9A-Fa-f]{6,8}\}", " ", str(text or "")).replace("\n", " ")
        match = BANNED_RE.search(clean)
        if not match:
            return
        with lock:
            if scan.get("banned"):
                return
            scan["banned"] = True
            scan["banned_reason"] = " ".join(
                clean[max(0, match.start() - 20):match.end() + 70].split())[:150]
        note("Признак блокировки аккаунта: «" + scan["banned_reason"] + "»")

    def record_text(text):
        if not text:
            return
        with lock:
            strings_seen.append(str(text)[:300])
        note_codes(text)
        note_banned(text)

    def set_stage(stage):
        with lock:
            scan["stage"] = stage
        note(stage)

    def record_failure(code_name, stage, reason):
        nonlocal network_failure, last_failure
        with lock:
            network_failure = code_name
            last_failure = {"code": code_name, "stage": str(stage)[:80], "reason": str(reason)[:200]}
        note(f"{code_name}: {last_failure['stage']} — {last_failure['reason']}")

    def set_outcome(outcome, note_text):
        with lock:
            scan["outcome"] = outcome
            scan["note"] = note_text

    last_report = {"payload": None, "at": 0.0, "state": None}

    def report(state, force=False):
        now = time.monotonic()
        with lock:
            screen_text = [f"TextDraw {key}: {value[0]}" for key, value in
                           list(textdraws.items())[:80] if value[0]]
            if dialog:
                screen_text.append(f"Диалог: {dialog.get('title', '')} | {dialog.get('info', '')}")
            screen_text.extend(list(strings_seen))
            details = {"state": state, "in_world": False, "failure": last_failure,
                       "scan": {**scan, "found_codes": list(found_codes),
                                "events": list(events), "captured": list(captured)},
                       "events": list(events),
                       "screen_text": screen_text,
                       "screen_buttons": [f"TextDraw {key}: {value[0] or '(без названия)'}"
                                          for key, value in list(textdraws.items())[:80] if value[1]]}
        payload = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
        changed = state != last_report["state"]
        if not force and not changed and payload == last_report["payload"]:
            return
        if not force and not changed and now - last_report["at"] < 2.0:
            return
        if changed:
            state_tmp = state_path.with_suffix(".tmp")
            state_tmp.write_text(json.dumps({"state": state, "in_world": False}, separators=(",", ":")))
            state_tmp.replace(state_path)
        tmp = status.with_suffix(".tmp")
        tmp.write_text(payload)
        tmp.replace(status)
        last_report.update(payload=payload, at=now, state=state)

    # ── engine events ────────────────────────────────────────────────────────

    @emitter.on("onReceiveJSON", sync=True)
    def on_ui(api, interface_id, data):
        nonlocal notifications
        if not isinstance(data, dict):
            return
        with lock:
            captured.append({"id": interface_id,
                             "json": json.dumps(data, ensure_ascii=False,
                                                separators=(",", ":"))[:300]})
        if interface_id == InterfaceID.AUTH:
            with lock:
                if "o" in data or "lk" in data:
                    auth_info["flags"] = dict(data)
                    scan["auth_flags"] = dict(data)
                if data.get("o") == 1:
                    auth_info["opens"] += 1
                    auth_info["r"] = data.get("r")
                    scan["registered"] = data.get("r") == 1
                elif data.get("o") is None and data.get("t") not in (None, 0):
                    # Step/prompt packet on the auth channel: {"t":4,"m":1} is
                    # the server asking for the recovery code (m = the channel
                    # index the code was sent to, 0=vk 1=tg 2=mail). {"t":0} is
                    # the generic «принято» ack, not a prompt.
                    auth_info["code_prompt"] = dict(data)
        elif interface_id == InterfaceID.NOTIFICATION and data.get("o") == 1:
            item = {"kind": "notification", "text": str(data.get("i") or ""),
                    "button": str(data.get("k") or ""), "has_button": bool(data.get("k")),
                    "type": data.get("t"), "s": data.get("s"), "b": data.get("b")}
            with lock:
                notifications.append(item)
                notifications = notifications[-10:]
        elif interface_id == InterfaceID.CALL_NOTIFICATION and data.get("o") == 1:
            item = {"kind": "call", "text": f"{data.get('h') or ''} {data.get('s') or ''}".strip(),
                    "button": str(data.get("b") or ""), "has_button": bool(data.get("b")),
                    "type": data.get("t"), "s": None, "b": 1}
            with lock:
                notifications.append(item)
                notifications = notifications[-10:]
        for text in collect_strings(data):
            record_text(text)

    @emitter.on("onShowDialog", sync=True)
    def on_dialog(api, dialog_id, style, title, info, button1, button2):
        nonlocal dialog, dialog_seq
        with lock:
            dialog = {"id": dialog_id, "style": style, "title": title, "info": info,
                      "button1": button1, "button2": button2, "at": time.monotonic()}
            dialog_seq += 1
            captured.append({"id": f"dialog {dialog_id}/{style}",
                             "json": json.dumps({"title": title, "info": str(info)[:150],
                                                 "b1": button1, "b2": button2},
                                                ensure_ascii=False, separators=(",", ":"))[:300]})
        record_text(f"{title} {info} {button1} {button2}")

    @emitter.on("OnShowTextDraw", sync=True)
    def on_textdraw(api, textdraw_id, info):
        with lock:
            textdraws[textdraw_id] = [str(info.get("text") or ""), bool(info.get("selectable"))]
        record_text(info.get("text"))

    @emitter.on("OnTextDrawSetString", sync=True)
    def on_textdraw_update(api, textdraw_id, text):
        with lock:
            if textdraw_id in textdraws:
                textdraws[textdraw_id][0] = str(text or "")
        record_text(text)

    @emitter.on("onHideTextDraw", sync=True)
    def on_textdraw_hide(api, textdraw_id):
        with lock:
            textdraws.pop(textdraw_id, None)

    @emitter.on("onShowChat", sync=True)
    def on_chat(api, message):
        record_text(message)

    @emitter.on("OnGameText", sync=True)
    def on_game_text(api, style, duration, text):
        record_text(text)

    last_kick_reason = None

    @emitter.on("onconnect", sync=True)
    def on_connected(api):
        nonlocal connected, network_failure
        with lock:
            connected = True
            network_failure = None
            scan["in_game"] = True
        try:
            brversion.pin_session_variant(api.session)
        except Exception:
            pass
        note("INIT_GAME получен: соединение установлено")

    @emitter.on("onKick", sync=True)
    def on_kick(api, reason_code):
        nonlocal kicked, last_kick_reason
        with lock:
            kicked = True
            last_kick_reason = reason_code
        try:
            brversion.reject_session_variant(api.session)
        except Exception:
            pass
        record_failure("connection_rejected", "CONNECTION_REJECTED", f"код {reason_code}")
        if not api.session._init_game_received.is_set():
            api.session.connected = False

    @emitter.on("onHandshakeFailed", sync=True)
    def on_handshake_failed(api, stage, reason, host, port_):
        code_name = "transport_error" if stage == "transport" else (
            "connection_rejected" if stage == "invalid_password" else
            "handshake_timeout" if str(reason).lower().startswith("no ") else "connection_failed")
        record_failure(code_name, stage, reason)

    @emitter.on("onServerTimeout", sync=True)
    def on_server_timeout(api, elapsed, timeout):
        record_failure("server_timeout", "receive", f"нет пакетов {elapsed:.1f} с")

    @emitter.on("disconnect", sync=True)
    def on_disconnect(api):
        nonlocal connected, kicked, network_failure
        with lock:
            connected = False
            kicked = True
            if network_failure is None:
                network_failure = "disconnected"
        note("Соединение закрыто")

    # ── UI lookups ───────────────────────────────────────────────────────────

    def snapshot():
        with lock:
            return (dict(textdraws), dict(dialog) if dialog else None, dialog_seq,
                    [dict(item) for item in notifications], list(strings_seen))

    def recent_texts(mark):
        return list(snapshot()[4])[mark:]

    def recent_verdict(patterns, mark, reject=()):
        """First matching line since `mark`, or None. Lines carrying any
        `reject` marker never count — a «Неверный код» dialog titled
        «Восстановление пароля» must not read as success."""
        for text in recent_texts(mark):
            norm = normalize(text)
            if any(marker in norm for marker in reject):
                continue
            if matches(text, patterns):
                return " ".join(str(text).split())
        return None

    def mail_fail_text(mark, method="mail"):
        """Refusal naming the chosen channel on the same line («…Почту
        недоступна», «Телеграм не привязан» for method=tg)."""
        for text in recent_texts(mark):
            if context_fail(text, METHOD_PATTERNS.get(method, MAIL_PATTERNS)):
                return " ".join(str(text).split())
        return None

    def find_pattern(patterns, need_clickable=False):
        """Locate a labelled UI element; return (kind, payload, label) or None.

        Priority: dialog rows/buttons, textdraws (selectable first), notification
        buttons, then plain text presence (detection only, never clickable).
        """
        draws, current, _, notes, strings = snapshot()
        if current:
            if current.get("style") in (2, 3, 4, 5):
                for index, row in enumerate(dialog_rows(current)):
                    if matches(row_label(row), patterns):
                        return ("dialog_row", (current["id"], index), row_label(row).strip()[:80])
            for side, key in ((1, "button1"), (0, "button2")):
                if current.get(key) and matches(current[key], patterns):
                    return ("dialog_button", (current["id"], side), str(current[key]).strip()[:80])
        ordered = sorted(draws.items(), key=lambda item: (item[1][1] is not True, item[0]))
        for draw_id, (label, selectable) in ordered:
            # Even a non-selectable textdraw is worth a click attempt: the server
            # decides what is actionable, and a rejected click changes nothing.
            if label and matches(label, patterns):
                return ("textdraw", draw_id, label.strip()[:80])
        for item in notes:
            if item.get("has_button") and matches(item.get("button"), patterns):
                return ("notification", item, item.get("button", "")[:80])
        if not need_clickable:
            for text in strings:
                if matches(text, patterns):
                    return ("text", None, str(text).strip()[:80])
        return None

    def click_target(api, found):
        kind, payload, label = found
        try:
            if kind == "dialog_row":
                _dialog_id, index = payload
                # Pass the label explicitly: the engine's row autofill rejects
                # styles outside (2, 4, 5) and some servers use tablists too.
                return bool(api.SendDialogResponse(r=1, l=index, i=label))
            if kind == "dialog_button":
                _dialog_id, side = payload
                return bool(api.SendDialogResponse(r=side, i=""))
            if kind == "textdraw":
                if not connected:
                    return False
                api.sendClickTextdraw(payload)
                return True
            if kind == "notification":
                item = payload
                if item["kind"] == "call":
                    api.send_call_notification_response(
                        notification_type=int(item.get("type") or 2), button=1)
                else:
                    api.send_notification_response(
                        c=13, notification_type=int(item.get("type") or 0),
                        notification_s=int(item.get("s") or 0), button=int(item.get("b") or 0))
                return True
        except (ValueError, TypeError, RuntimeError):
            return False
        return False

    def menu_seen():
        draws, current, _, notes, strings = snapshot()
        with lock:
            return (bool(draws) or current is not None or auth_info["opens"] > 0
                    or bool(notes) or bool(strings))

    def recovery_menu_without_method(patterns):
        """The reset-method list is open but offers no row for the chosen channel."""
        _draws, current, _seq, _notes, _strings = snapshot()
        if not current or current.get("style") not in (2, 3, 4, 5):
            return False
        text = normalize(f"{current.get('title', '')} {current.get('info', '')}")
        if "восстанов" not in text and "способ" not in text:
            return False
        rows = [row_label(row) for row in dialog_rows(current)]
        candidates = rows + [str(current.get("button1") or ""), str(current.get("button2") or "")]
        return not any(matches(item, patterns) for item in candidates)

    def find_code_input(strict):
        _draws, current, _seq, _notes, _strings = snapshot()
        if not current or current.get("style") not in (0, 1):
            return None
        text = normalize(f"{current.get('title', '')} {current.get('info', '')}")
        # The login screen's «Введите пароль» is not a recovery-code field.
        if "парол" in text and "код" not in text:
            return None
        # A refusal notice is a verdict, not an input form.
        if fail_notice(text):
            return None
        if strict and not any(pattern in text for pattern in CODE_PATTERNS):
            return None
        return current

    def find_code_strings(mark=0):
        """Code-entry screen rendered without a dialog (JSON channel only)."""
        for text in list(snapshot()[4])[mark:]:
            norm = normalize(text)
            if "код восстановлен" in norm or ("код" in norm and "введите" in norm):
                return " ".join(str(text).split())[:120]
        return None

    def format_flags(flags):
        if not flags:
            return ""
        return ", ".join(f"{key}={value}" for key, value in sorted(flags.items())
                         if key not in ("o", "r"))

    def code_prompt():
        with lock:
            prompt = auth_info.get("code_prompt")
        return dict(prompt) if prompt else None

    def recover_from_auth():
        """«Восстановить пароль» on the com.br.top client is rendered from the
        AUTH flags {"o","r","p","f","lk"}, and the client HIDES the link when
        the account has no recovery bindings. In `lk` a ZERO marks a bound
        channel and a one marks a missing one — live check 2026-12-08:
        lk=[0,0] Tester_Hefferson → VK+TG bound, the button shows and the code
        really goes to Telegram; lk=[1,1] Testjs → no bindings, no button.
        So the link exists on the login form (r == 1) with at least one bound
        channel. Text evidence wins when the server sends the label itself."""
        with lock:
            if auth_info["opens"] == 0:
                return None
            r_value = auth_info["r"]
            flags = dict(auth_info.get("flags") or {})
        flag_text = format_flags(flags)
        tail = ("; " + flag_text) if flag_text else ""
        lk = flags.get("lk")
        channels = sum(1 for item in lk if item == 0) if isinstance(lk, list) else 0
        bound = channels > 0
        for key in ("mail", "email", "em"):
            value = flags.get(key)
            if isinstance(value, str):
                bound = bound or bool(value.strip())
            elif value not in (None, 0, False, "", [], {}):
                bound = bound or bool(value)
        if r_value == 1 and bound:
            extra = f" — привязки видны ({channels} канал(ов))" if channels else " — привязки видны"
            return (True, "форма входа (r=1" + tail + ")" + extra)
        if r_value == 1:
            if isinstance(lk, list) and channels == 0:
                return (False, "кнопки нет: каналы не привязаны (r=1" + tail
                        + ") — клиент прячет «Восстановить пароль» без привязок")
            return (False, "кнопки нет: привязок не видно (r=1" + tail
                    + ") — клиент прячет «Восстановить пароль» без привязок")
        if r_value == 0:
            return (False, "форма регистрации (r=0" + tail + ") — ссылки восстановления нет")
        return (None, "флаги AUTH без состояния формы (" + flag_text + ")")

    def binding_fail_text(mark):
        for text in recent_texts(mark):
            norm = normalize(text)
            if any(marker in norm for marker in BINDING_MARKS) and (
                    "нет" in norm or "не привяз" in norm or "отсутств" in norm or "невозмож" in norm):
                return " ".join(str(text).split())
            if mail_fail(text):
                return " ".join(str(text).split())
        return None

    def wrong_channel(mark, method):
        """The code went to a channel other than the one the user chose."""
        seen = [(text, normalize(text)) for text in recent_texts(mark)]
        if any(channel_hit(norm, method) for _text, norm in seen):
            return None
        for text, norm in seen:
            for other in CHANNEL_RE:
                if other != method and CHANNEL_RE[other].search(norm):
                    return " ".join(str(text).split())
        return None

    def probe_response(mark_seq, mark_texts):
        """What did the server answer to a recovery request? Returns a kind:
        menu / code / fail / dialog / kicked, or None while nothing arrived."""
        _draws, current, seq, _notes, strings = snapshot()
        if current and seq > mark_seq:
            text = normalize(f"{current.get('title', '')} {current.get('info', '')} "
                             f"{current.get('button1', '')} {current.get('button2', '')}")
            if current.get("style") in (2, 3, 4, 5) and ("восстанов" in text or "через" in text):
                return "menu"
            if current.get("style") in (0, 1) and "код" in text and "парол" not in text:
                return "code"
            if binding_fail_text(mark_texts):
                return "fail"
            return "dialog"
        if binding_fail_text(mark_texts):
            return "fail"
        if find_code_strings(mark_texts):
            return "code"
        prompt = code_prompt()
        if prompt is not None and prompt.get("t") is not None:
            return "code"
        for text in list(strings)[mark_texts:]:
            norm = normalize(text)
            if "восстанов" in norm and ("код" in norm or "почт" in norm or "телеграм" in norm
                                        or "вк" in norm or "способ" in norm):
                return "text"
        with lock:
            if kicked:
                return "kicked"
        return None

    # ── scan flows ───────────────────────────────────────────────────────────

    def wait_until(predicate, timeout, state=""):
        deadline = time.monotonic() + timeout
        while not is_stopping() and time.monotonic() < deadline:
            if predicate():
                return True
            report(state or scan["stage"])
            sleep_poll(POLL)
        return predicate()

    def banned_verdict():
        with lock:
            if not scan.get("banned"):
                return False
            reason = scan.get("banned_reason") or ""
        set_outcome("banned", "аккаунт заблокирован" + (f": «{reason}»" if reason else ""))
        report("done", force=True)
        return True

    def run_check():
        set_stage("ожидание меню регистрации")
        report("waiting_menu", force=True)
        if not wait_until(lambda: menu_seen() or scan.get("banned"), UI_WAIT, "ожидание меню регистрации"):
            with lock:
                in_game = bool(scan.get("in_game"))
                failure = network_failure
            if not in_game:
                set_outcome("no_game", "в игру не зашёл: "
                            + (failure or "сервер не прислал игровые данные (нет INIT_GAME)"))
            else:
                set_outcome("no_menu", "в игру зашёл, но меню регистрации не получено")
            report("done", force=True)
            return 3
        if banned_verdict():
            return 37
        sleep_poll(SETTLE_WAIT)
        if banned_verdict():
            return 37
        # Some servers send the login menu and the reset-password TextDraw in
        # separate packets. Keep checking the actual UI before using protocol
        # flags as a fallback, so a slow menu does not become a false negative.
        found = None
        deadline = time.monotonic() + CHECK_VERIFY_WAIT
        derived = None
        while not is_stopping() and time.monotonic() < deadline:
            found = find_pattern(RECOVER_PATTERNS)
            if found is not None:
                break
            # On the known CBT2 Android login form the server renders this link
            # locally; use AUTH only as its documented fallback signal.
            derived = recover_from_auth()
            if derived and derived[0] is True:
                break
            report("проверка кнопки сброса пароля")
            sleep_poll(POLL)
        if found is not None:
            recover, source = True, f"{found[0]}: {found[2]}"
        else:
            # A known negative AUTH state is accepted only after the UI settle
            # window; otherwise this is simply an unobserved button, not proof
            # that the account has no linked recovery method.
            derived = recover_from_auth()
            if derived and derived[0] is not None:
                recover, source = derived
            else:
                recover, source = False, (derived[1] if derived else "кнопка сброса пароля не найдена в меню")
        with lock:
            scan["recover_button"] = recover
            scan["recover_source"] = source
        if recover:
            note(f"Кнопка сброса пароля найдена — {source}")
        else:
            note(f"Кнопка сброса пароля не обнаружена — {source}")
        set_stage("проверка завершена")
        report("done", force=True)
        return 0

    def run_secret():
        set_stage("ожидание меню регистрации")
        report("waiting_menu", force=True)
        if not wait_until(lambda: menu_seen() or scan.get("banned"), UI_WAIT, "ожидание меню регистрации"):
            set_outcome("no_button", "меню регистрации не получено")
            report("no_button", force=True)
            return 32
        if banned_verdict():
            return 37
        sleep_poll(SETTLE_WAIT)
        if banned_verdict():
            return 37

        # 1. Open the recovery flow. The link may arrive as text (click it);
        #    on the com.br.top client it is rendered locally and the click goes
        #    out on the JSON channel — probe the plausible request shapes.
        click_mark = len(snapshot()[4])
        found = find_pattern(RECOVER_PATTERNS, need_clickable=True)
        trigger_t = 0
        trigger_via_method = False
        triggers = recover_triggers(method)
        if found is not None:
            with lock:
                scan["recover_button"] = True
                scan["recover_source"] = f"{found[0]}: {found[2]}"
            note(f"Кнопка «Восстановить пароль» найдена — {found[0]}: {found[2]}")
            set_stage("нажимаю «Восстановить пароль»")
            if not click_target(bot.api, found):
                set_outcome("no_click", "нажатие кнопки не отправлено")
                report("no_click", force=True)
                return 32
            note("Кнопка нажата")
        else:
            presence = find_pattern(RECOVER_PATTERNS)
            derived = recover_from_auth()
            with lock:
                r_state = auth_info["r"] if auth_info["opens"] > 0 else None
                scan["recover_button"] = (True if presence else derived[0] if derived else None)
                scan["recover_source"] = (f"{presence[0]}: {presence[2]}" if presence
                                          else derived[1] if derived else "кнопка не найдена в меню")
            if presence is None and r_state == 0:
                set_outcome("no_button", "аккаунт не зарегистрирован на этом сервере (r=0)")
                report("no_button", force=True)
                return 32
            set_stage("запрашиваю восстановление пароля")
            opened = False
            for iface, payload, label in triggers:
                if is_stopping():
                    break
                with lock:
                    seq_mark = dialog_seq
                texts_mark = len(snapshot()[4])
                note(f"Пробую запрос восстановления {label}: "
                     f"{json.dumps(payload, separators=(',', ':'))}")
                try:
                    sent = bool(bot.api.send_json(iface, payload))
                except Exception:
                    sent = False
                if not sent:
                    continue
                kind = None
                deadline = time.monotonic() + PROBE_WAIT
                while not is_stopping() and time.monotonic() < deadline:
                    kind = probe_response(seq_mark, texts_mark)
                    if kind:
                        break
                    report("запрос восстановления")
                    sleep_poll(POLL)
                if kind == "kicked":
                    set_outcome("kicked", "сервер разорвал соединение на запросе восстановления")
                    report("kicked", force=True)
                    return 30
                if kind == "fail":
                    failure = binding_fail_text(texts_mark) or "сервер отклонил восстановление"
                    set_outcome("no_bindings", f"сервер отклонил восстановление: «{failure[:120]}»")
                    report("no_bindings", force=True)
                    return 36
                if kind in ("code", "text"):
                    wrong = wrong_channel(texts_mark, method)
                    if wrong:
                        note(f"Запрос {label} отправил код не в «{method_label}»: «{wrong[:120]}» — следующая проба")
                        continue
                if kind:
                    note(f"Сервер открыл восстановление на запросе {label}: {kind}")
                    trigger_t = int(payload.get("t") or 0)
                    trigger_via_method = "r" in payload
                    opened = True
                    break
            if not opened:
                tried = ", ".join(label for _iface, _payload, label in triggers)
                set_outcome("no_button", "сервер не открыл восстановление ни на один запрос "
                                         f"(пробы: {tried})")
                report("no_button", force=True)
                return 32

        # 2. Choose the user's reset method row — or skip straight to code.
        set_stage(f"выбор способа сброса «{method_label}»")
        deadline = time.monotonic() + STEP_WAIT
        skipped_to_code = False
        menu_without_method = False
        no_method_since = 0.0
        while not is_stopping() and time.monotonic() < deadline:
            failure = mail_fail_text(click_mark, method)
            if failure:
                set_outcome("method_error", f"сервер отклонил способ «{method_label}»: «{failure[:120]}»")
                report("method_error", force=True)
                return 33
            if find_code_input(strict=True):
                note("Способ сброса не запрошен — сервер сразу показал ввод кода")
                skipped_to_code = True
                break
            if code_prompt() is not None:
                note("Сервер сразу запросил код — способ сброса передан запросом")
                skipped_to_code = True
                break
            if find_code_strings(click_mark):
                note("Экран ввода кода показан без диалога (JSON-канал)")
                skipped_to_code = True
                break
            row = find_pattern(method_patterns, need_clickable=True)
            if row and click_target(bot.api, row):
                with lock:
                    scan["method_selected"] = True
                note(f"Способ сброса «{method_label}» выбран — {row[0]}: {row[2]}")
                break
            if recovery_menu_without_method(method_patterns):
                if not menu_without_method:
                    menu_without_method = True
                    no_method_since = time.monotonic()
                elif time.monotonic() - no_method_since >= 4.0:
                    break
            report("method_select")
            sleep_poll(POLL)
        if skipped_to_code and scan.get("method_selected") is None and (
                trigger_via_method or code_prompt() is not None):
            with lock:
                scan["method_selected"] = True
            note(f"Способ сброса «{method_label}» передан запросом восстановления")
        if not skipped_to_code and scan.get("method_selected") is not True:
            if menu_without_method:
                set_outcome("no_method", f"в списке способов сброса нет «{method_label}»")
                report("no_method", force=True)
                return 35
            with lock:
                scan["method_selected"] = False

        # 3. Enter the code supplied by the user. The input can be a dialog, a
        #    JSON screen, or the server's prompt packet {"t":4,"m":N} — the
        #    client renders the field locally and answers on the SAME t-slot
        #    with {"t":N,"s":code} (the engine's registration convention).
        set_stage("ожидание поля ввода кода")
        deadline = time.monotonic() + STEP_WAIT
        input_dialog = None
        json_screen = None
        prompt = None
        while not is_stopping() and time.monotonic() < deadline:
            failure = mail_fail_text(click_mark, method)
            if failure:
                set_outcome("method_error", f"сервер отклонил способ «{method_label}»: «{failure[:120]}»")
                report("method_error", force=True)
                return 33
            prompt = code_prompt()
            if prompt is not None:
                break
            input_dialog = find_code_input(strict=True) or find_code_input(strict=False)
            if input_dialog is not None:
                break
            json_screen = find_code_strings(click_mark)
            if json_screen:
                break
            report("ожидание поля ввода кода")
            sleep_poll(POLL)
        if prompt is None and input_dialog is None and not json_screen:
            set_outcome("no_code_input", "поле ввода кода не найдено")
            report("no_code_input", force=True)
            return 34
        if not code:
            set_outcome("error", "код не задан")
            report("error", force=True)
            return 1

        json_mode = input_dialog is None
        json_shapes = []
        if json_mode:
            prompt_t = prompt.get("t") if prompt else None
            prompt_m = prompt.get("m") if prompt else None
            if prompt_t is not None:
                json_shapes.append({"t": prompt_t, "s": code})
                if prompt_m is not None:
                    if prompt_m != METHOD_ORDER.get(method):
                        note(f"Пакет ввода кода: m={prompt_m}, выбран канал №{METHOD_ORDER.get(method)} "
                             f"({method_label}) — сверяй, куда уйдёт код")
                    json_shapes.append({"t": prompt_t, "s": code, "m": prompt_m})
            if trigger_t:
                json_shapes.append({"t": trigger_t + 1, "s": code})
                json_shapes.append({"t": trigger_t + 2, "s": code})
            elif prompt_t is None:
                json_shapes.append({"t": 8, "s": code})
            seen, unique = set(), []
            for shape in json_shapes:
                key = json.dumps(shape, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    unique.append(shape)
            json_shapes = unique
            note("Формы отправки кода: "
                 + ", ".join(f"t={shape['t']}" + (f",m={shape['m']}" if "m" in shape else "")
                             for shape in json_shapes))
        submits = 0
        shape_index = 0

        def submit():
            nonlocal submits
            set_stage("ввожу код")
            shape = json_shapes[shape_index] if json_mode else None
            if shape is not None:
                sent = bool(bot.api.send_json(38, shape))
            else:
                sent = bool(bot.api.SendDialogResponse(r=1, i=code))
            submits += 1
            with lock:
                scan["code_sent"] = sent
                scan["code_submit_count"] = submits
            note(f"Код отправлен серверу: {code}"
                 + (f" (ввод {submits})" if submits > 1 else "")
                 + (f" [t={shape['t']}]" if shape is not None else ""))
            return sent

        mark = len(snapshot()[4])
        if not submit():
            set_outcome("error", "код не отправлен")
            report("error", force=True)
            return 1
        if json_mode:
            # No reaction → the shape may be wrong; try the next candidate once.
            # Stop the moment the connection drops — a closed socket is a
            # verdict of its own, never a green light for more submits.
            while not is_stopping() and shape_index + 1 < len(json_shapes):
                acked = False
                ack_deadline = time.monotonic() + 8.0
                while not is_stopping() and time.monotonic() < ack_deadline:
                    with lock:
                        alive = connected and not kicked
                    if recent_texts(mark) or not alive:
                        acked = True
                        break
                    report("код отправлен — жду подтверждение")
                    sleep_poll(POLL)
                if acked:
                    break
                shape_index += 1
                note(f"Сервер молчит — пробую другую форму отправки (t={json_shapes[shape_index]['t']})")
                submit()
                mark = len(snapshot()[4])

        # 4. Watch the verdict; resubmit on in-place re-asks, exit on kick.
        set_stage("код отправлен — жду результат")
        deadline = time.monotonic() + OUTCOME_WAIT
        with lock:
            seq_after = dialog_seq
        while not is_stopping() and time.monotonic() < deadline:
            failure = mail_fail_text(mark, method)
            if failure:
                set_outcome("method_error", f"сервер отклонил способ «{method_label}»: «{failure[:120]}»")
                report("method_error", force=True)
                return 33
            verdict = recent_verdict(SUCCESS_PATTERNS, mark, reject=SUCCESS_REJECT)
            if verdict:
                set_outcome("accepted", f"код принят сервером: «{verdict[:100]}»")
                set_stage("код принят")
                report("accepted", force=True)
                return 0
            with lock:
                dropped = kicked or not connected
            if dropped:
                set_outcome("kicked", "сервер разорвал соединение после ввода кода")
                set_stage("кик — соединение закрыто")
                report("kicked", force=True)
                return 30
            _draws, current, seq_now, _notes, _strings = snapshot()
            if (json_mode and recent_verdict(WRONG_PATTERNS, mark)
                    and submits <= MAX_RESUBMITS):
                note("Код отклонён — повторяю ввод")
                submit()
                mark = len(snapshot()[4])
                deadline = time.monotonic() + OUTCOME_WAIT
                continue
            if (current and seq_now > seq_after and current.get("style") in (0, 1)
                    and submits <= MAX_RESUBMITS):
                with lock:
                    seq_after = seq_now
                if recent_verdict(WRONG_PATTERNS, mark):
                    note("Код отклонён — повторяю ввод")
                submit()
                mark = len(snapshot()[4])
                deadline = time.monotonic() + OUTCOME_WAIT
            report("code_sent")
            sleep_poll(POLL)
        with lock:
            dropped = kicked or not connected
        if dropped:
            set_outcome("kicked", "соединение закрыто до подтверждения кода")
            report("kicked", force=True)
            return 30
        set_outcome("timeout", "сервер не подтвердил код за отведённое время")
        report("timeout", force=True)
        return 31

    bot = None

    def stop(signum=None, frame=None):
        nonlocal stopping
        stopping = True
        if stop_event is not None:
            stop_event.set()
        try:
            if bot is not None:
                if bot.session.connected:
                    bot.session.send_disconnection_notification()
                if not bot.session._init_game_received.is_set():
                    bot.session.connected = False
        except Exception:
            pass

    if handle is not None:
        handle._register_stop_callback(stop)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

    try:
        report("connecting", force=True)
        try:
            bot = HeadlessBot(
                ip, port, nick,
                sync_scheduler=PlayerSyncScheduler(), fps=25,
                proxy_address=proxy,
                json_ui=JsonUIConfig(console_output=False),
                registration=RegistrationConfig(enabled=False),
                local_emitter=emitter,
            )
        except Exception:
            if not proxy:
                raise
            record_failure("transport_error", "proxy", "не удалось настроить SOCKS5-прокси с UDP")
            report("transport_error", force=True)
            return 1
        version_used = brversion.attach_session_join(bot.session, ip, port)
        brversion.configure_session(
            bot.session, ip, port, device_seed,
            engine_dir=engine, emitter=emitter, note_fn=note,
            http_port_override=http_port_override,
        )
        connected_ok = bot.api.connect()
        if not connected_ok and last_kick_reason in (1, 3, 10) and not is_stopping():
            try:
                bot.api.disconnect()
            except Exception:
                pass
            prev_idx = getattr(bot.session, "_br_last_variant_index", None)
            next_idx = 0 if prev_idx is None else (prev_idx + 1) % len(brversion.JOIN_VARIANTS)
            version_used = brversion.attach_session_join(
                bot.session, ip, port, force=True, variant_index=next_idx
            )
            with lock:
                kicked = False
                network_failure = None
                last_failure = None
                last_kick_reason = None
            connected_ok = bot.api.connect()
        if not connected_ok:
            if not (bot.session.is_reconnecting() or bot.session.is_handshake_recovery_pending()):
                report(network_failure or "connect_failed", force=True)
                return 2
            deadline = time.monotonic() + 30
            while not is_stopping() and not bot.api.is_connected() and time.monotonic() < deadline:
                report("connecting")
                sleep_poll(POLL)
            if not bot.api.is_connected():
                report(network_failure or "connect_failed", force=True)
                return 2
        if is_stopping():
            report("stopped", force=True)
            return 0
        return run_check() if mode == "check" else run_secret()
    except Exception as exc:
        record_failure("error", "worker", type(exc).__name__)
        report("error", force=True)
        return 1
    finally:
        if is_stopping() and last_report["state"] not in ("done", "accepted", "stopped"):
            set_outcome("stopped", "остановлено пользователем")
            report("stopped", force=True)
        if bot is not None:
            try:
                bot.close()
            except Exception:
                pass
