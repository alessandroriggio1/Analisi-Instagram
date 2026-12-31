"""Raccoglie dati Instagram pubblici (Business Discovery API di Meta) per gli account
in docs/data/roster.json e aggiorna i file letti dalla dashboard.

Variabili d'ambiente:
  IG_TOKEN    token dell'utente di sistema Meta (segreto GitHub)
  IG_USER_ID  ID dell'account Instagram che fa le richieste
"""
import csv, io, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "lavoro", "data")   # in chiaro solo durante il giro: vedi cifra.py
POSTS = os.path.join(DATA, "posts")
IDX = os.path.join(DATA, "idx")
THUMBS = os.path.join(ROOT, "lavoro", "thumbs")
API = "https://graph.facebook.com/v25.0"
TOKEN = os.environ.get("IG_TOKEN", "")
IG_USER_ID = os.environ.get("IG_USER_ID", "17841400183600400")
START = datetime(2025, 1, 1, tzinfo=timezone.utc)   # storico da raccogliere (dal 2025)
REFRESH_DAYS = 45                                    # post recenti di cui aggiornare le metriche
MAX_CALLS = int(os.environ.get("MAX_CALLS", "900"))  # tetto di chiamate per esecuzione
RATE_CODES = {4, 17, 32, 613, 80002}
MEDIA_FIELDS = "id,timestamp,media_type,media_product_type,like_count,comments_count,view_count,reposts_count,caption,permalink,media_url,thumbnail_url"
NOW = datetime.now(timezone.utc)
BACKFILL = 4     # aumentare per far rileggere tutto lo storico (3 = esteso al 2025, 4 = durata dei video)
ANNO = "2026"     # anno su cui si calcolano totali, medie e mediane della classifica
VID = {}         # video senza durata letti in questo giro: id -> (account, link al file)
MAX_USAGE = 92   # percentuale del limite orario Meta a cui fermarsi
calls = 0
usage = 0


class RateLimited(Exception):
    pass


def api_get(fields):
    global calls, usage
    if usage >= MAX_USAGE:
        raise RateLimited(f"uso del limite orario al {usage}%")
    if calls >= MAX_CALLS:
        raise RateLimited("tetto di chiamate per questa esecuzione")
    calls += 1
    r = requests.get(f"{API}/{IG_USER_ID}", params={"fields": fields, "access_token": TOKEN}, timeout=60)
    try:
        usage = max(json.loads(r.headers.get("x-app-usage") or "{}").values(), default=0)
    except (ValueError, TypeError):
        pass
    j = r.json()
    if "error" in j:
        code = j["error"].get("code")
        if code in RATE_CODES:
            raise RateLimited(j["error"].get("message", ""))
        raise RuntimeError(j["error"].get("message", str(j["error"])))
    return j


def ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def fmt(p):
    t = "Reel" if p.get("media_product_type") == "REELS" else {
        "CAROUSEL_ALBUM": "Carosello", "VIDEO": "Reel"}.get(p.get("media_type"), "Single post")
    return {
        "id": p["id"], "ts": p["timestamp"].replace("+0000", "+00:00"), "t": t,
        "l": p.get("like_count"), "c": p.get("comments_count"), "v": p.get("view_count"),
        "r": p.get("reposts_count"),
        "cap": (p.get("caption") or "")[:600], "url": p.get("permalink"),
        "img": p.get("thumbnail_url") or p.get("media_url"),
    }


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, obj, indent=None):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))
    os.replace(tmp, path)


def _pagina(u, media):
    global MEDIA_FIELDS
    try:
        return _leggi(u, media)
    except RuntimeError as e:
        if "reposts_count" not in str(e) or "reposts_count" not in MEDIA_FIELDS:
            raise
        print("Nota: Meta non fornisce i repost per questi account, proseguo senza")
        MEDIA_FIELDS = MEDIA_FIELDS.replace("reposts_count,", "")
        return _leggi(u, media.replace("reposts_count,", ""))


def _leggi(u, media):
    return api_get(f"business_discovery.username({u}){{username,name,biography,followers_count,follows_count,media_count,profile_picture_url,{media}}}")


