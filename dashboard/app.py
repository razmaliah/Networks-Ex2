"""PCAP analysis dashboard (Streamlit). Run with:  streamlit run dashboard/app.py"""

from __future__ import annotations

import html
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

import ai_helper
from analysis import (analyze, http_statistics, ip_stats, packets_per_second, protocol_stats, relative_time,
                      resolved_names)
from flows import CLIENT_TO_SERVER, FEATURE_WINDOW, Flow, basic_features, build_flows, extra_features, feature_vector
from models import CaptureAnalysis, Packet
from pcap_reader import CaptureFormatError

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

st.set_page_config(page_title="PCAP Dashboard", page_icon="📡", layout="wide")
# Hebrew UI: the whole page is right-to-left (so columns, buttons and labels start from the right),
# while data views (tables, charts, code, sliders) stay left-to-right.
st.markdown(
    """<style>
    [data-testid="stMain"], [data-testid="stMainBlockContainer"], section.main {direction: rtl;}
    h1, h2, h3, h4, [data-testid="stMarkdownContainer"], [data-testid="stWidgetLabel"], [data-testid="stCaptionContainer"] {
        text-align: right;
    }
    [data-testid="stDataFrame"], [data-testid="stPlotlyChart"], .stPlotlyChart, [data-testid="stJson"], code, pre {
        direction: ltr; text-align: left;
    }
    [data-testid="stMetricValue"] {direction: ltr; text-align: right;}  /* "3.9 KB", not "KB 3.9" */
    [data-testid="stCheckbox"] label > div:not([data-testid]) {direction: ltr;}  /* keeps the toggle knob in its track */
    /* sliders run left-to-right (min on the left), so the scale labels match the filled bar */
    [data-testid="stSlider"] [role="group"], [data-testid="stSlider"] [role="group"] * {direction: ltr;}
    [data-testid="stTabs"] [role="tablist"] {justify-content: flex-start;}
    [data-testid="stTab"] {padding: 0.4rem 0.9rem;}
    [data-testid="stTab"] p {font-size: 1.2rem !important; font-weight: 600;}
    /* typed text: each line gets its direction from its first letters (Hebrew right-to-left, English left-to-right) */
    textarea, input[type="text"] {unicode-bidi: plaintext; text-align: start;}
    input[type="password"] {direction: ltr;}
    .st-key-new_conversation {direction: ltr;}
    </style>""",
    unsafe_allow_html=True,
)


def force_left_to_right_widgets() -> None:
    """Streamlit's slider (built on react-aria) takes its direction from the browser language: in a browser set to
    Hebrew it places the handle from the right while the filled bar is drawn from the left, so they disagree.
    react-aria reads a documented global override (Symbol.for('react-aria.i18n.locale')) and re-reads it on a
    'languagechange' event, so we set it to English on the page. Only widget layout is affected, not the text."""
    components.html(
        """<script>
        const page = window.parent;
        page[page.Symbol.for('react-aria.i18n.locale')] = 'en-US';
        page.dispatchEvent(new page.Event('languagechange'));
        </script>""",
        height=0,
    )


def close_cell_viewer_on_scroll() -> None:
    """Fix for a bug found in the assignment 1 review: double-clicking a table cell opens the table's read-only
    cell viewer (a glide-data-grid overlay). It is drawn in a fixed layer at the position of the moment of the
    click, but the page scrolls inside Streamlit's main container and not the window, so the viewer stayed in
    place and seemed to "travel" over the page. Now any scroll (of the page or of a table) closes it, by sending
    it the Escape key, the same as the user pressing Escape. The listener is added once per browser page."""
    components.html(
        """<script>
        const page = window.parent;
        if (!page.__closeCellViewerOnScroll) {
            page.__closeCellViewerOnScroll = true;
            page.document.addEventListener('scroll', () => {
                const editor = page.document.querySelector('[id^="gdg-overlay"] textarea, [id^="gdg-overlay"] input');
                if (editor) {
                    editor.dispatchEvent(new page.KeyboardEvent('keydown',
                        {key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true}));
                }
            }, {capture: true, passive: true});  // capture: also scrolls of inner containers, which do not bubble
        }
        </script>""",
        height=0,
    )


@st.cache_resource(show_spinner="מנתח את ההקלטה...", max_entries=3)
def load_capture(data: bytes, file_name: str) -> CaptureAnalysis:
    return analyze(data, file_name)


