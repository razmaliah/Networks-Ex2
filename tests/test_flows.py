"""Tests for dashboard/flows.py: flow grouping, client / server detection and the features."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import analyze  # noqa: E402
from capture_builder import ACK, FIN_ACK, PSH_ACK, SYN, SYN_ACK, ethernet_ipv4, tcp, udp, write_pcapng  # noqa: E402
from flows import FEATURE_WINDOW, basic_features, build_flows, extra_features, feature_vector  # noqa: E402

RST_ACK = 0x14
C, S = "10.0.0.1", "10.0.0.2"
T0 = 1_700_000_000.0


def line(obj) -> bytes:
    return json.dumps(obj).encode() + b"\n"


def to_server(dt, sport, dport, flags, payload=b""):
    return (T0 + dt, ethernet_ipv4(C, S, 6, tcp(sport, dport, 1, 1, flags, payload)))


def to_client(dt, sport, dport, flags, payload=b""):
    return (T0 + dt, ethernet_ipv4(S, C, 6, tcp(sport, dport, 1, 1, flags, payload), to_server=False))


REQUEST = line({"mode": "calc", "data": {"expr": "1+1"}})


def sample():
    frames = [
        # flow 1: our protocol through the proxy - handshake, the same request twice, one error, FIN
        to_server(0.0, 40000, 5554, SYN),
        to_client(0.001, 5554, 40000, SYN_ACK),
        to_server(0.002, 40000, 5554, ACK),
        to_server(1.0, 40000, 5554, PSH_ACK, REQUEST),
        to_client(1.01, 5554, 40000, PSH_ACK, line({"ok": True, "result": 2.0, "meta": {"proxy_cache": "miss"}})),
        to_server(2.0, 40000, 5554, PSH_ACK, REQUEST),
        to_client(2.01, 5554, 40000, PSH_ACK, line({"ok": True, "result": 2.0, "meta": {"proxy_cache": "hit"}})),
        to_server(3.0, 40000, 5554, PSH_ACK, line({"mode": "calc", "data": {"expr": "1/0"}})),
        to_client(3.01, 5554, 40000, PSH_ACK, line({"ok": False, "error": "Bad expression: division by zero"})),
        to_server(4.0, 40000, 5554, FIN_ACK),
        to_client(4.001, 5554, 40000, FIN_ACK),
        # flows 2 and 3: two refused connection attempts from the SAME source port (port reuse)
        to_server(5.0, 41000, 5555, SYN),
        to_client(5.001, 5555, 41000, RST_ACK),
        to_server(5.5, 41000, 5555, SYN),
        to_client(5.501, 5555, 41000, RST_ACK),
        # flow 4: UDP - the sender of the first packet is the client
        (T0 + 6.0, ethernet_ipv4(C, "8.8.8.8", 17, udp(50000, 53, b"query"))),
        (T0 + 6.02, ethernet_ipv4("8.8.8.8", C, 17, udp(53, 50000, b"answer!"), to_server=False)),
        # flow 5: the capture started after the SYN - the receiver of the SYN-ACK is the client
        to_client(7.0, 6000, 42000, SYN_ACK),
        to_server(7.001, 42000, 6000, ACK),
    ]
    return analyze(write_pcapng(frames), "flows.pcapng")


@pytest.fixture
def flows():
    return build_flows(sample().packets)


def test_grouping_and_port_reuse(flows):
    assert [len(f.packets) for f in flows] == [11, 2, 2, 2, 2]
    assert [f.transport for f in flows] == ["TCP", "TCP", "TCP", "UDP", "TCP"]
    # the two refused attempts share one 5-tuple but are two flows, each SYN -> RST
    assert (flows[1].client_port, flows[2].client_port) == (41000, 41000)
    assert [p.number for p in flows[2].packets] == [14, 15]


def test_client_and_server(flows):
    first = flows[0]
    assert (first.client_ip, first.client_port, first.server_ip, first.server_port) == (C, 40000, S, 5554)
    assert [f.client_found_by for f in flows] == ["SYN", "SYN", "SYN", "first packet", "SYN-ACK"]
    assert (flows[3].client_ip, flows[3].server_port) == (C, 53)
    assert (flows[4].client_ip, flows[4].client_port) == (C, 42000)


def test_basic_features_are_padded_to_the_window(flows):
    basic = basic_features(flows[0])
    assert basic["real_packets"] == 11
    assert len(basic["sizes"]) == len(basic["directions"]) == len(basic["iats"]) == FEATURE_WINDOW
    assert basic["directions"][:4] == [1, -1, 1, 1]
    assert basic["directions"][11:] == [0] * (FEATURE_WINDOW - 11)
    assert basic["sizes"][11:] == [0] * (FEATURE_WINDOW - 11)
    assert basic["iats"][0] == 0.0
    assert basic["iats"][3] == pytest.approx(0.998, abs=1e-6)
    assert (basic["packets_c2s"], basic["packets_s2c"]) == (6, 5)
    assert basic["bytes_c2s"] + basic["bytes_s2c"] == flows[0].total_bytes
    assert basic["duration"] == pytest.approx(4.001, abs=1e-6)


def test_window_cuts_long_flows():
    frames = [to_server(0.0, 40000, 80, SYN), to_client(0.001, 80, 40000, SYN_ACK)]
    frames += [to_server(0.01 * i, 40000, 80, ACK, b"x" * i) for i in range(1, 40)]
    flow = build_flows(analyze(write_pcapng(frames), "long.pcapng").packets)[0]
    basic = basic_features(flow)
    assert len(flow.packets) == 41
    assert basic["real_packets"] == FEATURE_WINDOW
    assert 0 not in basic["directions"]
    assert basic["packets_c2s"] + basic["packets_s2c"] == FEATURE_WINDOW


def test_extra_features(flows):
    values = {f.key: f.value for f in extra_features(flows[0])}
    assert values["direction_changes"] == 9  # 1,-1,1,1,-1,1,-1,1,-1,1,-1
    assert values["max_burst"] == 2
    assert values["tcp_state"] == "לחיצת יד מלאה, נסגר ב-FIN"
    assert values["app_requests"] == "calc: 3"
    assert values["app_repeated_requests"] == 1
    assert values["app_errors"] == 1
    assert values["app_proxy_cache"] == "hit: 1, miss: 1"
    refused = {f.key: f.value for f in extra_features(flows[1])}
    assert refused["tcp_state"] == "נדחה: SYN ונענה ב-RST"
    assert refused["client_payload_share"] is None  # no payload at all
    assert refused["app_requests"] == "אין payload"


def test_non_json_payload_has_no_application_features(flows):
    values = {f.key: f.value for f in extra_features(flows[3])}  # UDP with plain bytes
    assert values["app_requests"] is None
    assert "tcp_state" not in values


def test_unexpected_json_does_not_crash():
    """Valid JSON that does not follow our protocol (mode is a list, meta is a number) is counted, not crashed on."""
    frames = [
        to_server(0.0, 40000, 5554, PSH_ACK, line({"mode": ["x"], "data": {"expr": "1"}})),
        to_client(0.1, 5554, 40000, PSH_ACK, line({"ok": True, "result": 1, "meta": 5})),
        to_server(0.2, 40000, 5554, PSH_ACK, line({"mode": None, "data": [1, 2]})),
        to_client(0.3, 5554, 40000, PSH_ACK, line({"ok": False, "error": "x", "meta": {"proxy_cache": ["hit"]}})),
    ]
    flow = build_flows(analyze(write_pcapng(frames), "odd.pcapng").packets)[0]
    values = {f.key: f.value for f in extra_features(flow)}
    assert values["app_requests"] == "['x']: 1, None: 1"
    assert values["app_errors"] == 1
    assert values["app_proxy_cache"] == "['hit']: 1"


def test_feature_vector_is_one_flat_row(flows):
    row = feature_vector(flows[0])
    assert row["size_1"] > 0 and row["direction_30"] == 0 and "iat_30" in row
    assert row["direction_changes"] == 9


@pytest.mark.parametrize("name, packets", [
    ("scenario1_server_only", [19]),
    ("scenario2_with_proxy", [19, 11, 11]),
    ("scenario3_server_down", [19, 11, 2, 2, 2, 2, 2]),
])
def test_our_captures_match_wireshark_streams(name, packets):
    """The same flows as Wireshark's tcp.stream in the three Part B captures."""
    analysis = analyze((ROOT / "captures" / f"{name}.pcapng").read_bytes(), name)
    assert [len(f.packets) for f in build_flows(analysis.packets)] == packets
