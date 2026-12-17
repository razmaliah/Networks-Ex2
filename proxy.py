# proxy.py
"""
EX2 - Caching proxy

        client  <--TCP-->  proxy  <--TCP-->  server

Run:
    python proxy.py --listen-port 5554 --server-port 5555 --cache-size 64
    python client.py --host 127.0.0.1 --port 5554 --mode calc --expr "sqrt(16)"

The proxy speaks the SAME application protocol as the server (protocol.md),
so the client cannot tell them apart. Simply copying bytes in both
directions would not be enough: the proxy would then have no idea where
one request ends and the next begins, so it could never answer from a
cache. The proxy therefore:
    1. read ONE complete request from the client (framing),
    2. look it up in its cache,
    3. on a HIT  answer the client itself - the server is never contacted,
    4. on a MISS forward the request to the server, store the answer, reply,
    5. keep working (for cached requests!) when the server is down.

Given in the course skeleton:
    argument parsing, the listening socket, one thread per client connection,
    the overall shape of handle_client().

Implemented by us (the skeleton's TODOs):
    recv_line()          framing, in framing.py (same code as server and client).
    cache_key()          mode + data with sort_keys; options are NOT part of the key.
    ProxyCache           LRU on an OrderedDict, with a lock (shared by all threads).
    forward_to_server()  a NEW TCP connection to the server for every miss.
    handle_client()      many requests per connection; hit / miss / bypass
                         (options.cache = false); only ok=true answers are
                         cached; adds meta.proxy_cache; "Server unavailable"
                         error when the server is down.
"""
import argparse
import json
import socket
import collections
import copy
import threading
from typing import Any, Dict, Optional

from framing import MessageTooLarge, recv_line, send_json  # shared framing (see framing.py)

ACCEPT_POLL_SECONDS = 0.5  # how often accept() wakes up so Ctrl+C is noticed

UPSTREAM_TIMEOUT = 15.0  # seconds to wait for the server (a real GPT call can be slow)


# ======================================================================
# Framing
# ======================================================================
# recv_line() / send_json() come from framing.py (shared with server/client).
# The proxy MUST frame: to answer from a cache it has to know where one
# request ends and the next begins - blind byte copying would not allow that.


def make_error(message: str) -> Dict[str, Any]:
    """Error response in the same shape the server uses (protocol.md)."""
    return {"ok": False, "error": message}


# ======================================================================
# Cache (implemented by us)
# ======================================================================
def cache_key(request: Dict[str, Any]) -> str:
    """
    Return a string that identifies "the same request" for caching purposes.

    Our rule (protocol.md):
        * key = mode + data. `options` are NOT part of the key - they say HOW
          to serve the request, not WHAT is asked.
        * sort_keys=True, so {"a":1,"b":2} and {"b":2,"a":1} give the same key.
        * no normalisation of the text: "1+2" and "1 + 2" are different keys
          (a miss costs one extra server round trip, never a wrong answer).
        * options.cache == false (skip lookup AND do not store) is decided in
          handle_client(), not here.
    """
    return json.dumps({"mode": request.get("mode"), "data": request.get("data")},
                      sort_keys=True, ensure_ascii=False)


class ProxyCache:
    """
    Stores responses keyed by cache_key().

    Eviction policy: LRU (Least Recently Used).
        An OrderedDict keeps the keys in usage order: the front is the least
        recently used, the end the most recently used.
        * get() on a hit moves the key to the end      - O(1)
        * put() inserts at the end; if the cache is now over capacity, the
          entry at the front (least recently used) is removed - O(1)
    Why LRU: a request that was asked recently is likely to be asked again
    (the scenarios repeat the same request), and it is simple to explain.

    One ProxyCache is shared by all client threads, so every access is
    protected by a lock. hits / misses are counted for the report.
    """

    def __init__(self, capacity: int):
        self.capacity = capacity
        self.hits = 0
        self.misses = 0
        self._lock = threading.Lock()
        self._entries: "collections.OrderedDict[str, Dict[str, Any]]" = collections.OrderedDict()

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        """Return a COPY of the stored response (or None) and count hit / miss."""
        with self._lock:
            if key not in self._entries:
                self.misses += 1
                return None
            self.hits += 1
            self._entries.move_to_end(key)  # now the most recently used
            # a copy, so the caller can add its own meta without changing the cache
            return copy.deepcopy(self._entries[key])

    def put(self, key: str, response: Dict[str, Any]) -> None:
        if self.capacity <= 0:
            return  # cache disabled
        with self._lock:
            self._entries[key] = copy.deepcopy(response)
            self._entries.move_to_end(key)
            if len(self._entries) > self.capacity:
                evicted, _ = self._entries.popitem(last=False)  # least recently used
                print(f"[proxy]   evicted (LRU): {evicted}")

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


