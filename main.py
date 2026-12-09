import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from bronline import online_report

SOURCE = 'https://www.gs4u.net/ru/all/name-BLACK%20RUSSIA/page-1'
CHANNEL = os.getenv('CHANNEL_ID', '').strip()
INTERVAL = max(60, int(os.getenv('CHECK_INTERVAL', '120')))
TZ = ZoneInfo('Europe/Moscow')
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('monitor')
BRONLINE_COOLDOWN = 5.0
_bronline_last = {}


def parse_servers(html):
    soup = BeautifulSoup(html, 'html.parser')
    result = {}
    for tr in soup.select('tr'):
        cells = [' '.join(td.stripped_strings) for td in tr.find_all('td', recursive=False)]
        if not any(re.sub(r'\s+', ' ', c).strip().casefold() == 'black russia | test' for c in cells):
            continue
        text = ' '.join(cells)
        address = re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}:\d{1,5}\b', text)
        players = re.search(r'\b(\d+)\s*/\s*(\d+)\b', text)
        if address and players:
            count, capacity = map(int, players.groups())
            if capacity > 0 and 0 <= count <= capacity:
                result[address.group()] = (count, capacity)
    if not result:
        raise ValueError('Нет распознанных строк TEST; возможно, изменилась страница GS4U')
    return result


def read_monitor():
    r = requests.get(SOURCE, timeout=20, headers={'User-Agent': 'dyrkatesta-monitor/1.0 (public game status)'})
    r.raise_for_status()
    return parse_servers(r.text)


def open_db(path):
    db = sqlite3.connect(path)
    db.executescript('''CREATE TABLE IF NOT EXISTS servers(address TEXT PRIMARY KEY, players INTEGER, capacity INTEGER, missed INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS subscribers(chat_id INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);''')
    return db


def get_meta(db, key, default=''):
    row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def set_meta(db, key, value):
    db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, str(value)))


def update_snapshot(db, snapshot):
    previous = {a:(p,c,m) for a,p,c,m in db.execute('SELECT address,players,capacity,missed FROM servers')}
    initialized = bool(get_meta(db, 'updated'))
    events = []
    with db:
        for a,(p,c) in snapshot.items():
            old = previous.get(a)
            if initialized and old is None:
                events.append(f'🆕 Новый сервер в мониторинге: {a} — {p}/{c}')
            elif old and old[2] >= 2:
                events.append(f'🔄 Снова виден в мониторинге: {a} — {p}/{c}')
            elif old and old[0] == 0 and p > 0:
                events.append(f'🟢 Появились игроки: {a} — {p}/{c}')
            elif old and old[0] > 0 and p == 0:
                events.append(f'⚪ Онлайн упал до нуля: {a}')
            db.execute('INSERT OR REPLACE INTO servers VALUES (?,?,?,0)', (a,p,c))
        for a,(_,_,missed) in previous.items():
            if a not in snapshot:
                db.execute('UPDATE servers SET missed=missed+1 WHERE address=?', (a,))
                if missed == 1:
                    events.append(f'⚠️ {a} отсутствует в двух обновлениях GS4U (не обязательно выключен).')
        set_meta(db, 'updated', int(time.time()))
        set_meta(db, 'error', '')
    return events


def report(db):
    updated = get_meta(db, 'updated')
    if not updated:
        return 'Данные пока недоступны. Попробуй позже.\nИсточник: GS4U'
    rows = list(db.execute('SELECT address,players,capacity,missed FROM servers ORDER BY address'))
    lines = ['💊 ДУРКА ТЕСТА | МОНИТОРИНГ', '']
    total = 0
    for a,p,c,m in rows:
        if m:
            lines.append(f'❔ {a} — нет свежих данных')
        else:
            total += p
            lines.append(f'{"🟢" if p else "⚪"} {a} — {p}/{c}')
    stamp = datetime.fromtimestamp(int(updated), timezone.utc).astimezone(TZ).strftime('%d.%m.%Y %H:%M МСК')
    lines += ['', f'👥 Общий онлайн: {total}', f'🕒 Данные получены: {stamp}', 'Источник: GS4U · @dyrkatesta']
    if get_meta(db, 'error') or time.time() - int(updated) > INTERVAL * 3:
        lines.append('⚠️ Данные могут быть устаревшими.')
    return '\n'.join(lines)


