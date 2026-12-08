"""Opt-in controller for separately deployed, authorized test nodes."""
import asyncio
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
from urllib.parse import urlsplit

import httpx

import rakbot

MAX_TOTAL = 100
log = logging.getLogger(__name__)


class QuietProgress:
    text = ""

    async def edit_text(self, text, **kwargs):
        self.text = text


class Cluster:
    def __init__(self, shared, snapshot, limit, run_batch, cancel_launch, stop_process):
        self.shared = shared
        self.snapshot = snapshot
        self.limit = limit
        self.run_batch = run_batch
        self.cancel_launch = cancel_launch
        self.stop_process = stop_process
        self.role = os.getenv("CLUSTER_ROLE", "").strip().lower()
        self.key = os.getenv("CLUSTER_KEY", "")
        self.urls = []
        self.accounts = []
        self.endpoint = None
        self.runner = None
        self.stopping = None
        self.run_id = None
        if not self.role:
            return
        if self.role not in ("master", "worker") or len(self.key) < 32 or not self.key.isascii():
            raise ValueError("Invalid CLUSTER_ROLE or CLUSTER_KEY (min 32 ASCII characters)")
        endpoint = os.getenv("CLUSTER_TEST_ENDPOINT", "").strip()
        if endpoint:
            host, port = endpoint.rsplit(":", 1)
            address = ipaddress.IPv4Address(host)
            if address.is_multicast or address.is_unspecified or not 1 <= int(port) <= 65535:
                raise ValueError("Invalid CLUSTER_TEST_ENDPOINT")
            self.endpoint = (str(address), int(port))
        self.version = int(os.getenv("CLUSTER_TEST_VERSION", "1547"))
        if self.version not in rakbot.CLIENT_VERSIONS:
            raise ValueError("Invalid CLUSTER_TEST_VERSION")
        records = json.loads(os.getenv("CLUSTER_TEST_ACCOUNTS", "[]"))
        if not isinstance(records, list) or len(records) > MAX_TOTAL:
            raise ValueError("CLUSTER_TEST_ACCOUNTS must be a list of at most 100 records")
        seen = set()
        for item in records:
            if not isinstance(item, dict) or not self.endpoint:
                raise ValueError("Test accounts require a fixed CLUSTER_TEST_ENDPOINT")
            nick, password = item.get("nick"), item.get("password")
            if not isinstance(nick, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,24}", nick) or nick.casefold() in seen:
                raise ValueError("Invalid or duplicate test nickname")
            if password is None:
                if not rakbot.profile_path(*self.endpoint, nick).is_file():
                    raise ValueError("Missing saved test account")
            elif not isinstance(password, str) or not password or len(password) > 128:
                raise ValueError("Invalid test account password")
            self.accounts.append((nick, password))
            seen.add(nick.casefold())
        if self.role == "master":
            for value in os.getenv("CLUSTER_WORKERS", "").split(","):
                value = value.strip().rstrip("/")
                if not value:
                    continue
                parsed = urlsplit(value)
                if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                        or parsed.path or parsed.query or parsed.fragment):
                    raise ValueError("CLUSTER_WORKERS requires HTTPS origins")
                if value not in self.urls:
                    self.urls.append(value)
            if len(self.urls) > 4:
                raise ValueError("Maximum four remote nodes")

    def status(self):
        entries = self.shared.get("bots", {})
        active = sum(entry["process"].poll() is None for entry in entries.values())
        task = self.shared.get("launch_task")
        busy = bool(task and not task.done()) or bool(self.stopping and not self.stopping.done())
        snapshot = self.snapshot(self.shared)
        slots = min(self.limit(), MAX_TOTAL, len(self.accounts), snapshot[-1]) if snapshot is not None else 0
        return {
            "active": active, "busy": busy,
            "used": snapshot[0] if snapshot else None,
            "limit": snapshot[1] if snapshot else None,
            "slots": max(0, slots) if not active and not busy and self.endpoint else 0,
            "endpoint": f"{self.endpoint[0]}:{self.endpoint[1]}" if self.endpoint else None,
            "version": getattr(self, "version", None),
            "run_id": self.run_id,
            "queued": max(0, self.shared.get("batch_total", 0) - self.shared.get("batch_attempted", 0)) if busy else 0,
        }

    def start_local(self, count, run_id):
        if type(count) is not int or count < 1 or count > self.status()["slots"]:
            raise ValueError("Node is busy or lacks test accounts/RAM")
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{24}", run_id):
            raise ValueError("Invalid run ID")
        self.shared["bots"].clear()
        self.shared.update(batch=secrets.token_hex(4), batch_total=count, batch_attempted=0, stop_launch=False)
        self.run_id = run_id
        ip, port = self.endpoint
        self.shared["launch_task"] = asyncio.create_task(
            self.run_batch(self.shared, list(self.accounts[:count]), ip, port, "existing", QuietProgress(), self.version)
        )
        return {"accepted": count, "run_id": run_id}

    def stop_local(self, run_id):
        if not self.run_id or self.run_id != run_id:
            return {"accepted": False}
        self.shared["stop_launch"] = True
        if self.stopping is None or self.stopping.done():
            self.stopping = asyncio.create_task(self._finish_stop())
        return {"accepted": True}

    async def _finish_stop(self):
        await self.cancel_launch(self.shared)
        await asyncio.gather(*(self.stop_process(entry) for entry in self.shared["bots"].values()))
        self.run_id = None

    def list_accounts(self):
        accounts = []
        for number, entry in sorted(self.shared.get("bots", {}).items()):
            if type(number) is not int or not 1 <= number <= 999999999:
                continue
            details = self.account_snapshot(entry)
            accounts.append({"number": number, "nick": str(entry.get("nick", ""))[:40],
                             "active": entry["process"].poll() is None,
                             "state": str(details.get("state", "connecting"))[:80]})
        return {"batch": self.shared.get("batch"), "accounts": accounts}

    @staticmethod
    def account_snapshot(entry):
        try:
            value = json.loads(entry["status"].read_text())
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def find_account(self, batch, number):
        if batch != self.shared.get("batch") or not re.fullmatch(r"[0-9]{1,9}", number):
            return None
        return self.shared.get("bots", {}).get(int(number))

    def account_details(self, number, entry):
        details = self.account_snapshot(entry)
        character = details.get("character")
        if not isinstance(character, dict):
            character = {}
        # Only expose selected fields; never return profile files, credentials or arbitrary interface JSON.
        events = details.get("events", [])
        if not isinstance(events, list):
            events = []
        return {
            "number": int(number), "nick": str(entry.get("nick", ""))[:40],
            "endpoint": str(entry.get("endpoint", ""))[:80],
            "active": entry["process"].poll() is None,
            "state": details.get("state", "connecting"),
            "client_version": details.get("client_version"),
            "tutorial": details.get("tutorial"),
            "promo_sent_count": details.get("promo_sent_count"),
            "position": details.get("position"),
            "character": {key: character.get(key) for key in ("position", "health", "armour", "money", "skin", "interior", "sync")},
            "repeat_active": rakbot.repeat_busy(entry["status"]),
            "events": [str(item)[:300] for item in events[-12:] if isinstance(item, str)],
        }

    async def serve(self):
        if self.role != "worker":
            return

        # Only workers expose an HTTP server; Master does not need aiohttp.
        from aiohttp import web

        @web.middleware
        async def auth(request, handler):
            supplied = request.headers.get("Authorization", "")
            if not hmac.compare_digest(supplied.encode("utf-8"), ("Bearer " + self.key).encode("ascii")):
                return web.json_response({"error": "unauthorized"}, status=401)
            return await handler(request)

        async def status(request):
            return web.json_response(self.status())

        async def start(request):
            try:
                payload = await request.json()
                if not isinstance(payload, dict):
                    raise ValueError()
                if payload.get("endpoint") != self.status()["endpoint"] or payload.get("version") != self.version:
                    raise ValueError()
                return web.json_response(self.start_local(payload.get("count"), payload.get("run_id")))
            except (ValueError, TypeError):
                return web.json_response({"error": "Invalid request or insufficient capacity"}, status=409)

        async def stop(request):
            try:
                payload = await request.json()
                if not isinstance(payload, dict):
                    raise ValueError()
                return web.json_response(self.stop_local(payload.get("run_id")))
            except (ValueError, TypeError):
                return web.json_response({"error": "Invalid request"}, status=400)

        async def accounts(request):
            return web.json_response(self.list_accounts(), headers={"Cache-Control": "no-store"})

        async def account(request):
            number = request.match_info["number"]
            entry = self.find_account(request.match_info["batch"], number)
            if entry is None:
                return web.json_response({"error": "Stale account"}, status=404)
            return web.json_response(self.account_details(number, entry), headers={"Cache-Control": "no-store"})

        async def account_stop(request):
            entry = self.find_account(request.match_info["batch"], request.match_info["number"])
            if entry is None:
                return web.json_response({"error": "Stale account"}, status=404)
            await self.stop_process(entry)
            return web.json_response({"accepted": entry["process"].poll() is not None})

        async def account_repeat_stop(request):
            entry = self.find_account(request.match_info["batch"], request.match_info["number"])
            if entry is None or entry["process"].poll() is not None:
                return web.json_response({"error": "Stale account"}, status=404)
            if not rakbot.repeat_status(entry["status"]).get("supported"):
                return web.json_response({"error": "Unsupported worker"}, status=409)
            rakbot.write_json_atomic(entry["status"].with_name("repeat_request.json"), {"stop": True})
            return web.json_response({"accepted": True})

        app = web.Application(middlewares=[auth], client_max_size=4096)
        app.add_routes([web.get("/cluster/status", status), web.post("/cluster/start", start), web.post("/cluster/stop", stop),
                        web.get("/cluster/accounts", accounts),
                        web.get("/cluster/accounts/{batch}/{number}", account),
                        web.post("/cluster/accounts/{batch}/{number}/stop", account_stop),
                        web.post("/cluster/accounts/{batch}/{number}/repeat_stop", account_repeat_stop)])
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "0.0.0.0", int(os.getenv("PORT", "8000"))).start()

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
        if self.stopping and not self.stopping.done():
            await self.stopping

    async def request(self, url, action, payload=None):
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
                response = await client.request("GET" if payload is None else "POST",
                                                url + "/cluster/" + action, json=payload,
                                                headers={"Authorization": "Bearer " + self.key})
                response.raise_for_status()
                result = response.json()
                return result if isinstance(result, dict) else None
        except (httpx.HTTPError, ValueError):
            return None

    async def nodes(self):
        remote = await asyncio.gather(*(self.request(url, "status") for url in self.urls))
        return [(None, self.status())] + list(zip(self.urls, remote))

    async def summary(self):
        rows = await self.nodes()
        lines = ["Контейнеры:"]
        used = total = active = slots = 0
        for i, (url, state) in enumerate(rows, 1):
            if not state:
                lines.append(f"#{i}: недоступен")
                continue
            ram = "RAM неизвестна"
            if type(state.get("used")) is int and type(state.get("limit")) is int:
                used += state["used"]
                total += state["limit"]
                ram = f"{state['used']/1048576:.1f}/{state['limit']/1048576:.0f} МиБ"
            count = state.get("active", 0)
            free = state.get("slots", 0)
            if type(count) is not int or type(free) is not int:
                lines.append(f"#{i}: неверный ответ")
                continue
            active += count
            slots += free
            lines.append(f"#{i}: {ram}; клиентов {count}; доступных тестовых мест {free}; очередь {state.get('queued', 0)}")
        lines.append(f"Итого: {active} клиентов; RAM видимых контейнеров {used/1048576:.1f}/{total/1048576:.0f} МиБ")
        lines.append(f"Доступно тестовых мест: до {min(MAX_TOTAL, slots)} (при отдельном лимите каждого контейнера).")
        return "\n".join(lines)

    async def launch_group(self, count):
        if self.role != "master" or not self.endpoint:
            return "На Master требуется CLUSTER_TEST_ENDPOINT."
        rows = await self.nodes()
        endpoint = self.status()["endpoint"]
        choices = [(url, min(MAX_TOTAL, state["slots"])) for url, state in rows
                   if state and state.get("endpoint") == endpoint and state.get("version") == self.version
                   and type(state.get("slots")) is int and state["slots"] > 0]
        if not 1 <= count <= MAX_TOTAL or sum(slots for _, slots in choices) < count:
            return "Недостаточно готовых тестовых аккаунтов или RAM. Откройте статус узлов."
        run_id = secrets.token_hex(12)
        plan = []
        for url, slots in choices:
            take = min(count, slots)
            if take:
                plan.append((url, take))
                count -= take
            if count == 0:
                break
        accepted = 0
        for url, take in plan:
            try:
                result = self.start_local(take, run_id) if url is None else await self.request(
                    url, "start", {"count": take, "run_id": run_id, "endpoint": endpoint, "version": self.version}
                )
            except ValueError:
                result = None
            if not result or result.get("accepted") != take:
                # A timed-out POST could have reached the node. Stop all nodes in the plan.
                for target, _ in plan:
                    if target is None:
                        self.stop_local(run_id)
                    else:
                        await self.request(target, "stop", {"run_id": run_id})
                return f"Узел не подтвердил запуск. Переданы запросы отмены; проверьте состояние всех узлов."
            accepted += take
        return f"Запуск поставлен в очередь: {accepted} тестовых клиентов на {len(plan)} узлах."

    async def stop_group(self):
        rows = await self.nodes()
        requests = []
        for url, state in rows:
            if state and isinstance(state.get("run_id"), str):
                if url is None:
                    self.stop_local(state["run_id"])
                else:
                    requests.append(self.request(url, "stop", {"run_id": state["run_id"]}))
        results = await asyncio.gather(*requests)
        failures = sum(state is None for _, state in rows) + sum(not r or not r.get("accepted") for r in results)
        return "Запросы остановки тестовых очередей переданы." + (f" Узлов без подтверждения: {failures}." if failures else "")
