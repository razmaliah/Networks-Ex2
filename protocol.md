# EX2 Application Protocol

The client, the proxy and the server all speak this one protocol over TCP.
The client cannot tell whether it is talking to the server or to the proxy.

## 1. Framing - where a message ends

* Every message is **one JSON object, UTF-8 encoded, followed by a single `\n`** (byte `0x0A`).
* `json.dumps()` never writes a raw newline (a newline inside a string is
  escaped as the two characters `\` `n`), so `\n` can never appear inside a message.
* **Why we need a delimiter:** TCP is a byte stream, not a message stream. One
  `send()` on one side is not one `recv()` on the other: a `recv()` can return
  half a message, exactly one message, or one and a half messages. The
  receiver (`framing.recv_line`) keeps a buffer, reads until it finds `\n`,
  returns that one message and keeps the leftover bytes for the next call.
* **Maximum message size:** 1 MiB. If more arrives without a `\n`, the receiver
  answers with an error and closes the connection, because it can no longer find
  where the message ends.
* **Disconnect in the middle of a message:** the partial bytes are discarded
  and the connection is treated as closed (the server logs how many bytes were lost).
* **Why a delimiter and not a length prefix:** JSON can never contain a raw
  `\n`, so a delimiter is enough. It is also human-readable in Wireshark
  (Follow TCP Stream shows one request per line).

All the framing code is in `framing.py` and shared by `server.py`, `client.py` and `proxy.py`.

## 2. Request

```json
{"mode": "calc", "data": {"expr": "sin(2+3*4)"}, "options": {"cache": true}}
{"mode": "gpt",  "data": {"prompt": "Write a short summary about computer networks"}, "options": {}}
```

| Field | Type | Required | Meaning |
|-------|------|----------|---------|
| `mode` | string | yes | `"calc"` or `"gpt"`. Any other value is an error. |
| `data` | object | yes | Parameters of the request (see below). |
| `data.expr` | string | for `calc` | Arithmetic or logical expression, at most 1000 characters. |
| `data.prompt` | string | for `gpt` | Text sent to the GPT component. |
| `options` | object | no | How to serve the request. Missing = `{}`. |
| `options.cache` | bool | no | Default `true`. `false` = do not read from or write to a cache (server or proxy). |

### Calc expressions

* Numbers, `pi`, `e`, `+ - * / // % **`, unary `-` / `+`.
* Functions: `sin cos tan sqrt log exp max min abs` (no keyword arguments).
* Comparisons: `< <= == != > >=`, including chained ones (`1 < 2 < 3` means `(1 < 2) and (2 < 3)`).
* Logical: `and`, `or`, `not`. They **short-circuit** like Python, but **always
  return a boolean**: `1 and 2` gives `true` (Python would give `2`), `0 or 5` gives `true`.
* `True` / `False` literals are accepted.
* Anything else (names, attributes, `import`, `is`, `in` ...) is rejected. There is no `eval()`:
  the expression is parsed with `ast` and only the nodes listed above are evaluated.
* Limits: exponent at most 10000 in absolute value (so `9**9**9` cannot freeze the server).

## 3. Responses

### Success

```json
{"ok": true, "result": 7.0, "meta": {"from_cache": false, "took_ms": 0}}
```

| Field | Type | Meaning |
|-------|------|---------|
| `ok` | bool | Always `true` on success. |
| `result` | number / bool / string | See below. |
| `meta.from_cache` | bool | `true` if the **server's** cache answered. |
| `meta.took_ms` | int | Processing time on the server, in milliseconds. |
| `meta.proxy_cache` | string | Added **only by the proxy**: `"hit"`, `"miss"` or `"bypass"` (see section 4). |

**Result type:**

* calc with an arithmetic result: a JSON **number** (always a float, e.g. `7.0`).
* calc with a boolean result (comparison / and / or / not): JSON **`true` / `false`**.
  `"1 < 2"` gives `"result": true`, not `1.0`. A mixed expression follows Python:
  `(1 < 2) + 1` is arithmetic and gives `2.0`.
* gpt: a JSON **string**.

### Error

```json
{"ok": false, "error": "Bad expression: division by zero"}
```

| Field | Type | Meaning |
|-------|------|---------|
| `ok` | bool | Always `false` on error. |
| `error` | string | Human-readable reason. The prefix tells the category. |
| `meta` | object | Optional. The proxy may add `meta.proxy_cache`. |

| Error prefix | When |
|--------------|------|
| `Bad request: malformed JSON` | The line is not valid JSON / UTF-8. The connection stays open. |
| `Bad request: expected a JSON object` | Valid JSON, but not an object (e.g. `[1,2]`). |
| `Bad request: 'data' and 'options' must be JSON objects` | |
| `Bad request: unknown mode` | `mode` is not `calc` / `gpt`. |
| `Bad request: 'expr' is required` / `'prompt' is required` | Field missing, empty or not a string. |
| `Bad request: message too large` | No `\n` within 1 MiB. The connection is **closed** after this response. |
| `Bad expression: ...` | Parse error, forbidden syntax, division by zero, `sqrt(-1)`, overflow, exponent too large ... |
| `Internal error` | An unexpected bug on the server. The connection stays open. |
| `Server unavailable: ...` | **Proxy only**: cache miss and the server cannot be reached (section 4). |

**Exactly one response for every request**, in the order the requests were sent.

## 4. Connections

* **Persistent connections:** the server and the proxy keep a client connection open
  and answer any number of requests on it until the client closes its side
  (`shutdown(SHUT_WR)` sends a FIN, the peer's `recv()` returns `b""`).
* **Proxy to server:** the proxy opens a **new TCP connection for every forwarded
  request** (every cache miss / bypass) and closes it after the one response.
  In Wireshark every miss is a full SYN, request, response, FIN exchange to the
  server port, while a hit produces **no packets to the server at all**. It also
  needs no reconnect logic when the server is restarted.

## 5. Proxy cache

### Cache key

`key = json.dumps({"mode": mode, "data": data}, sort_keys=True)`

* **`mode` + `data` only.** `options` are not part of the key: they say *how* to
  serve the request, not *what* is asked. So `{"cache": true}` and `{}` share one entry.
* `sort_keys=True`: `{"a":1,"b":2}` and `{"b":2,"a":1}` are the same request.
* No text normalisation: `"1+2"` and `"1 + 2"` are different keys. At worst this
  costs one extra trip to the server, never a wrong answer.
* The server's own cache uses the same key rule.

### When the cache is used

| Situation | Proxy behaviour | `meta.proxy_cache` |
|-----------|-----------------|--------------------|
| Key in the cache (**HIT**) | Answers from the cache. The server is **not** contacted. | `"hit"` |
| Key not in the cache (**MISS**) | Forwards to the server. Stores the response **only if `ok` is `true`**, then answers. | `"miss"` |
| `options.cache == false`, or the request is not a JSON object | Forwards without looking up or storing. | `"bypass"` |
| Invalid JSON | The proxy answers the error itself (no key can be built). The server is not contacted. | none |
| MISS and the server is down | `{"ok": false, "error": "Server unavailable: ..."}`. No hang, no crash, the connection stays open. | none |

Errors (`ok: false`) are **not cached**: an error may be temporary (e.g. `Internal error`),
so the next identical request goes to the server again.

The stored response keeps the server's `meta` (`from_cache`, `took_ms`). On a hit
these values describe the moment the response was **originally** computed;
`proxy_cache: "hit"` shows that the proxy answered this time.

### Eviction policy - LRU

* Implemented with an `OrderedDict` kept in usage order: the front is the
  least recently used key, the end is the most recently used.
* `get()` on a hit moves the key to the end. `put()` inserts at the end and, if
  the cache is over capacity (`--cache-size`), removes the entry at the front.
  Both are O(1).
* Why LRU: a request that was asked recently is likely to be asked again (all
  three scenarios repeat a request), and the policy is simple to explain.
* One cache is shared by all client threads, so every access is protected by a lock.
