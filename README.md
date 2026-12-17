# EX2 - Application Layer Lab

A client / caching proxy / server system over raw TCP sockets. All three speak
one JSON application-layer protocol, described in [protocol.md](protocol.md).

```
client  --TCP-->  proxy (port 5554, LRU cache)  --TCP-->  server (port 5555, calc + gpt)
```

The client can also talk to the server directly: it only needs a host and a port,
and cannot tell whether a server or a proxy is on the other side.

## Requirements

* Python 3.10 or newer. Running the system needs **no extra packages** (standard library only).
* `pytest`, only for running the tests: `pip install -r requirements.txt`

On Windows, if `python` is not found, use `py` instead (`py server.py ...`).

## Running

Each component runs in its own terminal. Start the server first, then the proxy.

```bash
# terminal 1 - server
python server.py --host 127.0.0.1 --port 5555 --cache-size 128

# terminal 2 - proxy in front of the server
python proxy.py --listen-port 5554 --server-port 5555 --cache-size 64

# terminal 3 - client, interactive menu (many requests over ONE connection)
python client.py --host 127.0.0.1 --port 5554
```

To work directly against the server, run the client with `--port 5555`.

### Client

Without `--mode` the client shows a menu: pick a preset expression, type an
arithmetic or logical expression, type a GPT prompt, toggle the cache option,
or quit (`q`, which closes the connection cleanly).

With `--mode` it sends one request, prints the response and exits:

```bash
python client.py --host 127.0.0.1 --port 5554 --mode calc --expr "sqrt(16)"
python client.py --host 127.0.0.1 --port 5554 --mode calc --expr "1 < 2 and not (3 > 4)"
python client.py --host 127.0.0.1 --port 5554 --mode gpt --prompt "count to 10"
python client.py --host 127.0.0.1 --port 5554 --mode calc --expr "sqrt(16)" --no-cache
```

### Command-line options

| Program | Options (defaults in parentheses) |
|---------|-----------------------------------|
| `server.py` | `--host` (127.0.0.1), `--port` (5555), `--cache-size` (128) |
| `proxy.py` | `--listen-host` (127.0.0.1), `--listen-port` (5554), `--server-host` (127.0.0.1), `--server-port` (5555), `--cache-size` (64) |
| `client.py` | `--host` (127.0.0.1), `--port` (5555), `--mode` (`calc` or `gpt`; without it: menu), `--expr`, `--prompt`, `--no-cache` (sends `options.cache = false`) |

Stop the server or the proxy with `Ctrl+C`.

### GPT

`gpt` requests go through the whole system (client, proxy, server) like `calc`
requests. The server answers them with the stub that came with the skeleton
(`[GPT-STUB] Received a prompt of N characters.`), so no API key is needed.
Connecting a real model was optional in the assignment and was not done.

## Files

| File | What it is |
|------|------------|
| `server.py` | Server: calc (safe evaluation with `ast`, no `eval`) and gpt, persistent connections, error handling |
| `client.py` | Client: interactive menu or one-shot request |
| `proxy.py` | Caching proxy: LRU cache, hit / miss / bypass, keeps answering from the cache when the server is down |
| `framing.py` | Shared framing (one JSON object per line, ending with `\n`), used by all three |
| `protocol.md` | The protocol: messages, framing, success and error responses, cache key, eviction policy |
| `tests/test_smoke.py` | Tests that start a real server and proxy and send them requests |
| `captures/` | The three Wireshark recordings (server only, server + proxy, server shut down) |
| `docs/EX2_submission.docx` | The submission document; `docs/build/` generates it (see the README there) |

The code that came from the course skeleton and what we added is listed at the
top of `server.py`, `client.py` and `proxy.py`.

## Tests

```bash
python -m pytest tests -q
```
