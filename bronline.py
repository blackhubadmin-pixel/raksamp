"""Fixed-list public game status using standard SA-MP information queries."""
import ipaddress
import json
import logging
import subprocess
import re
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
log = logging.getLogger('bronline')


class PingOnly(Exception):
    def __init__(self, latency):
        self.latency = latency


def ping_ip(address):
    """Check ICMP reachability of the host, without a game port."""
    ip = str(address)
    try:
        result = subprocess.run(
            ['ping', '-n', '-c', '1', '-W', '2', ip],
            capture_output=True, text=True, timeout=3, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info('[BRQUERY] %s ICMP unavailable: %s', ip, type(exc).__name__)
        return False, None
    if result.returncode != 0:
        log.info('[BRQUERY] %s ICMP no reply or unavailable (exit=%s)', ip, result.returncode)
        return False, None
    match = re.search(r'time[=<]\s*(\d+(?:\.\d+)?)\s*ms', result.stdout)
    latency = round(float(match.group(1))) if match else None
    log.info('[BRQUERY] %s ICMP reply: %s ms', ip, latency)
    return True, latency


def query(ip, port):
    address = ipaddress.IPv4Address(ip)
    if not address.is_global or address.is_multicast or not 1 <= port <= 65535:
        raise ValueError('Only public IPv4 game endpoints are supported')
    reachable, latency = ping_ip(address)
    prefix = b'SAMP' + address.packed + struct.pack('<H', port)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        # A missing ping reply does not prevent a normal information query.
        header = prefix + b'i'
        sock.settimeout(3)
        try:
            sock.sendto(header, (str(address), port))
            deadline = time.monotonic() + 3
            while True:
                sock.settimeout(max(0.001, deadline - time.monotonic()))
                data, sender = sock.recvfrom(65535)
                if sender[0] == str(address) and len(data) >= 16 and data[:11] == header:
                    if sender[1] != port:
                        log.info('[BRQUERY] %s:%s info: reply from UDP port %s', ip, port, sender[1])
                    _, count, limit = struct.unpack_from('<BHH', data, 11)
                    if 0 < limit and count <= limit:
                        log.info('[BRQUERY] %s:%s info: %s/%s', ip, port, count, limit)
                        return count, limit
                    log.warning('[BRQUERY] %s:%s info: invalid counts (%s/%s)', ip, port, count, limit)
                    raise ValueError('Invalid player count')
                log.info('[BRQUERY] %s:%s info: ignored reply (%s bytes; matching header=%s; matching IP=%s)', ip, port, len(data), data[:11] == header, sender[0] == str(address))
                if time.monotonic() >= deadline:
                    raise TimeoutError('No valid information reply')
        except (OSError, ValueError) as exc:
            log.info('[BRQUERY] %s:%s info: %s (errno=%s)', ip, port, type(exc).__name__, getattr(exc, 'errno', None))
            if reachable:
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
        detail = f'пинг IP {e.latency} мс' if e.latency is not None else 'IP отвечает'
        return f'🟡 {name} — {detail}, онлайн недоступен', None
    except (OSError, ValueError):
        return f'🔴 {name} — нет ответа', None


def build_report(results):
    lines = ['Online:', '']
    lines += [line for line, _ in results]
    answered = [count for _, count in results if count is not None]
    total = str(sum(answered)) if answered else 'нет данных'
    lines += ['', f'Общий онлайн: {total}', '', '', 'tg: @dyrkatesta']
    return '\n'.join(lines)


def snapshot():
    """One cached batch for both Telegram and the web dashboard."""
    global _cache, _cached_at
    with _lock:
        if _cache is not None and time.monotonic() - _cached_at < 30:
            return _cache
        servers = json.loads(CONFIG.read_text(encoding='utf-8'))
        with ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(check, servers))
        cards = []
        for server, (line, count) in zip(servers, result):
            capacity = int(line.rsplit('/', 1)[1]) if count is not None else None
            cards.append({
                'name': server['name'], 'ip': server['ip'], 'port': server['port'],
                'players': count, 'capacity': capacity,
                'status': 'online' if count is not None else
                          'ping' if line.startswith('🟡') else 'unknown',
                'detail': line.split(' — ', 1)[-1],
            })
        total = sum(c['players'] for c in cards if c['players'] is not None)
        answered = sum(c['players'] is not None for c in cards)
        _cache = {
            'servers': cards, 'total': total if answered else None,
            'answered': answered, 'updated_at': int(time.time()),
            'report': build_report(result),
        }
        _cached_at = time.monotonic()
        return _cache


def online_report():
    return snapshot()['report']
