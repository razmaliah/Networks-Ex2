# client.py
"""
EX2 - JSON-over-TCP client

Two ways to use it:

  one-shot (handy for scripts and for the examples in the assignment):
      python client.py --host 127.0.0.1 --port 5555 --mode calc --expr "1+2*3"
      python client.py --host 127.0.0.1 --port 5555 --mode gpt  --prompt "count to 10"

  interactive (no --mode): a menu that lets you send many requests over ONE
  connection without restarting the client:
      python client.py --host 127.0.0.1 --port 5554

The client does not know (or care) whether host:port is the real server or
the proxy - that is the whole point of the proxy being protocol-compatible.

Given in the course skeleton:
    build_calc_request / build_gpt_request  - request dicts (match protocol.md)
    PRESET_EXPRESSIONS                      - ready-made expressions for the menu
    print_response                          - pretty printer
    main                                    - argument parsing and routing

Implemented by us (the skeleton's TODOs):
    recv_line()            framing, in framing.py (same code as server and proxy).
    Connection.request()   sends one framed request and waits for its ONE response.
    Connection.close()     shutdown() + close(), so the other side sees a FIN;
                           calling it twice is safe.
    interactive_loop()     menu: preset expression / typed expression / GPT prompt /
                           toggle the cache option / quit - all over ONE connection.
"""
import argparse
import json
import socket
import sys
from typing import Any, Dict, Optional

from framing import MessageTooLarge, recv_line, send_json  # shared framing (see framing.py)

# A few expressions the user can pick from the menu. The last ones use the
# comparisons and and/or/not that we added to the server.
PRESET_EXPRESSIONS = [
    "1+2*3",
    "sin(max(2, 3*4, 5) / 7) * 3",
    "sqrt(16) + 2**10 % 7",
    "1 < 2 and 3 >= 4",
    "not (pi > 3) or e < 3",
    "1 < 2 < 3",
]


# ======================================================================
# Request builders (GIVEN - keep them in sync with protocol.md)
# ======================================================================
def build_calc_request(expr: str, use_cache: bool = True) -> Dict[str, Any]:
    return {"mode": "calc", "data": {"expr": expr}, "options": {"cache": use_cache}}


def build_gpt_request(prompt: str, use_cache: bool = True) -> Dict[str, Any]:
    return {"mode": "gpt", "data": {"prompt": prompt}, "options": {"cache": use_cache}}


def print_response(resp: Optional[Dict[str, Any]]) -> None:
    if resp is None:
        print("!! no response (connection closed by the other side)")
        return
    print(json.dumps(resp, ensure_ascii=False, indent=2))


# ======================================================================
# Framing
# ======================================================================
# recv_line() / send_json() come from framing.py - the same code the server
# and the proxy use, so all three agree on where a message ends.