def collect_account(u, store):
    backfill = store.get("bf") != BACKFILL
    cutoff = START if backfill else NOW - timedelta(days=REFRESH_DAYS)
    if store.get("resume_bf") != BACKFILL:
        store.pop("resume", None)   # segnalibro di una rilettura precedente: si riparte dall'inizio
    after, profile, n = (store.get("resume") if backfill else None), None, 0
    while True:
        media = f"media.limit(100){'.after(' + after + ')' if after else ''}{{{MEDIA_FIELDS}}}"
        try:
            j = _pagina(u, media)
        except RateLimited:
            if backfill and after:
                store["resume"] = after      # al prossimo giro riprende da qui
                store["resume_bf"] = BACKFILL
            raise
        except RuntimeError:
            if store.pop("resume", None) and profile is None:
                after = None                 # segnalibro scaduto: si riparte dall'inizio
                continue
            raise
        bd = j["business_discovery"]
        if profile is None:
            profile = {k: bd.get(k) for k in ("username", "name", "biography", "followers_count", "follows_count", "media_count", "profile_picture_url")}
        data = (bd.get("media") or {}).get("data", [])
        oldest = None
        for p in data:
            d = ts(p["timestamp"])
            oldest = d   # l'ultimo della pagina: un post vecchio fissato in alto non interrompe la lettura
            if d >= START:
                store["posts"][p["id"]] = {**store["posts"].get(p["id"], {}), **fmt(p), "upd": NOW.isoformat(timespec="seconds")}
                if store["posts"][p["id"]]["t"] in ("Reel", "Video") and p.get("media_url") and store["posts"][p["id"]].get("d") is None:
                    VID[p["id"]] = (u, p["media_url"])
                n += 1
        after = ((bd.get("media") or {}).get("paging") or {}).get("cursors", {}).get("after")
        if not data or not after or (oldest and oldest < cutoff):
            break
    if backfill:
        store["bf"] = BACKFILL
        store.pop("resume", None)
        store.pop("resume_bf", None)
        store.pop("backfilled", None)
    store["profile"] = profile
    store["u"] = u
    return profile, n


def mp4_duration(url):
    """Durata in secondi di un MP4 leggendo solo l'intestazione (richieste parziali, pochi KB)."""
    def leggi(a, n):
        r = requests.get(url, headers={"Range": f"bytes={a}-{a + n - 1}"}, timeout=20)
        r.raise_for_status()
        return r.content[:n]
    off = 0
    for _ in range(8):
        h = leggi(off, 16)
        if len(h) < 8:
            return None
        size, typ = int.from_bytes(h[:4], "big"), h[4:8]
        hl = 8
        if size == 1:
            size, hl = int.from_bytes(h[8:16], "big"), 16
        if typ == b"moov":
            b = leggi(off + hl, 4096)
            i = b.find(b"mvhd")
            if i < 4:
                return None
            m = b[i + 4:]
            if m[0] == 1:
                ts, du = int.from_bytes(m[20:24], "big"), int.from_bytes(m[24:32], "big")
            else:
                ts, du = int.from_bytes(m[12:16], "big"), int.from_bytes(m[16:20], "big")
            return round(du / ts, 1) if ts else None
        if size < hl:
            return None
        off += size
    return None


def fill_durations(limit=3000):
    """Aggiunge la durata (campo d, secondi) ai Reel e video letti in questo giro che non ce l'hanno."""
    from concurrent.futures import ThreadPoolExecutor
    todo = list(VID.items())[:limit]
    if not todo:
        return 0

    def una(item):
        pid, (u, url) = item
        try:
            return u, pid, mp4_duration(url)
        except Exception:  # noqa: BLE001
            return u, pid, None
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(una, todo))
    per_account = {}
    for u, pid, d in res:
        if d:
            per_account.setdefault(u, {})[pid] = d
    for u, ds in per_account.items():
        path = os.path.join(POSTS, f"{u}.json")
        store = load_json(path, {"posts": {}})
        for pid, d in ds.items():
            if pid in store.get("posts", {}):
                store["posts"][pid]["d"] = d
        save_json(path, store)
    print(f"Durate video: {sum(len(x) for x in per_account.values())} trovate su {len(todo)} provate")
    return sum(len(x) for x in per_account.values())