def fmt_time(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S.%f") if ts is not None else "-"


def fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- summary tab

def render_summary(analysis: CaptureAnalysis) -> None:
    s = analysis.summary
    cols = st.columns(5)
    cols[0].metric("מספר חבילות", f"{s.packet_count:,}")
    cols[1].metric("משך ההקלטה (שניות)", f"{s.duration:,.3f}")
    cols[2].metric("נפח כולל", fmt_bytes(s.total_bytes))
    cols[3].metric("טרנזקציות HTTP", len(analysis.transactions))
    cols[4].metric("כתובות IP שונות", len(ip_stats(analysis.packets, "both")))
    st.markdown(f"**חבילה ראשונה:** `{fmt_time(s.start_time)}`  \n**חבילה אחרונה:** `{fmt_time(s.end_time)}`")

    st.subheader("כתובות IP עיקריות")
    left, right = st.columns([1, 3])
    with left:
        mode = st.radio("פילוח לפי", ["הכל", "מקור (Source)", "יעד (Destination)"], key="ip_mode")
        version_label = st.radio("גרסת IP", ["IPv4 + IPv6", "IPv4 בלבד", "IPv6 בלבד"], key="ip_version")
        top_n = st.slider("כמה כתובות להציג", 5, 30, 10, key="ip_top")
        metric = st.radio("מדד", ["חבילות", "בתים"], horizontal=True, key="ip_metric")
    direction = {"הכל": "both", "מקור (Source)": "src", "יעד (Destination)": "dst"}[mode]
    version = {"IPv4 + IPv6": None, "IPv4 בלבד": 4, "IPv6 בלבד": 6}[version_label]
    ips = pd.DataFrame(ip_stats(analysis.packets, direction, version))
    with right:
        if ips.empty:
            st.info("אין תעבורת IP מהסוג שנבחר בהקלטה.")
        else:
            column = "packets" if metric == "חבילות" else "bytes"
            top = ips.sort_values(column, ascending=False).head(top_n)
            fig = px.bar(top, x=column, y="ip", orientation="h", text=column, color=column,
                         color_continuous_scale="Blues", labels={"ip": "כתובת IP", column: metric})
            fig.update_layout(yaxis={"categoryorder": "total ascending"}, coloraxis_showscale=False,
                              height=max(300, 32 * len(top)), margin={"l": 10, "r": 10, "t": 10, "b": 10})
            st.plotly_chart(fig, width="stretch")
    with st.expander("טבלת כל הכתובות"):
        st.dataframe(ips.rename(columns={"ip": "IP", "packets": "חבילות", "bytes": "בתים"}), hide_index=True, width="stretch")

    st.subheader("פרוטוקולים עיקריים")
    protocols = pd.DataFrame(protocol_stats(analysis.packets))
    fig = px.bar(protocols, x="protocol", y="packets", text="packets", color="protocol",
                 labels={"protocol": "פרוטוקול", "packets": "חבילות"},
                 color_discrete_sequence=px.colors.qualitative.Bold)
    fig.update_traces(textposition="outside")
    fig.update_layout(showlegend=False, margin={"l": 10, "r": 10, "t": 30, "b": 10})
    st.plotly_chart(fig, width="stretch")
    st.caption("הפרוטוקול של כל חבילה הוא השכבה הגבוהה ביותר שזוהתה, כמו בעמודת Protocol ב-Wireshark.")

    st.subheader("חבילות לאורך זמן")
    timeline = pd.DataFrame(packets_per_second(analysis.packets))
    if not timeline.empty:
        fig = px.area(timeline, x="second", y="packets", labels={"second": "שניות מתחילת ההקלטה", "packets": "חבילות לשנייה"})
        fig.update_layout(margin={"l": 10, "r": 10, "t": 10, "b": 10})
        st.plotly_chart(fig, width="stretch")

    names = pd.DataFrame(resolved_names(analysis.packets))
    if not names.empty:
        st.subheader("שמות דומיין שזוהו (DNS / TLS SNI)")
        st.dataframe(names.rename(columns={"name": "שם", "addresses": "כתובות", "sources": "מקור", "first_frame": "Frame ראשון"}),
                     hide_index=True, width="stretch")


# ---------------------------------------------------------------- packets tab

def render_packets(analysis: CaptureAnalysis) -> None:
    left, right = st.columns([1, 2])
    http_only = left.toggle("הצג רק תעבורת HTTP", key="http_only")
    ip_filter = right.text_input("סינון לפי כתובת IP (אופציונלי)", key="ip_filter").strip()

    packets = analysis.packets
    if http_only:
        packets = [p for p in packets if p.protocol == "HTTP"]
    if ip_filter:
        packets = [p for p in packets if ip_filter in (p.src_ip or "") or ip_filter in (p.dst_ip or "")]

    table = pd.DataFrame([{
        "No.": p.number,
        "Time": round(relative_time(analysis, p), 6),
        "Source": p.src_ip or p.src_mac or "",
        "Destination": p.dst_ip or p.dst_mac or "",
        "Protocol": p.protocol,
        "Length": p.length,
        "Info": p.info,
    } for p in packets])
    st.caption(f"מוצגות {len(table):,} חבילות. לחצו על שורה כדי לראות את פרטי החבילה.")
    if table.empty:
        st.info("אין חבילות שמתאימות לסינון.")
        return

    event = st.dataframe(table, hide_index=True, width="stretch", height=420, on_select="rerun",
                         selection_mode="single-row", key=f"packets_{http_only}_{ip_filter}")
    rows = event.selection.rows
    if rows and rows[0] < len(table):
        render_packet_details(analysis, analysis.packets[int(table.iloc[rows[0]]["No."]) - 1])


def render_packet_details(analysis: CaptureAnalysis, packet: Packet) -> None:
    st.divider()
    st.subheader(f"פרטי חבילה {packet.number}")
    rows = {
        "Frame": packet.number,
        "Time (relative)": f"{relative_time(analysis, packet):.6f} s",
        "Arrival time": fmt_time(packet.timestamp),
        "Length": f"{packet.length} bytes",
        "Source MAC": packet.src_mac,
        "Destination MAC": packet.dst_mac,
        "IP version": packet.ip_version,
        "Source IP": packet.src_ip,
        "Destination IP": packet.dst_ip,
        "TTL / Hop limit": packet.ttl,
        "Transport": packet.transport,
        "Source port": packet.src_port,
        "Destination port": packet.dst_port,
        "TCP flags": ", ".join(packet.tcp_flags) or None,
        "TCP seq / ack": f"{packet.tcp_seq} / {packet.tcp_ack}" if packet.transport == "TCP" else None,
        "Payload length": len(packet.payload) if packet.transport in ("TCP", "UDP") else None,
        "Protocol": packet.protocol,
        "Info": packet.info,
    }
    st.table(pd.DataFrame([(k, str(v)) for k, v in rows.items() if v not in (None, "")], columns=["שדה", "ערך"]))

    if packet.dns:
        st.markdown("**DNS**")
        st.dataframe(pd.DataFrame(
            [{"סוג": "Query", "שם": n, "Type": t, "ערך": ""} for n, t in packet.dns.questions]
            + [{"סוג": "Answer", "שם": n, "Type": t, "ערך": v} for n, t, v in packet.dns.answers]), hide_index=True)
    if packet.tls_sni:
        st.markdown(f"**TLS Server Name (SNI):** `{packet.tls_sni}`")

    transaction = analysis.frame_to_transaction.get(packet.number)
    if transaction:
        render_transaction(analysis, transaction)
    elif packet.protocol == "TCP" and packet.payload:
        for tx in analysis.transactions:  # segment that belongs to a reassembled HTTP message
            for message in (tx.request, tx.response):
                if message and packet.number in message.frames:
                    st.info(f"החבילה היא מקטע של הודעת HTTP שהורכבה מהחבילות {message.frames} "
                            f"(טרנזקציה {tx.index}). פרטי ה-HTTP מוצגים בחבילה {message.last_frame}.")


# ---------------------------------------------------------------- HTTP transactions

def transactions_table(analysis: CaptureAnalysis) -> pd.DataFrame:
    return pd.DataFrame([{
        "#": tx.index,
        "Request frame": tx.request.last_frame,
        "Response frame": tx.response.last_frame if tx.response else None,
        "Method": tx.request.method,
        "Host": tx.host,
        "URI": tx.request.uri,
        "Status": tx.response.status_code if tx.response else None,
        "Response time (ms)": round(tx.response_time * 1000, 3) if tx.response else None,
        "Client": f"{tx.client_ip}:{tx.client_port}",
        "Server": f"{tx.server_ip}:{tx.server_port}",
    } for tx in analysis.transactions])


def render_transactions(analysis: CaptureAnalysis) -> None:
    if not analysis.transactions:
        st.info("לא נמצאו טרנזקציות HTTP בהקלטה (ייתכן שכל התעבורה מוצפנת ב-HTTPS).")
        return
    table = transactions_table(analysis)
    render_http_statistics(http_statistics(analysis))
    render_response_times(table)
    st.subheader("רשימת הטרנזקציות")
    st.caption(f"{len(table)} טרנזקציות (זוגות בקשה–תגובה). לחצו על שורה לפרטים מלאים.")
    event = st.dataframe(table, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="transactions")
    rows = event.selection.rows
    if rows and rows[0] < len(table):
        st.divider()
        render_transaction(analysis, analysis.transactions[rows[0]])


def render_http_statistics(stats: dict) -> None:
    """Totals per Host and Status Code and response-time numbers, computed in analysis.http_statistics
    (the same numbers the AI receives)."""
    st.subheader("סטטיסטיקת HTTP")
    cols = st.columns(5)
    cols[0].metric("בקשות", stats["requests"])
    cols[1].metric("קיבלו תגובה", f"{stats['requests_with_response']} / {stats['requests']}")
    times = stats["response_time"]
    if times:
        slowest = stats["slowest"][0]
        cols[2].metric("זמן תגובה ממוצע", f"{times['average_s'] * 1000:,.1f} ms")
        cols[3].metric("חציון", f"{times['median_s'] * 1000:,.1f} ms")
        cols[4].metric("האיטית ביותר", f"{times['max_s'] * 1000:,.1f} ms",
                       help=f"טרנזקציה {slowest['transaction']}: {slowest['method']} {slowest['uri']} "
                            f"(frames {slowest['request_frame']} → {slowest['response_frame']})")

    left, right = st.columns(2)  # right-to-left page: the first column is on the right
    with left:
        st.markdown("**בקשות לפי Host**")
        st.dataframe(pd.DataFrame([{"Host": row["host"], "בקשות": row["requests"]} for row in stats["requests_per_host"]]),
                     hide_index=True, width="stretch")
    with right:
        st.markdown("**Status Codes**")
        st.dataframe(pd.DataFrame([{"Status": row["status"], "כמות": row["count"]} for row in stats["status_codes"]]),
                     hide_index=True, width="stretch")
    if stats["requests_without_response"]:
        frames = ", ".join(str(row["request_frame"]) for row in stats["requests_without_response"])
        st.warning(f"{len(stats['requests_without_response'])} בקשות לא קיבלו תגובה בהקלטה (frames {frames}).")


def render_response_times(table: pd.DataFrame) -> None:
    """Bar chart of the response time of every transaction that got a response."""
    st.subheader("זמני תגובה")
    times = table.dropna(subset=["Response time (ms)"])
    if times.empty:
        st.info("לא נקלטו תגובות, ולכן אין זמני תגובה להציג.")
        return
    column = times["Response time (ms)"]

    chart = times.assign(Host=times["Host"].fillna("(ללא Host)"), Transaction=times["#"].astype(str))
    fig = px.bar(chart, x="Transaction", y="Response time (ms)", color="Host",
                 hover_data=["Method", "URI", "Status", "Request frame", "Response frame"],
                 labels={"Transaction": "טרנזקציה", "Response time (ms)": "זמן תגובה (ms)"})
    fig.add_hline(y=column.median(), line_dash="dot", annotation_text="חציון")
    fig.update_xaxes(type="category")
    fig.update_layout(margin={"l": 10, "r": 10, "t": 10, "b": 10}, legend_title_text="Host")
    st.plotly_chart(fig, width="stretch")
    st.caption("זמן תגובה = הזמן מהחבילה שהשלימה את הבקשה ועד החבילה שהשלימה את התגובה (כמו http.time ב-Wireshark).")


def render_transaction(analysis: CaptureAnalysis, tx) -> None:
    request, response = tx.request, tx.response
    st.markdown(f"#### טרנזקציית HTTP {tx.index}")
    fields = {
        "Method": request.method,
        "Host": tx.host,
        "URI": request.uri,
        "HTTP version": request.version,
        "Status": f"{response.status_code} {response.reason}" if response else "לא נקלטה תגובה",
        "Client IP : port": f"{tx.client_ip} : {tx.client_port}",
        "Server IP : port": f"{tx.server_ip} : {tx.server_port}",
        "Request frame": f"{request.last_frame}  (segments: {request.frames})",
        "Response frame": f"{response.last_frame}  (segments: {response.frames})" if response else "-",
        "Request time": f"{relative_time(analysis, request.timestamp):.6f} s",
        "Response time": f"{tx.response_time * 1000:.3f} ms" if response else "-",
        "User-Agent": request.header("User-Agent"),
        "Server header": (response.header("Server") or "לא קיים") if response else None,
        "Content-Type": response.header("Content-Type") if response else None,
        "Body size (request / response)": f"{request.body_wire_size} / {response.body_wire_size if response else '-'} bytes",
    }
    st.table(pd.DataFrame([(k, str(v)) for k, v in fields.items() if v is not None], columns=["שדה", "ערך"]))

    left, right = st.columns(2)
    with left:
        st.markdown("**בקשה**")
        st.code(_message_text(request), language="http")
    with right:
        st.markdown("**תגובה**")
        st.code(_message_text(response) if response else "(no response captured)", language="http")


def _message_text(message, body_limit: int = 3000) -> str:
    head = message.start_line + "\n" + "\n".join(f"{n}: {v}" for n, v in message.headers)
    if not message.body:
        return head
    content_type = (message.header("Content-Type") or "").lower()
    if any(t in content_type for t in ("text", "json", "xml", "javascript", "x-www-form-urlencoded")) or not content_type:
        body = message.body[:body_limit].decode("utf-8", "replace")
        suffix = f"\n... ({len(message.body) - body_limit} more bytes)" if len(message.body) > body_limit else ""
        return f"{head}\n\n{body}{suffix}"
    return f"{head}\n\n<{len(message.body)} bytes of {content_type}>"


# ---------------------------------------------------------------- flows tab (v2)

DIRECTION_LABELS = {CLIENT_TO_SERVER: "לשרת", -1: "ללקוח"}  # words, not arrows: "→" points the wrong way in right-to-left text


def render_flows(analysis: CaptureAnalysis) -> None:
    st.markdown(
        "**Flow** הוא שיחה דו-כיוונית אחת, שמזוהה לפי ה-5-tuple: פרוטוקול (TCP / UDP), כתובת ופורט של צד אחד, "
        "וכתובת ופורט של הצד השני. חבילות בשני הכיוונים שייכות לאותו flow. ב-TCP, SYN חדש על אותו 5-tuple "
        "אחרי FIN או RST פותח flow חדש (כמו tcp.stream ב-Wireshark). **הלקוח** הוא מי ששלח את ה-SYN; "
        "אם אין SYN בהקלטה, מי שקיבל את ה-SYN-ACK, ואם גם אותו אין (למשל ב-UDP), מי ששלח את החבילה הראשונה.")
    flows = build_flows(analysis.packets)
    if not flows:
        st.info("אין בהקלטה תעבורת TCP או UDP, ולכן אין flows.")
        return

    table = pd.DataFrame([{
        "Flow": f.index,
        "Protocol": f.transport,
        "Client": f"{f.client_ip}:{f.client_port}",
        "Server": f"{f.server_ip}:{f.server_port}",
        "Start (s)": round(relative_time(analysis, f.start), 6),
        "End (s)": round(relative_time(analysis, f.end), 6),
        "Duration (s)": round(f.duration, 6),
        "Packets": len(f.packets),
        "Bytes": f.total_bytes,
        "Frames": f"{f.packets[0].number}–{f.packets[-1].number}",
    } for f in flows])
    st.caption(f"{len(flows)} flows בהקלטה. לחצו על שורה כדי לראות את הפרטים והפיצ'רים של ה-flow.")
    event = st.dataframe(table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                         key=f"flows_{analysis.file_name}")
    csv = pd.DataFrame([feature_vector(f) for f in flows]).to_csv(index=False).encode("utf-8-sig")
    st.download_button("הורדת הפיצ'רים של כל ה-flows (CSV)", csv, file_name=f"{Path(analysis.file_name).stem}_flows.csv",
                       mime="text/csv", help="שורה לכל flow: כל הפיצ'רים הבסיסיים והנוספים, למשל כקלט למסווג בהמשך.")
    rows = event.selection.rows
    if rows and rows[0] < len(flows):
        render_flow(analysis, flows[rows[0]])


def render_flow(analysis: CaptureAnalysis, flow: Flow) -> None:
    st.divider()
    st.subheader(f"Flow {flow.index}: {flow.label()}")
    found_by = {"SYN": "it sent the SYN", "SYN-ACK": "it received the SYN-ACK",  # English: this table is left-to-right
                "first packet": "it sent the first packet"}
    details = {
        "Protocol": flow.transport,
        "Client (source)": f"{flow.client_ip} : {flow.client_port}",
        "Server (destination)": f"{flow.server_ip} : {flow.server_port}",
        "Client identified by": f"{flow.client_found_by} ({found_by[flow.client_found_by]})",
        "Start": f"{fmt_time(flow.start)}  ({relative_time(analysis, flow.start):.6f} s)",
        "End": f"{fmt_time(flow.end)}  ({relative_time(analysis, flow.end):.6f} s)",
        "Duration": f"{flow.duration:.6f} s",
        "Packets": len(flow.packets),
        "Bytes": flow.total_bytes,
        "Frames": f"{flow.packets[0].number} – {flow.packets[-1].number}",
    }
    # st.dataframe (left-to-right) and not st.table: in the right-to-left page "127.0.0.1 : 50868" would be reversed
    st.dataframe(pd.DataFrame([(k, str(v)) for k, v in details.items()], columns=["Field", "Value"]),
                 hide_index=True, width="stretch")

    basic = basic_features(flow)
    real = basic["real_packets"]
    st.markdown(f"#### פיצ'רים בסיסיים: {FEATURE_WINDOW} החבילות הראשונות")
    st.caption(f"To = לאן נשלחה החבילה (Server או Client). גודל = אורך ה-frame (כמו Length ב-Wireshark). "
               f"IAT = הזמן מהחבילה הקודמת ב-flow (0 לחבילה הראשונה). כל הערכים כאן מחושבים על {FEATURE_WINDOW} "
               f"החבילות הראשונות בלבד. בקובץ ה-CSV הכיוון נשמר כמספר, כי מסווג צריך ערכים מספריים: "
               f"1 = לשרת, ‎-1 = ללקוח.")
    if real < FEATURE_WINDOW:
        st.info(f"ב-flow יש רק {real} חבילות. {FEATURE_WINDOW - real} השורות האחרונות הן ריפוד: גודל 0, IAT 0 "
                f"ובלי יעד (ב-CSV כיוון 0, ערך שאף פעם לא מופיע בחבילה אמיתית, ולכן קל לזהות את הריפוד).")
    cols = st.columns(5)
    cols[0].metric("חבילות לשרת", basic["packets_c2s"])
    cols[1].metric("חבילות ללקוח", basic["packets_s2c"])
    cols[2].metric("Bytes לשרת", f"{basic['bytes_c2s']:,}")
    cols[3].metric("Bytes ללקוח", f"{basic['bytes_s2c']:,}")
    cols[4].metric("משך (s)", f"{basic['duration']:,.3f}", help=f"{basic['duration']:.6f} s")

    packets = pd.DataFrame({
        "#": range(1, FEATURE_WINDOW + 1),
        "Frame": [str(n) for n in basic["frames"]] + ["-"] * (FEATURE_WINDOW - real),  # padding rows: "-"
        "Size (bytes)": basic["sizes"],
        "To": [{1: "Server", -1: "Client"}.get(d, "-") for d in basic["directions"]],
        "IAT (ms)": [round(v * 1000, 3) for v in basic["iats"]],
    })
    directions = pd.Series(basic["directions"][:real])
    chart = packets.head(real).assign(
        Signed=lambda d: d["Size (bytes)"] * directions,
        Side=lambda d: directions.map(DIRECTION_LABELS))
    fig = px.bar(chart, x="#", y="Signed", color="Side", hover_data=["Frame", "Size (bytes)", "IAT (ms)"],
                 labels={"#": "Packet in flow", "Signed": "Size (bytes)",
                         "Side": ""},
                 color_discrete_map={DIRECTION_LABELS[1]: "#2E75B6", DIRECTION_LABELS[-1]: "#E07B39"})
    fig.update_xaxes(range=[0.5, FEATURE_WINDOW + 0.5], dtick=1)
    fig.update_layout(margin={"l": 10, "r": 10, "t": 10, "b": 10}, height=320, legend_title_text="")
    st.plotly_chart(fig, width="stretch")
    st.dataframe(packets, hide_index=True, width="stretch", height=300)

    render_extra_features(flow)


# The extra features, grouped by what they look at (keys from flows.extra_features)
FEATURE_GROUPS = [
    ("📊 תבנית התעבורה", ["direction_changes", "max_burst", "client_payload_share", "empty_packet_share"]),
    ("⏱️ זמנים", ["iat_mean_ms", "iat_std_ms", "tcp_state"]),
    ("💬 שכבת האפליקציה (הפרוטוקול שלנו)",
     ["app_requests", "app_repeated_requests", "app_errors", "app_proxy_cache"]),
]


def _feature_value(key: str, value) -> str:
    if value is None:
        return "-"
    if key.endswith("_share"):
        return f"{value:.0%}"
    if key.endswith("_ms"):
        return f"{value:,.1f} ms"
    return str(value)


def render_extra_features(flow: Flow) -> None:
    """One card per feature: the value large, then what it describes and why it can help classify traffic."""
    st.markdown("#### פיצ'רים נוספים")
    features = {f.key: f for f in extra_features(flow)}
    for title, keys in FEATURE_GROUPS:
        group = [features[k] for k in keys if k in features]  # tcp_state exists only for TCP flows
        st.markdown(f"**{title}**")
        cards = []
        for start in range(0, len(group), 2):  # two cards per row, so the explanations stay readable
            cards += zip(st.columns(2), group[start:start + 2])
        for column, feature in cards:
            with column.container(border=True, height="stretch"):
                st.caption(feature.label)
                # html.escape: some values (the request modes) come from the capture's payload
                st.markdown(f"<div style='font-size:1.6rem; font-weight:600; unicode-bidi:plaintext'>"
                            f"{html.escape(_feature_value(feature.key, feature.value))}</div>",
                            unsafe_allow_html=True)
                st.markdown(feature.what)
                st.caption(f"💡 {feature.why}")
    st.caption("פיצ'רי האפליקציה מחושבים רק כשה-payload הוא שורות JSON של הפרוטוקול שלנו; בתעבורה אחרת או מוצפנת "
               "הם מסומנים ב-\"-\", ונשארים רק פיצ'רי ה-metadata.")


# ---------------------------------------------------------------- AI tab

def render_ai_answer(analysis: CaptureAnalysis, asked: str, answer) -> None:
    with st.container(border=True):
        selected_note = f" · טרנזקציה נבחרת #{answer.selected_transaction}" if answer.selected_transaction else ""
        st.caption(f"{answer.provider} · {answer.model} · {answer.elapsed_s:.1f} s{selected_note}")
        st.markdown(f"**שאלה:** {asked}")
        st.markdown(f"**תשובה:** {answer.answer}")
        if answer.evidence:
            st.markdown("**ראיות:**")
            evidence = pd.DataFrame([
                {**item, "קיים בהקלטה": "⚠️ לא קיים" if item.get("frame") in answer.invalid_frames else "✅"}
                for item in answer.evidence
            ])
            st.dataframe(evidence, hide_index=True, width="stretch")
        if answer.invalid_frames:
            st.warning(f"ה-AI ציטט חבילות שלא קיימות בהקלטה: {answer.invalid_frames}. יש לבדוק את התשובה ידנית.")
        if answer.limitations:
            st.caption(f"מגבלות: {answer.limitations}")


def render_ai(analysis: CaptureAnalysis) -> None:
    st.markdown("שאלו שאלה חופשית על ההקלטה. ל-AI נשלחים **רק הנתונים שחולצו** (סיכום, סטטיסטיקות, "
                "שמות דומיין וטרנזקציות HTTP), ולא קובץ ה-PCAP עצמו.")
    provider = st.radio("ספק AI", list(ai_helper.PROVIDERS), horizontal=True, key="ai_provider",
                        format_func=lambda p: ai_helper.PROVIDERS[p]["label"])
    settings = ai_helper.PROVIDERS[provider]
    api_key = ai_helper.api_key_from_env(provider)
    if api_key:
        st.success(f"נמצא מפתח {settings['env_key']} בקובץ .env.")
    else:
        st.info(f"לא נמצא {settings['env_key']} בקובץ .env. כדי לשמור מפתח קבוע, הוסיפו לקובץ .env את השורה "
                f"`{settings['env_key']}=...` והפעילו מחדש את הדשבורד. אפשר גם להזין מפתח כאן לסשן הנוכחי בלבד "
                f"(הוא לא נשמר). יצירת מפתח: {settings['key_url']}")
        api_key = st.text_input(f"{settings['label']} API key", type="password", key=f"api_key_{provider}")

    model = render_model_picker(provider, api_key)

    conversation = [entry for entry in st.session_state.setdefault("ai_history", []) if entry[0] == analysis.file_name]
    for _file, asked, answer in conversation:
        render_ai_answer(analysis, asked, answer)

    toggle_column, button_column = st.columns([3, 1])  # right-to-left page: the first column is on the right
    follow_up = toggle_column.toggle("שאלת המשך: ה-AI רואה את השאלות והתשובות הקודמות", value=True, key="ai_follow_up",
                            disabled=not conversation)
    if button_column.button("שיחה חדשה", disabled=not conversation, key="new_conversation"):
        st.session_state["ai_history"] = [e for e in st.session_state["ai_history"] if e[0] != analysis.file_name]
        st.rerun()

    selected = render_transaction_picker(analysis)
    question = st.text_area("השאלה שלך", placeholder="למשל: לאילו אתרים נשלחו בקשות HTTP, ומה היה זמן התגובה הארוך ביותר?",
                            key="ai_question")
    if st.button("שלח שאלה", type="primary", disabled=not question.strip() or not api_key):
        status = st.status(f"שולח ל-{settings['label']}...", expanded=True)
        started = time.monotonic()

        def show_progress(text: str) -> None:
            status.write(f"`{time.monotonic() - started:5.1f}s`  {text}")

        history = [(asked, answer.raw_text) for _f, asked, answer in conversation] if follow_up else []
        try:
            answer = ai_helper.ask(question.strip(), analysis, provider=provider, api_key=api_key, model=model,
                                   on_progress=show_progress, history=history, selected=selected)
            status.update(label=f"התקבלה תשובה אחרי {answer.elapsed_s:.1f} שניות", state="complete", expanded=False)
            st.session_state["ai_history"].append((analysis.file_name, question.strip(), answer))
            st.rerun()  # show the new answer at the end of the conversation, above the question box
        except Exception as error:  # network, authentication or quota errors are shown, not raised
            status.update(label=f"נכשל אחרי {time.monotonic() - started:.1f} שניות", state="error", expanded=True)
            st.error(f"השאלה נכשלה: {error}")

    with st.expander("הנתונים שנשלחים ל-AI"):
        st.json(ai_helper.build_context(analysis), expanded=False)
        if selected is not None:
            st.markdown(f"**ועם השאלה, הטרנזקציה הנבחרת ({selected.index}) והחיבור שלה:**")
            st.json(ai_helper.selected_transaction_context(analysis, selected), expanded=False)


def render_transaction_picker(analysis: CaptureAnalysis):
    """Lets the user pick one HTTP transaction for questions like "what happened in the selected stream"."""
    if not analysis.transactions:
        return None

    by_index = {tx.index: tx for tx in analysis.transactions}

    def label(index) -> str:
        if index is None:
            return "ללא (שאלה על כל ההקלטה)"
        tx = by_index[index]
        status = tx.response.status_code if tx.response else "אין תגובה"
        response_frame = tx.response.last_frame if tx.response else "-"
        return (f"#{tx.index} · {tx.request.method} {tx.host or ''}{tx.request.uri} → {status} "
                f"(frames {tx.request.last_frame} → {response_frame})")

    index = st.selectbox("טרנזקציה נבחרת (לשאלות כמו \"מה קרה ב-Stream שנבחר\")", [None] + list(by_index),
                         format_func=label, key=f"ai_selected_{analysis.file_name}")
    return by_index.get(index)


@st.cache_data(ttl=3600, show_spinner="טוען את רשימת המודלים של Gemini...")
def cached_gemini_models(api_key: str) -> list[str]:
    return ai_helper.list_gemini_models(api_key)


def render_model_picker(provider: str, api_key: str | None) -> str:
    """Gemini: choose from the models this key can really use. Claude: a model name with a sensible default."""
    if provider == "gemini" and api_key:
        try:
            names = cached_gemini_models(api_key)
        except Exception as error:
            st.warning(f"לא הצלחתי לטעון את רשימת המודלים ({error}). אפשר להקליד שם מודל ידנית.")
            names = []
        if names:
            default = ai_helper.pick_gemini_default(names)
            return st.selectbox("מודל", names, index=names.index(default) if default in names else 0, key="gemini_model")
    return st.text_input("מודל", value=ai_helper.default_model(provider), key=f"model_{provider}")


# ---------------------------------------------------------------- main

def main() -> None:
    st.title("📡 ניתוח הקלטות רשת")
    uploaded = st.file_uploader("בחרו קובץ הקלטה (pcap / pcapng)", type=["pcap", "pcapng", "cap"])
    if uploaded is None:
        st.info("העלו קובץ הקלטה מ-Wireshark כדי להתחיל.")
        return
    try:
        analysis = load_capture(uploaded.getvalue(), uploaded.name)
    except CaptureFormatError as error:
        st.error(f"לא ניתן לקרוא את הקובץ: {error}")
        return
    if not analysis.packets:
        st.warning("הקובץ לא מכיל חבילות.")
        return

    summary_tab, packets_tab, http_tab, flows_tab, ai_tab = st.tabs(
        ["סיכום", "חבילות", "טרנזקציות HTTP", "Flows ופיצ'רים", "שאלה ל-AI"])
    with summary_tab:
        render_summary(analysis)
    with packets_tab:
        render_packets(analysis)
    with http_tab:
        render_transactions(analysis)
    with flows_tab:
        render_flows(analysis)
    with ai_tab:
        render_ai(analysis)
    force_left_to_right_widgets()
    close_cell_viewer_on_scroll()


main()
