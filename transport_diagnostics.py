"""Passive diagnostics for known tutorial payloads and outgoing OnFoot sync."""
import math
import struct
import time
from collections import deque
from threading import Lock


# Pinned PyRakBR: PLAYER_SYNC (0x1e), three uint16 values followed by XYZ floats.
PLAYER_SYNC_ID = 0x1E
PLAYER_SYNC_SIZE = 73


class TutorialTransportDiagnostics:
    def __init__(self):
        self.lock = Lock()
        self.records = {}
        self.cinematic = {}
        self.onfoot_count = 0
        self.onfoot_invalid = 0
        self.onfoot_last = None
        self.onfoot_samples = deque(maxlen=120)

    @staticmethod
    def timestamp():
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def mark(self, name, field, value=None):
        with self.lock:
            self.records.setdefault(name, {})[field] = self.timestamp() if value is None else value

    def cinematic_update(self, data):
        with self.lock:
            if data.get("o") == 1:
                self.cinematic = {"name": str(data.get("ur", ""))[:120], "opened_at": self.timestamp()}
            elif data.get("c") == 1:
                self.cinematic["closed_event_at"] = self.timestamp()

    def clear(self):
        with self.lock:
            self.records.clear()
            self.cinematic.clear()
            self.onfoot_count = self.onfoot_invalid = 0
            self.onfoot_last = None
            self.onfoot_samples.clear()

    def snapshot(self):
        with self.lock:
            return {"packets": {key: dict(value) for key, value in self.records.items()},
                    "cinematic_events": dict(self.cinematic),
                    "onfoot": {"count": self.onfoot_count, "invalid": self.onfoot_invalid,
                               "last": self.onfoot_last, "samples": list(self.onfoot_samples)}}

    def _observe_onfoot(self, entry):
        payload = entry.get("original_payload")
        if not payload or payload[0] != PLAYER_SYNC_ID:
            return
        if len(payload) != PLAYER_SYNC_SIZE:
            self.onfoot_invalid += 1
            return
        position = struct.unpack_from("<fff", payload, 7)
        if not all(math.isfinite(value) for value in position):
            self.onfoot_invalid += 1
            return
        self.onfoot_count += 1
        sample = {"utc": self.timestamp(), "position": list(position),
                  "number": entry.get("message_number"), "reliability": entry.get("reliability"),
                  "count": self.onfoot_count}
        self.onfoot_last = sample
        if not self.onfoot_samples or self.onfoot_samples[-1]["utc"] != sample["utc"]:
            self.onfoot_samples.append(sample)
        else:
            self.onfoot_samples[-1] = sample

    def attach(self, protocol, payloads):
        previous_sent = protocol.on_send_packet
        previous_ack = protocol._remove_pending

        def sent(data, meta):
            with self.lock:
                for entry in meta.get("entries", ()):
                    if meta.get("kind") == "datagram" and not meta.get("is_resend"):
                        self._observe_onfoot(entry)
                    name = payloads.get(entry.get("original_payload"))
                    if name is None:
                        continue
                    number = entry.get("message_number")
                    record = self.records.setdefault(name, {})
                    if meta.get("is_resend"):
                        if record.get("message_number") == number and "transport_at" in record:
                            record["resends"] += 1
                        continue
                    record.update(transport_at=self.timestamp(), message_number=number,
                                  reliability=entry.get("reliability"), resends=0, ack_at=None)
            if previous_sent is not None:
                previous_sent(data, meta)

        def ack(number):
            was_pending = number in protocol.pending_acks
            result = previous_ack(number)
            if was_pending:
                with self.lock:
                    for record in self.records.values():
                        if record.get("message_number") == number and "transport_at" in record and not record.get("ack_at"):
                            record["ack_at"] = self.timestamp()
            return result

        protocol.on_send_packet = sent
        protocol._remove_pending = ack
