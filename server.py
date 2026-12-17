# server.py
"""
EX2 - Application-layer lab: JSON-over-TCP server

Run:
    python server.py --host 127.0.0.1 --port 5555 --cache-size 128

The server accepts TCP connections, reads application-layer messages
(ONE JSON object per line, terminated by "\\n" - see protocol.md), and
answers each one with a single JSON response. Two request types are
supported: mode="calc" and mode="gpt".

Given in the course skeleton:
    LRUCache        - small LRU cache based on OrderedDict (server-side cache).
    safe_eval_expr  - safe ARITHMETIC evaluation using the `ast` module. No eval()!
    call_gpt        - stub that answers without any API key.
    handle_request  - validates a parsed request dict and dispatches to calc / gpt.
    send_json       - serialises a response dict and writes it to the socket.
    serve           - accept loop, one thread per client connection.

Implemented by us (the skeleton's TODOs):
    recv_line()      framing, in framing.py (shared with client.py and proxy.py).
    handle_client()  persistent connection: many requests per connection, and
                     an error response (connection stays open) for bad JSON,
                     unknown mode, invalid expression; a disconnect in the
                     middle of a message is handled without crashing.
    _eval_node()     comparisons (< <= == != > >=, also chained: 1 < 2 < 3)
                     and and / or / not.
    safe_eval_expr() a boolean result stays a bool -> JSON true / false;
                     an arithmetic result is a float -> JSON number.
                     Limits on expression length and exponent size.
    serve()          accept() wakes up every ACCEPT_POLL_SECONDS so Ctrl+C
                     stops the server on Windows (needed for scenario 3).

Not implemented (optional in the assignment):
    call_gpt() still uses the stub - no API key is needed to run the system.
"""
import argparse
import ast
import collections
import json
import math
import operator
import socket
import threading
import time
from typing import Any, Dict, Optional, Tuple

from framing import MessageTooLarge, recv_line, send_json  # shared framing (see framing.py)

ACCEPT_POLL_SECONDS = 0.5  # how often accept() wakes up so Ctrl+C is noticed

# ======================================================================
# LRU cache (GIVEN)
# ======================================================================
class LRUCache:
    """
    Minimal LRU cache built on OrderedDict.

    * get() moves the key to the "most recently used" end.
    * set() inserts/updates and evicts the LEAST recently used entry
      (the one at the front) when capacity is exceeded.

    You will need a cache in proxy.py as well. You may reuse this class, but
    think carefully about what the KEY should be there (see proxy.py).
    """

    def __init__(self, capacity: int = 128):
        self.capacity = capacity
        self._d: "collections.OrderedDict[str, Any]" = collections.OrderedDict()
        self._lock = threading.Lock()  # several client threads share one cache

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            if key not in self._d:
                return None
            self._d.move_to_end(key)
            return self._d[key]

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            if len(self._d) > self.capacity:
                self._d.popitem(last=False)

    def __len__(self) -> int:
        return len(self._d)


# ======================================================================
# Safe expression evaluation (GIVEN for arithmetic, booleans added by us)
# ======================================================================
# We never call eval(). The expression is parsed into an AST and only the
# node types / operators / functions listed below are allowed. Anything
# else raises ValueError, which handle_request turns into an error response.

_ALLOWED_FUNCS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "sqrt": math.sqrt,
    "log": math.log, "exp": math.exp, "max": max, "min": min, "abs": abs,
}
_ALLOWED_CONSTS = {"pi": math.pi, "e": math.e}

# Arithmetic operators: binary (BinOp) and unary (UnaryOp).
_ALLOWED_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
    # `not x` is a UnaryOp, so it lives here next to unary minus/plus.
    # operator.not_ always returns a real bool -> JSON true/false.
    ast.Not: operator.not_,
}

# Comparison operators (ast.Compare). Anything else (`is`, `in`, ...) is rejected.
_ALLOWED_CMP_OPS: Dict[type, Any] = {
    ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
    ast.Gt: operator.gt, ast.GtE: operator.ge,
}

# Limits against expressions that would freeze the server thread
# (e.g. 9**9**9 is an int with ~370 million digits).
MAX_EXPR_LEN = 1000
MAX_POW_EXPONENT = 10_000


