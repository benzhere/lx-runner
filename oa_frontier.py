
import json, os, time, urllib.request, urllib.error

K = os.environ["OA_KEY"]
OUT = "results"
os.makedirs(OUT, exist_ok=True)

def req(u, hdr, data=None, t=45):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, data=data, headers=hdr), timeout=t)
        return r.status, r.read().decode()[:2000]
    except urllib.error.HTTPError as e:
        try: return e.code, e.read().decode()[:500]
        except Exception: return e.code, ""
    except Exception as e:
        return "ERR", type(e).__name__

print("="*70)
print("1. INVENTAIRE /v1/models")
print("="*70)
st, body = req("https://api.openai.com/v1/models", {"Authorization": "Bearer " + K})
print("http:", st)
models = []
if st == 200:
    try:
        d = json.loads(body if len(body) > 2100 else body)
    except Exception:
        d = None
if st == 200:
    r = urllib.request.urlopen(urllib.request.Request(
        "https://api.openai.com/v1/models", headers={"Authorization": "Bearer " + K}), timeout=45)
    d = json.loads(r.read().decode())
    models = sorted(m["id"] for m in d.get("data", []))
    print("total modeles:", len(models))
    for m in models: print("  ", m)
    json.dump(models, open(os.path.join(OUT, "oa_models.json"), "w"), indent=1)

print()
print("="*70)
print("2. TEST DE CHAQUE MODELE")
print("="*70)
works = []
todo = models if models else ["gpt-4o-mini"]
for m in todo:
    body = json.dumps({"model": m, "messages": [{"role":"user","content":"17*23?"}],
                       "max_tokens": 20}).encode()
    st, txt = req("https://api.openai.com/v1/chat/completions",
                  {"Authorization": "Bearer " + K, "Content-Type": "application/json"}, body)
    if st == 200:
        try:
            d = json.loads(txt if len(txt) < 2000 else txt)
        except Exception:
            d = None
        reply = ""
        if d: reply = d["choices"][0]["message"]["content"][:60]
        else:
            try:
                r = urllib.request.urlopen(urllib.request.Request(
                    "https://api.openai.com/v1/chat/completions", data=body,
                    headers={"Authorization": "Bearer " + K, "Content-Type": "application/json"}), timeout=45)
                d2 = json.loads(r.read().decode())
                reply = d2["choices"][0]["message"]["content"][:60]
            except Exception: pass
        print("  *** %-30s 200 -> '%s'" % (m, reply))
        works.append({"model": m, "reply": reply})
    else:
        print("  %-30s %s" % (m, st))
    time.sleep(0.25)

json.dump({"models": models, "works": works}, open(os.path.join(OUT, "oa_frontier.json"), "w"), indent=1)
print()
print("MODELES FONCTIONNELS:", len(works))
for w in works: print("  ***", w["model"], "->", w["reply"])