# ======================================================================
# Upstream (implemented by us)
# ======================================================================
def forward_to_server(server_host: str, server_port: int,
                      request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Send ONE request to the real server and return its ONE response dict.
    Return None if the server cannot be reached or disconnects before answering.

    Our choice (protocol.md): a NEW TCP connection to the server for every
    forwarded request (= every cache miss). In Wireshark each miss is a full
    SYN ... request ... response ... FIN exchange on port 5555, and a hit
    shows no packets to 5555 at all. It also needs no reconnect logic when
    the server is restarted (scenario 3).

    Any failure (refused, timeout, closed before answering, garbage answer)
    returns None - the exception never reaches the client thread.
    """
    try:
        with socket.create_connection((server_host, server_port), timeout=UPSTREAM_TIMEOUT) as up:
            send_json(up, request)
            line, _ = recv_line(up, b"")
            try:
                up.shutdown(socket.SHUT_WR)  # our FIN: we are done with this connection
            except OSError:
                pass
        if line is None:
            return None  # server closed before answering
        return json.loads(line.decode("utf-8"))
    except (OSError, MessageTooLarge, json.JSONDecodeError, UnicodeDecodeError) as e:
        # OSError covers ConnectionRefusedError, socket.timeout, ConnectionResetError
        print(f"[proxy] ! upstream {server_host}:{server_port} failed: {e!r}")
        return None


# ======================================================================
# Per-client loop (implemented by us)
# ======================================================================
def handle_client(conn: socket.socket, addr, cache: ProxyCache,
                  server_host: str, server_port: int) -> None:
    """
    Serve ONE client connection: many requests, one response each.
    The client connection stays open (persistent) while each cache miss
    opens its own short connection to the server.

    For every complete line from the client:
        a. invalid JSON         -> the proxy answers with an error itself
                                   (no cache key can be built; server not contacted)
        b. not cacheable        -> forward without caching. That is:
                                   options.cache == false, or the request is
                                   not a JSON object (the server returns the error)
        c. HIT                  -> answer from the cache, server NOT contacted
        d. MISS                 -> forward_to_server()
             - None (server down) -> error response "Server unavailable ..."
             - ok == true         -> store, then answer
             - ok == false        -> answer, but do NOT store (may be temporary)
    The proxy adds meta.proxy_cache = "hit" / "miss" / "bypass" so the
    client (and the Wireshark payload) shows who answered.
    """
    print(f"[proxy] + connection from {addr}")
    buf = b""
    with conn:
        try:
            while True:
                try:
                    line, buf = recv_line(conn, buf)
                except MessageTooLarge as e:
                    send_json(conn, make_error(f"Bad request: message too large ({e})"))
                    break  # framing lost - close this client connection
                if line is None:
                    break

                resp = _serve_one(line, cache, server_host, server_port)
                send_json(conn, resp)
        except OSError as e:
            print(f"[proxy] ! socket error with {addr}: {e!r}")
    print(f"[proxy] - connection from {addr} closed  (hits={cache.hits}, misses={cache.misses})")


def _serve_one(line: bytes, cache: ProxyCache,
               server_host: str, server_port: int) -> Dict[str, Any]:
    """Turn ONE request line into ONE response dict (hit / miss / bypass / error)."""
    try:
        req = json.loads(line.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        print("[proxy]   bad JSON - answered by the proxy")
        return make_error(f"Bad request: malformed JSON ({e})")

    options = req.get("options") if isinstance(req, dict) else None
    cacheable = isinstance(req, dict) and not (
        isinstance(options, dict) and options.get("cache") is False)

    key = cache_key(req) if cacheable else None
    if key is not None:
        hit = cache.get(key)
        if hit is not None:
            print(f"[proxy]   HIT  {key}   (hits={cache.hits}, misses={cache.misses})")
            _mark(hit, "hit")
            return hit
        print(f"[proxy]   MISS {key} -> forwarding to {server_host}:{server_port}")
    else:
        print("[proxy]   BYPASS (not cacheable) -> forwarding")

    resp = forward_to_server(server_host, server_port, req)
    if resp is None:
        return make_error(f"Server unavailable: {server_host}:{server_port} could not be "
                          f"reached and the request is not in the proxy cache")

    if key is not None and isinstance(resp, dict) and resp.get("ok") is True:
        cache.put(key, resp)
    if isinstance(resp, dict):
        _mark(resp, "miss" if key is not None else "bypass")
    return resp


def _mark(resp: Dict[str, Any], status: str) -> None:
    """Add meta.proxy_cache = hit / miss / bypass (protocol.md)."""
    meta = resp.get("meta")
    if not isinstance(meta, dict):
        meta = resp["meta"] = {}
    meta["proxy_cache"] = status


# ======================================================================
# Accept loop (GIVEN)
# ======================================================================
def serve(listen_host: str, listen_port: int, server_host: str, server_port: int,
          cache_size: int) -> None:
    cache = ProxyCache(cache_size)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((listen_host, listen_port))
        srv.listen(16)
        # Same as server.py: wake up periodically so Ctrl+C works on Windows.
        srv.settimeout(ACCEPT_POLL_SECONDS)
        print(f"[proxy] {listen_host}:{listen_port} -> {server_host}:{server_port} (cache size={cache_size})")
        try:
            while True:
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                conn.settimeout(None)  # the client socket itself is blocking
                threading.Thread(target=handle_client,
                                 args=(conn, addr, cache, server_host, server_port),
                                 daemon=True).start()
        except KeyboardInterrupt:
            print(f"\n[proxy] shutting down (hits={cache.hits}, misses={cache.misses})")


def main() -> None:
    ap = argparse.ArgumentParser(description="EX2 caching proxy")
    ap.add_argument("--listen-host", default="127.0.0.1")
    ap.add_argument("--listen-port", type=int, default=5554)
    ap.add_argument("--server-host", default="127.0.0.1")
    ap.add_argument("--server-port", type=int, default=5555)
    ap.add_argument("--cache-size", type=int, default=64)
    args = ap.parse_args()
    serve(args.listen_host, args.listen_port, args.server_host, args.server_port, args.cache_size)


if __name__ == "__main__":
    main()