def _eval_node(node: ast.AST) -> Any:
    """Recursively evaluate a restricted AST node."""
    # --- numbers --------------------------------------------------------
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        # bool is a subclass of int, so `True` / `False` literals are accepted
        # on purpose (e.g. "True and 1 < 2"). Documented in protocol.md.
        raise ValueError("illegal constant type")

    # --- named constants (pi, e) ---------------------------------------
    if isinstance(node, ast.Name):
        if node.id in _ALLOWED_CONSTS:
            return _ALLOWED_CONSTS[node.id]
        raise ValueError(f"unknown symbol {node.id!r}")

    # --- unary / binary arithmetic -------------------------------------
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_OPS:
        return _ALLOWED_OPS[type(node.op)](_eval_node(node.operand))

    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_POW_EXPONENT:
            raise ValueError(f"exponent too large (max {MAX_POW_EXPONENT})")
        return _ALLOWED_OPS[type(node.op)](left, right)

    # --- function calls -------------------------------------------------
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise ValueError("illegal function call")
        if node.keywords:
            raise ValueError("keyword arguments are not allowed")
        args = [_eval_node(a) for a in node.args]
        return _ALLOWED_FUNCS[node.func.id](*args)

    # --- comparisons ----------------------------------------------------
    # `1 < 2` is parsed into ast.Compare(left=1, ops=[Lt()], comparators=[2]).
    # CHAINED comparisons: `1 < 2 < 3` is ONE Compare node with
    # ops=[Lt(), Lt()] and comparators=[2, 3], meaning (1 < 2) and (2 < 3).
    # Like Python: each operand is evaluated at most once, and we stop at the
    # first False (the remaining operands are not evaluated at all).
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left)
        for op, right_node in zip(node.ops, node.comparators):
            if type(op) not in _ALLOWED_CMP_OPS:
                raise ValueError(f"illegal comparison operator {type(op).__name__}")
            right = _eval_node(right_node)
            if not _ALLOWED_CMP_OPS[type(op)](left, right):
                return False          # short-circuit: one link failed
            left = right              # the right side is the left side of the next link
        return True

    # --- and / or -------------------------------------------------------
    # `a and b and c` is ONE ast.BoolOp(op=ast.And(), values=[a, b, c]).
    # Our semantics (protocol.md): short-circuit like Python, but the result
    # is ALWAYS a bool: "1 and 2" -> True (Python would give 2).
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for value in node.values:
                if not _eval_node(value):
                    return False      # short-circuit: the rest is not evaluated
            return True
        if isinstance(node.op, ast.Or):
            for value in node.values:
                if _eval_node(value):
                    return True       # short-circuit
            return False
        raise ValueError("illegal boolean operator")

    raise ValueError("illegal expression")


def safe_eval_expr(expr: str):
    """
    Parse `expr` and evaluate it safely (no eval()).

    Raises SyntaxError (cannot parse) or ValueError (parsed, but not allowed)
    - both are turned into an error response by handle_request().

    Result types (protocol.md):
        * comparisons and and/or/not  -> Python bool -> JSON true / false
        * everything else             -> float       -> JSON number
    Mixed expressions follow Python: (1 < 2) + 1 is arithmetic -> 2.0.

    Edge cases: empty / very long expressions and huge exponents raise
    ValueError; 1/0 -> ZeroDivisionError; sqrt(-1) -> ValueError (math domain);
    results too big for a float -> OverflowError. handle_request() turns all
    of them into an error response.
    """
    if len(expr) > MAX_EXPR_LEN:
        raise ValueError(f"expression too long (max {MAX_EXPR_LEN} characters)")
    tree = ast.parse(expr, mode="eval")
    value = _eval_node(tree.body)
    if isinstance(value, bool):
        return value          # stays a bool -> json.dumps writes true / false
    return float(value)


# ======================================================================
# GPT component (GIVEN stub - we did not add a real model, it is optional)
# ======================================================================
def call_gpt(prompt: str) -> str:
    """
    Default fallback so the whole system runs WITHOUT an API key.

    The request still travels through our protocol (mode="gpt"), which is
    what the assignment checks. A real model call would go here, with the
    key loaded from .env (never hard-coded, never in the ZIP).
    """
    return f"[GPT-STUB] Received a prompt of {len(prompt)} characters."


# ======================================================================
# Request handling (GIVEN - adjust if you change the protocol)
# ======================================================================
def make_error(message: str) -> Dict[str, Any]:
    """Build an error response. Keep the shape consistent with protocol.md."""
    return {"ok": False, "error": message}