# ======================================================================
# One open connection (implemented by us)
# ======================================================================
class Connection:
    """
    ONE TCP connection to the server or the proxy, plus the receive buffer
    that framing needs between calls. Open it once, send many requests,
    then close it - that is what "persistent connection" means.
    """

    def __init__(self, host: str, port: int, timeout: float = 10.0):
        # A real GPT call can take several seconds - do not make the timeout too small.
        self.sock: Optional[socket.socket] = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""

    def request(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Send `payload` as ONE framed message and return the ONE response dict.

        Returns None if the connection is unusable: the other side closed it
        before answering, it timed out, or a socket error occurred. A response
        that is not valid JSON is turned into a local error dict
        ({"ok": false, "error": ...}) so callers always get the same shape.
        """
        if self.sock is None:
            return None
        try:
            send_json(self.sock, payload)
            line, self.buf = recv_line(self.sock, self.buf)
        except socket.timeout:
            # The answer may still arrive later and would then be read as the
            # answer to the NEXT request - so this connection is no longer
            # trustworthy. Close it; the caller sees None.
            print(f"!! no response within {self.sock.gettimeout()} s - closing the connection")
            self.close()
            return None
        except (OSError, MessageTooLarge) as e:
            print(f"!! connection error: {e}")
            self.close()
            return None

        if line is None:
            return None  # peer closed the connection
        try:
            return json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            return {"ok": False, "error": f"Client: malformed response ({e})"}

    def close(self) -> None:
        """
        Close cleanly and idempotently (calling it twice is fine).

        shutdown(SHUT_WR) sends our FIN first - the server's recv() returns b""
        and its loop ends (visible as FIN in Wireshark). close() then releases
        the socket.
        """
        if self.sock is None:
            return
        try:
            self.sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass  # already disconnected by the other side - nothing to shut down
        finally:
            self.sock.close()
            self.sock = None

    # Allow `with Connection(...) as c:`
    def __enter__(self) -> "Connection":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def request(host: str, port: int, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One-shot helper: open, send one request, close. Used by --mode."""
    with Connection(host, port) as conn:
        return conn.request(payload)


# ======================================================================
# Interactive mode (implemented by us)
# ======================================================================
MENU = """
--- EX2 client -------------------------------------------
  1) calc  - pick a preset expression
  2) calc  - type an expression (arithmetic or logical)
  3) gpt   - type a prompt
  4) toggle cache option (currently: {cache})
  q) quit
----------------------------------------------------------
> """


def interactive_loop(conn: Connection) -> None:
    """
    Menu loop. Every request goes over the SAME connection `conn`.

    * empty input / unknown choice -> message, show the menu again
    * Ctrl+C or Ctrl+D (EOF)       -> treated like "q", main() closes cleanly
    * request() returns None       -> the other side closed the connection:
                                      tell the user and stop (no auto-reconnect)
    """
    use_cache = True
    while True:
        try:
            choice = input(MENU.format(cache="on" if use_cache else "off")).strip().lower()

            if choice == "q":
                return
            if choice == "4":
                use_cache = not use_cache
                continue

            if choice == "1":
                for i, expr in enumerate(PRESET_EXPRESSIONS, start=1):
                    print(f"  {i}) {expr}")
                pick = input("expression number> ").strip()
                if not pick.isdigit() or not 1 <= int(pick) <= len(PRESET_EXPRESSIONS):
                    print("!! please enter a number from the list")
                    continue
                payload = build_calc_request(PRESET_EXPRESSIONS[int(pick) - 1], use_cache)
            elif choice == "2":
                expr = input("expression> ").strip()
                if not expr:
                    print("!! empty expression")
                    continue
                payload = build_calc_request(expr, use_cache)
            elif choice == "3":
                prompt = input("prompt> ").strip()
                if not prompt:
                    print("!! empty prompt")
                    continue
                payload = build_gpt_request(prompt, use_cache)
            else:
                print("!! unknown choice")
                continue
        except (KeyboardInterrupt, EOFError):
            print()
            return

        resp = conn.request(payload)
        print_response(resp)
        if resp is None:
            print("!! the connection is closed - restart the client to continue")
            return


# ======================================================================
# Entry point (GIVEN)
# ======================================================================
def main() -> None:
    ap = argparse.ArgumentParser(description="EX2 client (calc / gpt over JSON TCP)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555, help="server or proxy port")
    ap.add_argument("--mode", choices=["calc", "gpt"], help="one-shot mode; omit for the interactive menu")
    ap.add_argument("--expr", help="expression for --mode calc")
    ap.add_argument("--prompt", help="prompt for --mode gpt")
    ap.add_argument("--no-cache", action="store_true", help="send options.cache=false")
    args = ap.parse_args()

    try:
        if args.mode is None:
            with Connection(args.host, args.port) as conn:
                interactive_loop(conn)
            return

        if args.mode == "calc":
            if not args.expr:
                sys.exit("Missing --expr")
            payload = build_calc_request(args.expr, not args.no_cache)
        else:
            if not args.prompt:
                sys.exit("Missing --prompt")
            payload = build_gpt_request(args.prompt, not args.no_cache)

        print_response(request(args.host, args.port, payload))
    except ConnectionRefusedError:
        sys.exit(f"Could not connect to {args.host}:{args.port} - is the server/proxy running?")


if __name__ == "__main__":
    main()
