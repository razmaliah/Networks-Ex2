# EX2 - Application Layer Lab

A client / caching proxy / server system over raw TCP sockets. All three speak
one JSON application-layer protocol, described in [protocol.md](protocol.md).

```
client  --TCP-->  proxy (port 5554, LRU cache)  --TCP-->  server (port 5555, calc + gpt)
```

The client can also talk to the server directly: it only needs a host and a port,
and cannot tell whether a server or a proxy is on the other side.

## Requirements

* Python 3.10 or newer. The server, proxy and client need **no extra packages** (standard library only).
* The dashboard (Part C) and the tests need the packages in `requirements.txt`: `pip install -r requirements.txt`
  (`run_dashboard.bat` does this for you).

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

## Dashboard v2 (Part C)

The PCAP dashboard from assignment 1, extended to version 2. The first commit of `dashboard/` in this
repository is an unchanged copy of version 1 (razmaliah/networks-ex1 at commit 837931d); everything after
it is the extension.

* **Windows:** double-click `run_dashboard.bat`. **macOS / Linux:** `./run_dashboard.sh`.
  The first run creates `.venv` and installs the packages. The dashboard opens at http://localhost:8501.
* Manually: `pip install -r requirements.txt`, then `streamlit run dashboard/app.py`.

Load one of the files in `captures/`. Version 1's tabs (summary, packets, HTTP transactions, AI questions)
work as before. Version 2 adds the **Flows** tab:

* every TCP / UDP flow in the capture (5-tuple, both directions together; a new SYN after FIN / RST on
  the same 5-tuple starts a new flow, like Wireshark's `tcp.stream`), with client, server, start, end,
  duration and packet count;
* for the selected flow: the basic features of its first 30 packets (size, direction, IAT, packets and
  bytes per direction, duration; shorter flows are padded with 0) as a chart and a table;
* our extra features (direction changes, longest burst, payload share, IAT mean / std, TCP state, and
  application-layer features of our JSON protocol), each with what it describes and why it may help
  classify traffic;
* a CSV download with one feature row per flow.

The flow logic is in `dashboard/flows.py`. The AI tab needs a key only if you use it (see `.example.env`).

## Files

| File | What it is |
|------|------------|
| `server.py` | Server: calc (safe evaluation with `ast`, no `eval`) and gpt, persistent connections, error handling |
| `client.py` | Client: interactive menu or one-shot request |
| `proxy.py` | Caching proxy: LRU cache, hit / miss / bypass, keeps answering from the cache when the server is down |
| `framing.py` | Shared framing (one JSON object per line, ending with `\n`), used by all three |
| `protocol.md` | The protocol: messages, framing, success and error responses, cache key, eviction policy |
| `dashboard/` | The PCAP dashboard (v1 from assignment 1 + the Flows tab of v2); `flows.py` is the new part |
| `run_dashboard.bat` / `run_dashboard.sh` | One-click start of the dashboard |
| `tests/test_smoke.py` | Tests that start a real server and proxy and send them requests |
| `tests/test_analysis.py`, `tests/test_flows.py` | Dashboard tests: v1 parsing, and v2 flows and features (also on our 3 captures) |
| `captures/` | The three Wireshark recordings (server only, server + proxy, server shut down) |
| `docs/EX2_submission.docx` | The submission document; `docs/build/` generates it (see the README there) |

The code that came from the course skeleton and what we added is listed at the
top of `server.py`, `client.py` and `proxy.py`.

## Tests

```bash
python -m pytest tests -q
```