def handle_request(msg: Dict[str, Any], cache: LRUCache) -> Dict[str, Any]:
    """
    Take ONE parsed request dict and return ONE response dict.
    Pure application logic: no sockets here, which makes it easy to test.
    """
    if not isinstance(msg, dict):
        return make_error("Bad request: expected a JSON object")

    mode = msg.get("mode")
    data = msg.get("data") or {}
    options = msg.get("options") or {}
    if not isinstance(data, dict) or not isinstance(options, dict):
        return make_error("Bad request: 'data' and 'options' must be JSON objects")
    use_cache = bool(options.get("cache", True))

    started = time.time()
    # Same key rule as the proxy (protocol.md): mode + data, NOT options.
    # options only say HOW to serve the request (use the cache or not), not
    # WHAT is asked, so {"cache": true} and {} must hit the same entry.
    cache_key = json.dumps({"mode": mode, "data": data}, sort_keys=True)

    if use_cache:
        hit = cache.get(cache_key)
        if hit is not None:
            took = int((time.time() - started) * 1000)
            return {"ok": True, "result": hit, "meta": {"from_cache": True, "took_ms": took}}

    try:
        if mode == "calc":
            expr = data.get("expr")
            if not expr or not isinstance(expr, str):
                return make_error("Bad request: 'expr' is required (string)")
            result = safe_eval_expr(expr)
        elif mode == "gpt":
            prompt = data.get("prompt")
            if not prompt or not isinstance(prompt, str):
                return make_error("Bad request: 'prompt' is required (string)")
            result = call_gpt(prompt)
        else:
            return make_error(f"Bad request: unknown mode {mode!r}")
    except NotImplementedError as e:
        return make_error(f"Not implemented: {e}")
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError, TypeError) as e:
        return make_error(f"Bad expression: {e}")

    took = int((time.time() - started) * 1000)
    if use_cache:
        cache.set(cache_key, result)
    return {"ok": True, "result": result, "meta": {"from_cache": False, "took_ms": took}}


# ======================================================================
# Framing and per-connection loop (implemented by us)
# ======================================================================
# send_json() and recv_line() live in framing.py (shared with client.py and
# proxy.py) so all three components frame messages in exactly the same way.


def handle_client(conn: socket.socket, addr, cache: LRUCache) -> None:
    """
    Serve ONE client for the whole lifetime of its connection (persistent
    connection): many requests, exactly one response for each, until the
    client closes its side.

    Error policy (documented in protocol.md):
        * malformed JSON / not UTF-8 -> error response, connection stays OPEN.
          The "\\n" delimiter was found, so framing is still in sync and the
          next line is a fresh message.
        * message larger than MAX_MESSAGE_BYTES -> error response, then CLOSE.
          We never found the end of that message, so framing is lost.
        * unknown mode / bad expression -> handle_request() returns an error dict.
        * unexpected bug inside handle_request -> "Internal error" response,
          the thread keeps serving.
        * client disconnects mid-message / socket errors -> log and clean up,
          never crash the thread.
    """
    print(f"[server] + connection from {addr}")
    buf = b""
    served = 0
    with conn:
        try:
            while True:
                try:
                    line, buf = recv_line(conn, buf)
                except MessageTooLarge as e:
                    send_json(conn, make_error(f"Bad request: message too large ({e})"))
                    break
                if line is None:
                    if buf:
                        print(f"[server] ! {addr} disconnected mid-message "
                              f"({len(buf)} bytes without a delimiter were dropped)")
                    break  # client closed the connection

                try:
                    msg = json.loads(line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError) as e:
                    resp = make_error(f"Bad request: malformed JSON ({e})")
                else:
                    try:
                        resp = handle_request(msg, cache)
                    except Exception as e:  # never let a bug kill the connection thread
                        print(f"[server] ! internal error for {addr}: {e!r}")
                        resp = make_error("Internal error")

                send_json(conn, resp)
                served += 1
        except OSError as e:  # ConnectionResetError, BrokenPipeError, timeouts ...
            print(f"[server] ! socket error with {addr}: {e!r}")
    print(f"[server] - connection from {addr} closed ({served} request(s) served)")


# ======================================================================
# Accept loop (GIVEN)
# ======================================================================
def serve(host: str, port: int, cache_size: int) -> None:
    cache = LRUCache(cache_size)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((host, port))
        srv.listen(16)
        # On Windows a blocking accept() cannot be interrupted by Ctrl+C, so we
        # wake up every ACCEPT_POLL_SECONDS to let KeyboardInterrupt through
        # (needed for scenario 3: shutting the server down).
        srv.settimeout(ACCEPT_POLL_SECONDS)
        print(f"[server] listening on {host}:{port} (cache size={cache_size})")
        try:
            while True:
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                conn.settimeout(None)  # the client socket itself is blocking
                threading.Thread(target=handle_client, args=(conn, addr, cache), daemon=True).start()
        except KeyboardInterrupt:
            # Scenario 3 in the assignment asks you to shut the server down
            # while the proxy keeps running - Ctrl+C here is enough.
            print("\n[server] shutting down")


def main() -> None:
    ap = argparse.ArgumentParser(description="EX2 JSON-over-TCP server (calc / gpt)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--cache-size", type=int, default=128)
    args = ap.parse_args()
    serve(args.host, args.port, args.cache_size)


if __name__ == "__main__":
    main()
