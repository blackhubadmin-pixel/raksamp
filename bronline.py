"""Fixed-list public game status using standard SA-MP information queries."""
import ipaddress
import json
import secrets
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

CONFIG = Path(__file__).with_name('servers.json')
_cache = None
_cached_at = 0.0
_lock = Lock()


class PingOnly(Exception):
    def __init__(self, latency):
        self.latency = latency


def query(ip, port):
    address = ipaddress.IPv4Address(ip)
    if not address.is_global or address.is_multicast or not 1 <= port <= 65535:
        raise ValueError('Only public IPv4 game endpoints are supported')
    prefix = b'SAMP' + address.packed + struct.pack('<H', port)
    latency = None
    ping_packet = prefix + b'p' + secrets.token_bytes(4)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((str(address), port))
        sock.settimeout(1.5)
        started = time.monotonic()
        try:
            sock.send(ping_packet)
            if sock.recv(4096) == ping_packet:
                latency = round((time.monotonic() - started) * 1000)
        except OSError:
            pass
        # A missing ping reply does not prevent a normal information query.
        header = prefix + b'i'
        sock.settimeout(3)
        try:
            sock.send(header)
            deadline = time.monotonic() + 3
            while True:
                sock.settimeout(max(0.001, deadline - time.monotonic()))
                data = sock.recv(4096)
                if len(data) >= 16 and data[:11] == header:
                    _, count, limit = struct.unpack_from('<BHH', data, 11)
                    if 0 < limit and count <= limit:
                        return count, limit
                    raise ValueError('Invalid player count')
                if time.monotonic() >= deadline:
                    raise TimeoutError('No valid information reply')
        except (OSError, ValueError):
            if latency is not None:
                raise PingOnly(latency) from None
            raise


def check(server):
    name, ip, port = server['name'], server['ip'], server['port']
    if port is None:
        return f'⚪ {name} — порт не указан', None
    try:
        count, limit = query(ip, port)
        return f'🟢 {name} — {count}/{limit}', count
    except PingOnly as e:
        return f'🟡 {name} — пинг {e.latency} мс, онлайн недоступен', None
    except (OSError, ValueError):
        return f'🔴 {name} — нет ответа', None


def build_report(results):
    lines = ['💊 ДУРКА ТЕСТА | BR ONLINE', '']
    lines += [line for line, _ in results]
    answered = [count for _, count in results if count is not None]
    lines += ['', f'👥 Общий онлайн ответивших: {sum(answered)}' if answered else '👥 Общий онлайн: нет данных',
              f'Онлайн получен: {len(answered)}/{len(results)}',
              '🟡 Пинг есть, онлайн недоступен.',
              '🔴 Нет ответа на Query, не обязательно выключен.',
              'Источник: SA-MP Query · @dyrkatesta']
    return '\n'.join(lines)


def online_report():
    global _cache, _cached_at
    with _lock:
        if _cache is not None and time.monotonic() - _cached_at < 30:
            return _cache + '\n(результат последней проверки, до 30 секунд)'
        servers = json.loads(CONFIG.read_text(encoding='utf-8'))
        with ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(check, servers))
        _cache = build_report(result)
        _cached_at = time.monotonic()
        return _cache
