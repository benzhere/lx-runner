
import json, os, urllib.request, urllib.error
K = os.environ.get("OA_KEY", "")
print("longueur cle:", len(K))
print("debut:", K[:12] if len(K) > 12 else "(vide)")
print("fin:", K[-8:] if len(K) > 8 else "(vide)")
print("contient espaces:", " " in K)
print("contient newline:", "\n" in K)
def req(u, hdr):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=30)
        return r.status, r.read().decode()[:800]
    except urllib.error.HTTPError as e:
        try: return e.code, e.read().decode()[:400]
        except Exception: return e.code, ""
    except Exception as e:
        return "ERR", type(e).__name__
st, body = req("https://api.openai.com/v1/models", {"Authorization": "Bearer " + K})
print("HTTP:", st)
print("corps:", body[:400])
