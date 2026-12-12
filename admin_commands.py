"""Private administrator commands for the simulated Neon Case balance."""
import re

ADMIN_ID = 1218587495
ADMIN_IDS = frozenset({ADMIN_ID, 7645489004})
MAX_GRANT = 2_100_000_000
MAX_UID = 9_007_199_254_740_991

def handle_admin_command(message, players):
    """Return (handled, reply). Never trust text or usernames for authorization."""
    text = message.get("text")
    if not isinstance(text, str):
        return False, None
    parts = text.split()
    command = parts[0].split("@", 1)[0].lower() if parts else ""
    if command not in ("/gstars", "/gupgrade"):
        return False, None
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    if (chat.get("type") != "private" or type(sender.get("id")) is not int
            or sender["id"] not in ADMIN_IDS or chat.get("id") != sender["id"]
            or sender.get("is_bot")):
        return True, None
    if command == "/gupgrade":
        usage = "Использование: /gupgrade full TELEGRAM_ID или /gupgrade default TELEGRAM_ID (DEMO)"
        if len(parts) != 3:
            return True, usage
        mode, raw_uid = parts[1].lower(), parts[2]
        if mode not in ("full","default") and raw_uid.lower() in ("full","default"):
            mode, raw_uid = raw_uid.lower(), parts[1]
        if mode not in ("full","default") or not re.fullmatch(r"[0-9]{1,16}",raw_uid):
            return True, usage
        uid = int(raw_uid)
        if not 1 <= uid <= MAX_UID:
            return True, usage
        chance = 100 if mode == "full" else None
        mid = message.get("message_id")
        if type(mid) is not int or mid <= 0:
            return True, "Не удалось определить ID команды. Отправь её заново."
        result = players.set_upgrade_chance(sender["id"],mid,uid,chance)
        if result["status"] == "missing":
            return True, "Игрок не найден. Сначала ему нужно открыть бота."
        if result["status"] == "conflict":
            return True, "Команда с таким ID уже обработана."
        if result["status"] == "duplicate":
            return True, "Эта команда уже обработана."
        label = "default — обычные шансы" if chance is None else "full — 100% (DEMO)"
        return True, f"Шанс апгрейда: {label}\nTelegram ID: {uid}\nИгроку нужно переоткрыть Mini App."
    usage = "Использование: /gstars TELEGRAM_ID КОЛИЧЕСТВО\nОт 1 до 2 100 000 000 тестовых звёзд за команду."
    if len(parts) != 3 or not re.fullmatch(r"[0-9]{1,16}", parts[1]) or not re.fullmatch(r"[0-9]{1,10}", parts[2]):
        return True, usage
    uid, amount = int(parts[1]), int(parts[2])
    if not 1 <= uid <= MAX_UID or not 1 <= amount <= MAX_GRANT:
        return True, usage
    mid = message.get("message_id")
    if type(mid) is not int or mid <= 0:
        return True, "Не удалось определить ID команды. Отправь её заново."
    result = players.grant_stars(sender['id'], mid, uid, amount)
    if result["status"] == "missing":
        return True, "Игрок не найден. Сначала ему нужно открыть бота."
    if result["status"] == "overflow":
        return True, "Начисление отменено: превышен допустимый общий баланс."
    if result["status"] == "conflict":
        return True, "Команда с таким ID уже обработана."
    fmt = lambda n: f"{n:,}".replace(",", " ")
    prefix = "Уже начислено ранее" if result["status"] == "duplicate" else "Начислено"
    return True, (f"{prefix}: {fmt(amount)} ⭐ (DEMO)\n"
                  f"Telegram ID: {uid}\nБаланс после начисления: {fmt(result['balance'])} ⭐\n"
                  "Для отображения нового баланса открой Mini App заново.")
