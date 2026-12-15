// Generates three sequence diagrams (HTML+SVG) for Part A; render-diagrams.ps1
// turns them into images/diag_*.png with Edge headless.
// Usage (from docs/build):  node diagrams.js [out-dir]   (default: ./diagrams)
const fs = require("fs");
const path = require("path");
const OUT = process.argv[2] || path.join(__dirname, "diagrams");
fs.mkdirSync(OUT, { recursive: true });

const W = 900, X = { c: 130, p: 450, s: 770 };
const C = { blue: "#2E75B6", green: "#2E7D32", red: "#C62828", gray: "#9E9E9E", ink: "#1F3864" };

function esc(t) { return t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }

function diagram(title, steps, opts = {}) {
  let y = 110, body = "";
  const arrow = (a, b, label, color = C.blue, dashed = false) => {
    const x1 = X[a], x2 = X[b], dir = x2 > x1 ? 1 : -1;
    body += `<line x1="${x1}" y1="${y}" x2="${x2 - dir * 10}" y2="${y}" stroke="${color}" stroke-width="2.2" ${dashed ? 'stroke-dasharray="7 5"' : ""}/>`;
    body += `<polygon points="${x2},${y} ${x2 - dir * 12},${y - 6} ${x2 - dir * 12},${y + 6}" fill="${color}"/>`;
    body += `<text x="${(x1 + x2) / 2}" y="${y - 9}" text-anchor="middle" font-size="14" fill="${color}">${esc(label)}</text>`;
    y += 52;
  };
  const note = (at, label, color = C.ink, fill = "#FFF8E1") => {
    const w = Math.max(150, label.length * 7.6 + 24);
    body += `<rect x="${X[at] - w / 2}" y="${y - 22}" width="${w}" height="32" rx="6" fill="${fill}" stroke="${color}"/>`;
    body += `<text x="${X[at]}" y="${y - 1}" text-anchor="middle" font-size="13.5" fill="${color}" font-weight="600">${esc(label)}</text>`;
    y += 50;
  };
  for (const s of steps) s.n ? note(...s.n) : arrow(...s.a);
  const H = y + 20;
  const head = (k, name, sub) =>
    `<rect x="${X[k] - 95}" y="20" width="190" height="52" rx="8" fill="#DCE6F1" stroke="${C.blue}"/>` +
    `<text x="${X[k]}" y="43" text-anchor="middle" font-size="17" font-weight="700" fill="${C.ink}">${name}</text>` +
    `<text x="${X[k]}" y="62" text-anchor="middle" font-size="12.5" fill="${C.ink}">${sub}</text>` +
    `<line x1="${X[k]}" y1="72" x2="${X[k]}" y2="${H - 10}" stroke="${opts.serverDown && k === "s" ? C.red : C.gray}" stroke-width="1.5" stroke-dasharray="5 5"/>`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" font-family="Segoe UI, Arial">` +
    `<rect width="100%" height="100%" fill="white"/>` +
    head("c", "Client", "client.py") + head("p", "Proxy :5554", "LRU cache") +
    head("s", "Server :5555", opts.serverDown ? "DOWN (not listening)" : "calc / gpt") + body + `</svg>`;
  return { html: `<!DOCTYPE html><html><body style="margin:0">${svg}</body></html>`, H, title };
}

const req16 = 'request {"mode":"calc","data":{"expr":"sqrt(16)"}}';
const diagrams = {
  diag_miss: diagram("miss", [
    { a: ["c", "p", req16] },
    { n: ["p", "cache lookup: key not found -> MISS"] },
    { a: ["p", "s", "new TCP connection (SYN, SYN-ACK, ACK)", C.gray, true] },
    { a: ["p", "s", "same request (one JSON line)"] },
    { a: ["s", "p", '{"ok":true,"result":4.0,...}'] },
    { a: ["p", "s", "close connection (FIN)", C.gray, true] },
    { n: ["p", "ok=true -> store in cache (LRU)"] },
    { a: ["p", "c", 'response + meta.proxy_cache = "miss"', C.green] },
  ]),
  diag_hit: diagram("hit", [
    { a: ["c", "p", req16] },
    { n: ["p", "cache lookup: key found -> HIT"] },
    { n: ["s", "no packets to the server", C.gray, "#F5F5F5"] },
    { a: ["p", "c", 'cached response + meta.proxy_cache = "hit"', C.green] },
  ]),
  diag_down: diagram("down", [
    { a: ["c", "p", 'request {"mode":"calc","data":{"expr":"sqrt(25)"}}'] },
    { n: ["p", "cache lookup: key not found -> MISS"] },
    { a: ["p", "s", "SYN", C.red] },
    { a: ["s", "p", "RST, ACK (port closed)", C.red] },
    { n: ["p", "Windows retries 4 more times (~0.5 s apart, ~2 s total)", C.red, "#FFEBEE"] },
    { n: ["p", "ConnectionRefusedError -> nothing is cached"] },
    { a: ["p", "c", '{"ok":false,"error":"Server unavailable: ..."}', C.red] },
    { n: ["c", "connection to proxy stays open"] },
  ], { serverDown: true }),
};

for (const [name, d] of Object.entries(diagrams)) {
  fs.writeFileSync(path.join(OUT, name + ".html"), d.html);
  console.log(name, W, d.H);
}
