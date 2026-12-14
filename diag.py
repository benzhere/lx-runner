
import json, os, subprocess, time

K = os.environ["LXKEY"]

def probe(q, page):
    u = "https://leakix.net/search?scope=leak&q=%s&page=%d" % (
        __import__("urllib.parse", fromlist=["quote"]).quote(q), page)
    cmd = ["curl", "-s", "-m", "25", "-w", "\n@@HTTP:%{http_code}@@SIZE:%{size_download}",
           "-H", "api-key: " + K, "-H", "Accept: application/json", u]
    r = subprocess.run(cmd, capture_output=True, timeout=32)
    out = r.stdout.decode("utf-8", "replace")
    parts = out.rsplit("\n@@", 1)
    body = parts[0] if len(parts) > 1 else out
    meta = ("@@" + parts[1]) if len(parts) > 1 else "@@?"
    n = 0
    try:
        d = json.loads(body)
        n = len(d) if isinstance(d, list) else -1
    except Exception:
        n = -2
    return meta, n, body[:200]

print("=== DIAGNOSTIC LEAKIX QUOTA ===")
for q, p in [("plugin:DotEnvConfigPlugin", 0),
             ("plugin:DotEnvConfigPlugin", 1),
             ("plugin:DotEnvConfigPlugin", 5),
             ("gemini", 0),
             ("AIza", 0),
             ("plugin:ConfigJsonHttp", 0)]:
    meta, n, sample = probe(q, p)
    print("  %-32s p%-2d %s events=%s | %s" % (q, p, meta, n, sample[:80]))
    time.sleep(1)

print()
print("=== HEADERS DE LIMITE ===")
u = "https://leakix.net/search?scope=leak&q=plugin%3ADotEnvConfigPlugin&page=0"
r = subprocess.run(["curl", "-s", "-D", "-", "-o", "/dev/null", "-m", "25",
                    "-H", "api-key: " + K, u], capture_output=True, timeout=32)
hdrs = r.stdout.decode("utf-8", "replace")
for line in hdrs.splitlines():
    if any(k in line.lower() for k in ("rate", "limit", "remaining", "retry", "quota", "x-")):
        print("  ", line[:120])
