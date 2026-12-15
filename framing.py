# framing.py
"""
Shared framing for EX2 (used by server.py, client.py and proxy.py).

Framing rule (see protocol.md):
    every message is ONE JSON object, UTF-8 encoded, followed by a single b"\\n".

json.dumps() never emits a raw newline (newlines inside strings are escaped
as "\\n" text), so the delimiter can never appear inside a message.

Why we need this at all: TCP is a byte stream. One send() on one side is NOT
one recv() on the other side - a recv() may return half a message, exactly one
message, or one-and-a-half messages. recv_line() hides that from the callers.
"""
import json
import socket
from typing import Any, Dict, Optional, Tuple

DELIMITER = b"\n"
RECV_CHUNK = 4096                 # bytes per recv() call
MAX_MESSAGE_BYTES = 1024 * 1024   # 1 MiB - protects against a peer that never sends "\n"


class MessageTooLarge(Exception):
    """The peer sent more than MAX_MESSAGE_BYTES without a delimiter."""


def send_json(sock: socket.socket, obj: Dict[str, Any]) -> None:
    """Serialise `obj` and write it as ONE framed message (JSON + "\\n")."""
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8") + DELIMITER
    sock.sendall(data)  # sendall loops until every byte is handed to TCP


def recv_line(sock: socket.socket, buf: bytes) -> Tuple[Optional[bytes], bytes]:
    """
    Read ONE complete message from the byte stream.

    Returns (line, leftover):
        line     - the message WITHOUT the trailing b"\\n",
                   or None if the peer closed the connection before a full
                   message arrived.
        leftover - bytes already received that belong to the NEXT message(s);
                   the caller must pass them back in as `buf` on the next call.

    Disconnect in the middle of a message (peer closed while `buf` holds a
    partial message): the partial bytes are useless without their end, so we
    return (None, buf). The caller treats it like a disconnect; a non-empty
    leftover tells it that a partial message was lost (worth logging).

    Raises MessageTooLarge if more than MAX_MESSAGE_BYTES arrive without "\\n".
    socket errors (timeout, reset) are left to the caller.
    """
    while True:
        # 1. A full message may already be waiting in the buffer
        #    (e.g. two requests arrived in one recv()).
        idx = buf.find(DELIMITER)
        if idx != -1:
            return buf[:idx], buf[idx + 1:]

        if len(buf) > MAX_MESSAGE_BYTES:
            raise MessageTooLarge(f"no delimiter after {len(buf)} bytes")

        # 2. Not yet - read more bytes from TCP.
        chunk = sock.recv(RECV_CHUNK)
        if not chunk:
            # b"" == the peer sent FIN. If buf is not empty, the peer
            # disconnected in the middle of a message.
            return None, buf
        buf += chunk