def first_sentence(cap):
    cap = re.sub(r"\s+", " ", cap or "").strip()
    cap = re.sub(r"(#\w+\s*)+$", "", cap).strip()
    m = re.match(r"(.{20,110}?[.!?…])(\s|$)", cap)
    s = m.group(1) if m else cap[:90]
    return (s[:97] + "…") if len(s) > 100 else s


def median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else round((xs[m - 1] + xs[m]) / 2)


def interazioni(p):
    """Somma delle interazioni pubbliche: mi piace + commenti + repost. None se i mi piace sono nascosti."""
    if p.get("l") is None:
        return None
    return p["l"] + (p.get("c") or 0) + (p.get("r") or 0)


def build_summary(roster, snaps):
    """Riepilogo per account e indice di tutti i post, un file per mese in data/idx/."""
    titles = load_json(os.path.join(DATA, "titles.json"), {})
    by_user = {}
    for row in snaps:
        by_user.setdefault(row["u"], []).append(row)
    accounts, allposts = [], []
    for r in roster:
        u = r.get("username")
        if not u:
            continue
        store = load_json(os.path.join(POSTS, f"{u}.json"), {})
        prof = store.get("profile") or {}
        s = sorted(by_user.get(u, []), key=lambda x: x["ts"])
        last = s[-1] if s else None

        def delta(days):
            if not last:
                return None
            t = (datetime.fromisoformat(last["ts"]) - timedelta(days=days)).isoformat()
            prev = [x for x in s if x["ts"] <= t]
            return int(last["f"]) - int(prev[-1]["f"]) if prev else None

        ps = list((store.get("posts") or {}).values())
        for p in ps:
            p["u"] = u
            allposts.append(p)
        py = [p for p in ps if p["ts"][:4] == ANNO]   # statistiche della classifica: solo l'anno scelto
        accounts.append({
            "u": u, "nome": r.get("cn") or r["nome"], "camera": r["camera"], "collegio": r.get("collegio", ""),
            "stato": r.get("stato", ""), "pic": prof.get("profile_picture_url"),
            "f": int(last["f"]) if last else prof.get("followers_count"),
            "d0": int(last["f"]) - int(s[0]["f"]) if len(s) > 1 else None, "d7": delta(7), "d30": delta(30),
            "n": len(py), "reel": sum(1 for p in py if p["t"] in ("Reel", "Video")),
            "medI": median([interazioni(p) for p in py]),
            "avgI": (lambda xs: round(sum(xs) / len(xs)) if xs else None)([x for x in (interazioni(p) for p in py) if x is not None]),
            "medV": median([p.get("v") for p in py if p["t"] in ("Reel", "Video")]),
            "lastPost": max((p["ts"] for p in ps), default=None),
        })

    mesi = {}
    for p in allposts:
        mesi.setdefault(p["ts"][:7], []).append(p)
    os.makedirs(IDX, exist_ok=True)
    for m, ps in mesi.items():
        ps.sort(key=lambda p: (p["ts"], p["id"]))
        us = sorted({p["u"] for p in ps})
        pos = {u: i for i, u in enumerate(us)}
        save_json(os.path.join(IDX, f"{m}.json"), {"u": us, "p": [[
            p["id"], pos[p["u"]], p["ts"][:16], p["t"], p.get("l"), p.get("c"), p.get("r"), p.get("v"),
            (p.get("url") or "").replace("https://www.instagram.com/", ""),
            titles.get(p["id"]) or first_sentence(p.get("cap")),
            1 if os.path.exists(os.path.join(THUMBS, f"{p['id']}.jpg")) else 0, p.get("d")] for p in ps]})

    # post di cui salvare l'anteprima, in ordine di priorita': i migliori in assoluto, per mese, per account
    chiavi = [lambda p: p.get("v"), interazioni, lambda p: p.get("l"), lambda p: p.get("c")]

    def top(lst, key, n):
        return [p["id"] for p in sorted((p for p in lst if key(p) is not None), key=key, reverse=True)[:n]]
    ids = []
    for k in chiavi:
        ids += top(allposts, k, 300)
    for ps in mesi.values():
        for k in chiavi[:3]:
            ids += top(ps, k, 60)
    per_u = {}
    for p in allposts:
        per_u.setdefault(p["u"], []).append(p)
    for ps in per_u.values():
        for k in chiavi[:2]:
            ids += top(ps, k, 12)
        ids += top(ps, lambda p: p["ts"], 6)
    return {"generated": NOW.isoformat(timespec="seconds"), "months": sorted(mesi), "accounts": accounts}, list(dict.fromkeys(ids)), allposts


