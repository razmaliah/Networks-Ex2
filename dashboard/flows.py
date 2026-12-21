"""Flows and per-flow features (dashboard v2, assignment 2 part C).

A flow is one bidirectional conversation, identified by its 5-tuple:
    (transport protocol, IP A, port A, IP B, port B)
Packets in both directions belong to the same flow. Only TCP and UDP packets form flows here, because only they
have ports (ICMP / ARP / IGMP have none).

TCP port reuse: a SYN (without ACK) on a 5-tuple whose current flow already ended (a FIN or RST was seen) starts a
NEW flow. Example: in scenario 3 of our captures the proxy retries connect() to the stopped server five times from
the same source port; every attempt is SYN -> RST, and Wireshark shows five TCP streams, so do we.

Client and server: the client is the side that sent the SYN without ACK. If the capture started after the
handshake, the receiver of a SYN-ACK is the client; with neither (UDP, or a TCP flow already open), the sender of
the first packet is the client.

Features are computed on the first FEATURE_WINDOW (30) packets of the flow:
    size       frame length in bytes (as Wireshark's Length column; on loopback it includes the 4-byte header)
    direction  +1 client -> server, -1 server -> client
    IAT        seconds since the previous packet of the flow; 0 for the first packet
A flow with fewer packets is padded with 0 in all three lists (0 is never a real direction, so the padding is
easy to tell apart), and `real_packets` says how many entries are real.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from typing import Any, Optional

from models import Packet

FEATURE_WINDOW = 30
CLIENT_TO_SERVER = 1
SERVER_TO_CLIENT = -1
PADDING = 0


@dataclass
class Flow:
    index: int  # 1-based, in order of the flow's first packet
    transport: str  # "TCP" or "UDP"
    client_ip: str
    client_port: int
    server_ip: str
    server_port: int
    client_found_by: str  # how the client side was identified (see the module docstring)
    packets: list[Packet] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.packets[0].timestamp

    @property
    def end(self) -> float:
        return self.packets[-1].timestamp

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def total_bytes(self) -> int:
        return sum(p.length for p in self.packets)

    def direction(self, packet: Packet) -> int:
        return CLIENT_TO_SERVER if (packet.src_ip, packet.src_port) == (self.client_ip, self.client_port) \
            else SERVER_TO_CLIENT

    def label(self) -> str:
        return f"{self.transport} {self.client_ip}:{self.client_port} → {self.server_ip}:{self.server_port}"


# ------------------------------------------------------------------ grouping

def _is_syn(packet: Packet) -> bool:
    return "SYN" in packet.tcp_flags and "ACK" not in packet.tcp_flags


def _ended(packets: list[Packet]) -> bool:
    return any("FIN" in p.tcp_flags or "RST" in p.tcp_flags for p in packets)


def build_flows(packets: list[Packet]) -> list[Flow]:
    """Groups TCP / UDP packets into flows (see the module docstring for the rules)."""
    groups: list[list[Packet]] = []
    current: dict[tuple, list[Packet]] = {}  # 5-tuple -> packets of the flow that is open on it now
    for packet in packets:
        if packet.transport not in ("TCP", "UDP") or packet.src_port is None or packet.src_ip is None:
            continue
        ends = sorted([(packet.src_ip, packet.src_port), (packet.dst_ip, packet.dst_port)])
        key = (packet.transport, *ends)
        group = current.get(key)
        if group is None or (packet.transport == "TCP" and _is_syn(packet) and _ended(group)):
            group = []
            groups.append(group)
            current[key] = group
        group.append(packet)
    return [_make_flow(i, group) for i, group in enumerate(groups, start=1)]


def _make_flow(index: int, packets: list[Packet]) -> Flow:
    first = packets[0]
    client, found_by = (first.src_ip, first.src_port), "first packet"
    syn = next((p for p in packets if _is_syn(p)), None)
    syn_ack = next((p for p in packets if "SYN" in p.tcp_flags and "ACK" in p.tcp_flags), None)
    if syn is not None:
        client, found_by = (syn.src_ip, syn.src_port), "SYN"
    elif syn_ack is not None:
        client, found_by = (syn_ack.dst_ip, syn_ack.dst_port), "SYN-ACK"
    server = (first.dst_ip, first.dst_port) if (first.src_ip, first.src_port) == client else (first.src_ip, first.src_port)
    return Flow(index, first.transport, client[0], client[1], server[0], server[1], found_by, packets)


# ------------------------------------------------------------------ basic features

def basic_features(flow: Flow, window: int = FEATURE_WINDOW) -> dict[str, Any]:
    """The basic feature set of section 12, on the first `window` packets (padded with 0, see the docstring)."""
    head = flow.packets[:window]
    sizes = [p.length for p in head]
    directions = [flow.direction(p) for p in head]
    iats = [0.0] + [b.timestamp - a.timestamp for a, b in zip(head, head[1:])]
    padding = window - len(head)
    c2s = [p for p in head if flow.direction(p) == CLIENT_TO_SERVER]
    s2c = [p for p in head if flow.direction(p) == SERVER_TO_CLIENT]
    return {
        "real_packets": len(head),
        "sizes": sizes + [PADDING] * padding,
        "directions": directions + [PADDING] * padding,
        "iats": iats + [0.0] * padding,
        "frames": [p.number for p in head],
        "packets_c2s": len(c2s),
        "packets_s2c": len(s2c),
        "bytes_c2s": sum(p.length for p in c2s),
        "bytes_s2c": sum(p.length for p in s2c),
        "duration": head[-1].timestamp - head[0].timestamp,
    }


# ------------------------------------------------------------------ extra features

@dataclass
class Feature:
    key: str
    label: str  # Hebrew, for the dashboard
    value: Any  # number, text, or None when it does not apply to this flow
    what: str  # what the feature describes
    why: str  # why it may help classify traffic


def extra_features(flow: Flow, window: int = FEATURE_WINDOW) -> list[Feature]:
    """Our own features (section 13), on the same first `window` packets as the basic set."""
    head = flow.packets[:window]
    directions = [flow.direction(p) for p in head]
    gaps = [b.timestamp - a.timestamp for a, b in zip(head, head[1:])]
    payload_c2s = sum(len(p.payload) for p in head if flow.direction(p) == CLIENT_TO_SERVER)
    payload_total = sum(len(p.payload) for p in head)
    app = application_messages(flow, head)

    features = [
        Feature("direction_changes", "מספר שינויי כיוון",
                sum(1 for a, b in zip(directions, directions[1:]) if a != b),
                "כמה פעמים חבילה הולכת בכיוון הפוך מהחבילה שלפניה.",
                "שיחת בקשה–תשובה (כמו calc) מחליפה כיוון כמעט בכל חבילה, והורדה של קובץ גדול כמעט לא מחליפה."),
        Feature("max_burst", "ה-burst הארוך ביותר", _longest_run(directions),
                "המספר הגדול ביותר של חבילות רצופות באותו כיוון.",
                "burst ארוך מצביע על העברת נתונים בכמות (הורדה, וידאו); בפרוטוקול קצר כמו שלנו הוא 1–2."),
        Feature("client_payload_share", "חלק הלקוח בנתוני האפליקציה",
                round(payload_c2s / payload_total, 3) if payload_total else None,
                "בתי payload (בלי כותרות) מהלקוח, חלקי כל בתי ה-payload ב-flow. 1 = רק הלקוח שלח נתונים.",
                "מבחין בין העלאה (קרוב ל-1), הורדה (קרוב ל-0) ושיחה מאוזנת (כ-0.5)."),
        Feature("empty_packet_share", "חלק החבילות בלי payload",
                round(sum(1 for p in head if not p.payload) / len(head), 3),
                "חבילות בקרה בלבד (SYN, ACK, FIN, RST) חלקי כל החבילות.",
                "ב-flow קצר רוב החבילות הן בקרה של TCP; ב-flow שמעביר הרבה נתונים החלק הזה קטן."),
        Feature("iat_mean_ms", "IAT ממוצע (ms)", round(statistics.mean(gaps) * 1000, 3) if gaps else None,
                "הזמן הממוצע בין חבילות עוקבות.",
                "תעבורה אוטומטית מהירה וקצובה; לקוח שמשתמש מקליד בו יוצר פערים של שניות."),
        Feature("iat_std_ms", "סטיית תקן של IAT (ms)", round(statistics.pstdev(gaps) * 1000, 3) if gaps else None,
                "עד כמה הזמנים בין החבילות משתנים.",
                "סטייה גדולה = הפסקות לא סדירות (אדם בתפריט); סטייה קטנה = קצב קבוע (סטרימינג, תוכנה)."),
    ]
    if flow.transport == "TCP":
        features.append(Feature("tcp_state", "מצב חיבור ה-TCP", _tcp_state(flow, head),
                                "האם הייתה לחיצת יד מלאה, ואיך החיבור הסתיים (FIN, RST, או נשאר פתוח).",
                                "חיבור שנדחה (SYN ומיד RST) מעיד על שירות שלא זמין או על סריקת פורטים."))
    features += [
        Feature("app_requests", "בקשות JSON (calc / gpt)", app["requests_text"] if app else None,
                "כמה בקשות של הפרוטוקול שלנו עברו ב-flow, לפי mode. מחושב רק כשה-payload הוא שורות JSON.",
                "סוג הבקשה (חישוב או GPT) הוא בדיוק מה שמסווג רוצה לדעת, והוא גלוי כי התעבורה לא מוצפנת."),
        Feature("app_repeated_requests", "בקשות חוזרות", app["repeated"] if app else None,
                "בקשות עם mode ו-data שכבר הופיעו קודם באותו flow.",
                "בקשות חוזרות הן מה שמטמון מנצל; הרבה חזרות = מקום לחסוך פניות לשרת."),
        Feature("app_errors", "תשובות שגיאה (ok: false)", app["errors"] if app else None,
                "כמה תשובות של השרת או הפרוקסי היו שגיאה.",
                "מבחין בין שימוש תקין לבין קלט שגוי או שרת שלא זמין."),
        Feature("app_proxy_cache", "proxy_cache בתשובות", app["proxy_cache_text"] if app else None,
                "מספר התשובות שסומנו hit / miss / bypass ע\"י הפרוקסי.",
                "מראה אם ה-flow הוא מול הפרוקסי (יש סימון) או ישירות מול השרת (אין), וכמה מהתשובות הגיעו מהמטמון."),
    ]
    return features


def _longest_run(values: list[int]) -> int:
    best = run = 0
    previous = None
    for value in values:
        run = run + 1 if value == previous else 1
        best, previous = max(best, run), value
    return best


def _tcp_state(flow: Flow, packets: list[Packet]) -> str:
    syn = any(_is_syn(p) for p in packets)
    syn_ack = any("SYN" in p.tcp_flags and "ACK" in p.tcp_flags for p in packets)
    rst = any("RST" in p.tcp_flags for p in packets)
    fin = any("FIN" in p.tcp_flags for p in packets)
    if syn and not syn_ack and rst:
        return "נדחה: SYN ונענה ב-RST"
    opened = "לחיצת יד מלאה" if syn and syn_ack else "בלי לחיצת יד בהקלטה"
    closed = "נסגר ב-RST" if rst else "נסגר ב-FIN" if fin else "פתוח בסוף ההקלטה"
    return f"{opened}, {closed}"


def application_messages(flow: Flow, packets: list[Packet]) -> Optional[dict]:
    """Reads the payload as our protocol (one JSON object per line). Returns None if it is not JSON lines."""
    streams = {CLIENT_TO_SERVER: b"", SERVER_TO_CLIENT: b""}
    for packet in packets:
        streams[flow.direction(packet)] += packet.payload
    if not any(streams.values()):
        return {"requests_text": "אין payload", "repeated": None, "errors": None, "proxy_cache_text": None}
    messages = {}
    for direction, data in streams.items():
        lines = [line for line in data.split(b"\n")[:-1] if line.strip()]  # the part after the last \n is incomplete
        try:
            messages[direction] = [json.loads(line) for line in lines]
        except (ValueError, UnicodeDecodeError):
            return None
    requests = [m for m in messages[CLIENT_TO_SERVER] if isinstance(m, dict) and "mode" in m]
    responses = [m for m in messages[SERVER_TO_CLIENT] if isinstance(m, dict) and "ok" in m]
    if not requests and not responses:
        return None
    # The payload comes from the capture, so any JSON can show up: mode may be a list, meta a number, etc.
    # Values are turned into strings before they are used as dictionary keys, so odd messages are counted,
    # not crashed on.
    seen, repeated, modes = set(), 0, {}
    for request in requests:
        key = json.dumps({"mode": request.get("mode"), "data": request.get("data")}, sort_keys=True)
        repeated += key in seen
        seen.add(key)
        mode = str(request.get("mode"))
        modes[mode] = modes.get(mode, 0) + 1
    marks: dict[str, int] = {}
    for response in responses:
        meta = response.get("meta")
        mark = meta.get("proxy_cache") if isinstance(meta, dict) else None
        if mark:
            marks[str(mark)] = marks.get(str(mark), 0) + 1
    return {
        "requests_text": ", ".join(f"{mode}: {n}" for mode, n in modes.items()) or "0",
        "repeated": repeated,
        "errors": sum(1 for r in responses if r.get("ok") is False),
        "proxy_cache_text": ", ".join(f"{mark}: {n}" for mark, n in sorted(marks.items())) or "אין (ישירות מול השרת)",
    }


def feature_vector(flow: Flow, window: int = FEATURE_WINDOW) -> dict[str, Any]:
    """One flat row per flow (basic + extra features), e.g. for a CSV that a classifier could read later."""
    basic = basic_features(flow, window)
    row: dict[str, Any] = {"flow": flow.index, "transport": flow.transport,
                           "client": f"{flow.client_ip}:{flow.client_port}", "server": f"{flow.server_ip}:{flow.server_port}",
                           "real_packets": basic["real_packets"]}
    for name in ("sizes", "directions", "iats"):
        row.update({f"{name[:-1]}_{i}": v for i, v in enumerate(basic[name], start=1)})
    row.update({k: basic[k] for k in ("packets_c2s", "packets_s2c", "bytes_c2s", "bytes_s2c", "duration")})
    row.update({f.key: f.value for f in extra_features(flow, window)})
    return row