class Telegram:
    def __init__(self, token):
        self.base = f'https://api.telegram.org/bot{token}/'
        self.session = requests.Session()

    def call(self, method, **params):
        try:
            r = self.session.post(self.base + method, json=params, timeout=35)
            data = r.json()
        except (requests.RequestException, ValueError):
            # Не выводим URL с токеном в журнал.
            raise RuntimeError('Ошибка связи с Telegram') from None
        if not data.get('ok'):
            raise RuntimeError(f'Telegram API: {data.get("error_code", "unknown")}')
        return data['result']

    def send(self, chat, message, keyboard=False):
        params = dict(chat_id=chat, text=message, link_preview_options={'is_disabled': True})
        if keyboard:
            params['reply_markup'] = {'keyboard': [[{'text':'📊 Онлайн'}, {'text':'🎮 BR Online'}],[{'text':'🔔 Подписаться'}, {'text':'🔕 Отписаться'}]], 'resize_keyboard':True}
        return self.call('sendMessage', **params)


def broadcast(tg, db, events):
    if not events:
        return
    message = '💊 ДУРКА ТЕСТА | ИЗМЕНЕНИЯ\n\n' + '\n'.join(events) + '\n\nИсточник: GS4U · @dyrkatesta'
    recipients = {row[0] for row in db.execute('SELECT chat_id FROM subscribers')}
    if CHANNEL:
        recipients.add(CHANNEL)
    for chat in recipients:
        try:
            tg.send(chat, message)
        except RuntimeError as e:
            if str(e).endswith('403') and isinstance(chat, int):
                with db:
                    db.execute('DELETE FROM subscribers WHERE chat_id=?', (chat,))
            log.warning('Уведомление не отправлено: %s', e)
        time.sleep(0.06)


def handle(tg, db, update):
    msg = update.get('message', {})
    chat = msg.get('chat', {})
    if chat.get('type') != 'private':
        return
    cid = chat['id']
    text = msg.get('text', '').strip()
    command = text.split()[0].split('@')[0] if text.startswith('/') else text
    if command in ('/start','/help'):
        tg.send(cid, '💊 Добро пожаловать в мониторинг @dyrkatesta!\n\n📊 Онлайн — список серверов GS4U.\n🎮 BR Online (/bronline) — прямой Query заданного списка.\n🔔 Подписаться — уведомления об изменениях.\n🔕 Отписаться — отключить уведомления.\n\nДанные из GS4U; нулевой онлайн не означает, что сервер закрыт.', True)
    elif command in ('/bronline', '🎮 BR Online'):
        now = time.monotonic()
        for user_id, last in list(_bronline_last.items()):
            if now - last >= BRONLINE_COOLDOWN:
                del _bronline_last[user_id]
        if cid in _bronline_last:
            return
        try:
            tg.send(cid, online_report(), True)
        finally:
            _bronline_last[cid] = time.monotonic()
    elif command in ('/online', '📊 Онлайн'):
        tg.send(cid, report(db), True)
    elif command in ('/subscribe','🔔 Подписаться'):
        with db:
            db.execute('INSERT OR IGNORE INTO subscribers VALUES (?)', (cid,))
        tg.send(cid, '🔔 Уведомления включены.', True)
    elif command in ('/stop','/unsubscribe','🔕 Отписаться'):
        with db:
            db.execute('DELETE FROM subscribers WHERE chat_id=?', (cid,))
        tg.send(cid, '🔕 Уведомления отключены.', True)
    else:
        tg.send(cid, 'Выбери действие в меню.', True)


def main():
    token = os.getenv('BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('Укажи BOT_TOKEN в переменных окружения хостинга.')
    path = Path(os.getenv('DB_PATH', 'monitor.sqlite3'))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = open_db(path)
    tg = Telegram(token)
    tg.call('deleteWebhook', drop_pending_updates=False)
    tg.call('setMyCommands', commands=[{'command':'start','description':'Меню'}, {'command':'online','description':'Онлайн GS4U'}, {'command':'bronline','description':'Прямая проверка списка серверов'}, {'command':'subscribe','description':'Включить уведомления'}, {'command':'stop','description':'Отключить уведомления'}])
    log.info('Бот запущен, интервал %d сек.', INTERVAL)
    offset = int(get_meta(db, 'offset', '0'))
    next_check = 0
    while True:
        if time.monotonic() >= next_check:
            try:
                snapshot = read_monitor()
                broadcast(tg, db, update_snapshot(db, snapshot))
                log.info('Серверов в мониторинге: %d', len(snapshot))
            except (requests.RequestException, ValueError) as e:
                with db:
                    set_meta(db, 'error', '1')
                log.warning('GS4U недоступен: %s', type(e).__name__)
            next_check = time.monotonic() + INTERVAL
        try:
            updates = tg.call('getUpdates', offset=offset, timeout=20, allowed_updates=['message'])
            for update in updates:
                try:
                    handle(tg, db, update)
                except RuntimeError as e:
                    log.warning('Ошибка обработки сообщения: %s', e)
                offset = update['update_id'] + 1
                with db:
                    set_meta(db, 'offset', offset)
        except RuntimeError as e:
            log.warning('%s', e)
            time.sleep(5)


if __name__ == '__main__':
    main()