def fetch_thumbs(ids, allposts, limit=1200):
    try:
        from PIL import Image
    except ImportError:
        return 0
    src = {p["id"]: p.get("img") for p in allposts}

    def uno(pid):
        try:
            r = requests.get(src[pid], timeout=20)
            r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)).convert("RGB")
            im.thumbnail((360, 360))
            im.save(os.path.join(THUMBS, f"{pid}.jpg"), "JPEG", quality=74, optimize=True)
            return 1
        except Exception:  # noqa: BLE001  (link scaduto o immagine non disponibile)
            return 0
    todo = [i for i in ids if src.get(i) and not os.path.exists(os.path.join(THUMBS, f"{i}.jpg"))][:limit]
    with ThreadPoolExecutor(8) as ex:
        return sum(ex.map(uno, todo))


def main():
    if not TOKEN:
        sys.exit("IG_TOKEN mancante")
    os.makedirs(POSTS, exist_ok=True)
    os.makedirs(THUMBS, exist_ok=True)
    roster = load_json(os.path.join(DATA, "roster.json"), [])
    meta = load_json(os.path.join(DATA, "meta.json"), {"last": {}})
    last_done = meta.get("last", {})
    todo = sorted([r for r in roster if r.get("username")], key=lambda r: (last_done.get(r["username"], ""), r["camera"] not in ("Partito", "Gruppo")))
    snaps_path = os.path.join(DATA, "snapshots.csv")
    new_rows, errors, stopped = [], [], None
    for r in todo:
        u = r["username"]
        store = load_json(os.path.join(POSTS, f"{u}.json"), {"posts": {}})
        store.setdefault("posts", {})
        try:
            prof, n = collect_account(u, store)
            save_json(os.path.join(POSTS, f"{u}.json"), store)
            new_rows.append({"ts": NOW.isoformat(timespec="seconds"), "u": u, "f": prof["followers_count"],
                             "fl": prof.get("follows_count") or "", "m": prof.get("media_count") or ""})
            r["stato"] = "ok"
            last_done[u] = NOW.isoformat(timespec="seconds")
            print(f"ok  {u}: {prof['followers_count']} follower, {n} post letti")
        except RateLimited as e:
            stopped = str(e)
            save_json(os.path.join(POSTS, f"{u}.json"), store)
            print(f"STOP limite Meta raggiunto su {u}: {e}")
            break
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            r["stato"] = "non trovato" if "Invalid user id" in msg or "cannot be found" in msg or "does not exist" in msg else "errore"
            errors.append({"u": u, "err": msg[:200]})
            last_done[u] = NOW.isoformat(timespec="seconds")
            print(f"ERR {u}: {msg[:200]}")
        time.sleep(0.3)

    exists = os.path.exists(snaps_path)
    with open(snaps_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["ts", "u", "f", "fl", "m"])
        if not exists:
            w.writeheader()
        w.writerows(new_rows)
    with open(snaps_path, encoding="utf-8") as f:
        snaps = list(csv.DictReader(f))

    durate = fill_durations()
    save_json(os.path.join(DATA, "roster.json"), roster, indent=1)
    summary, ids, allposts = build_summary(roster, snaps)
    got = fetch_thumbs(ids, allposts)
    if got:
        summary, _, _ = build_summary(roster, snaps)
    save_json(os.path.join(DATA, "summary.json"), summary)
    meta.update({"lastRun": NOW.isoformat(timespec="seconds"), "calls": calls, "updated": len(new_rows),
                 "errors": errors, "stopped": stopped, "last": last_done})
    save_json(os.path.join(DATA, "meta.json"), meta, indent=1)
    print(f"Fine: {len(new_rows)} account aggiornati, {len(errors)} errori, {calls} chiamate (limite orario al {usage}%), {got} anteprime nuove, {durate} durate video")


if __name__ == "__main__":
    main()
