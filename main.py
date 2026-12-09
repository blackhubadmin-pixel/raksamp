import logging
import os
import sqlite3
import time
from pathlib import Path

import requests
from bronline import online_report

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('monitor')
BRONLINE_COOLDOWN = 5.0
_bronline_last = {}


def open_db(path):
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)')
    return db


def get_meta(db, key, default=''):
    row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def set_meta(db, key, value):
    db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, str(value)))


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
            params['reply_markup'] = {'keyboard': [[{'text':'🎮 BR Online'}]], 'resize_keyboard':True}
        return self.call('sendMessage', **params)



def handle(tg, db, update):
    msg = update.get('message', {})
    chat = msg.get('chat', {})
    if chat.get('type') != 'private':
        return
    cid = chat['id']
    text = msg.get('text', '').strip()
    command = text.split()[0].split('@')[0] if text.startswith('/') else text
    if command in ('/start', '/help'):
        tg.send(cid, 'Для проверки онлайна нажми BR Online или отправь /bronline.\n\ntg: @dyrkatesta', True)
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
    else:
        tg.send(cid, 'Для проверки онлайна отправь /bronline.', True)


def main():
    token = os.getenv('BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('Укажи BOT_TOKEN в переменных окружения хостинга.')
    path = Path(os.getenv('DB_PATH', 'monitor.sqlite3'))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = open_db(path)
    tg = Telegram(token)
    tg.call('deleteWebhook', drop_pending_updates=False)
    tg.call('setMyCommands', commands=[{'command':'start','description':'Меню'}, {'command':'bronline','description':'Онлайн серверов'}])
    log.info('Бот запущен: прямой мониторинг по запросу')
    offset = int(get_meta(db, 'offset', '0'))
    while True:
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
