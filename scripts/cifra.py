"""Cifratura dei dati pubblicati.

I dati in chiaro esistono solo durante il giro, nella cartella lavoro/ (mai salvata nel repository).
Nel repository e sul sito finiscono solo file cifrati in docs/e/, illeggibili senza la password
(segreto DASH_PASSWORD su GitHub). La dashboard li decifra nel browser dopo la password.

  python scripts/cifra.py apri      # docs/e/ -> lavoro/ (la prima volta sposta i vecchi dati in chiaro)
  python scripts/cifra.py sigilla   # lavoro/ -> docs/e/ (cifra solo cio' che e' cambiato)

Formato: chiave = PBKDF2-SHA256(password, salt, ITER) da 64 byte; i primi 32 per AES-GCM,
gli altri 32 per HMAC. Nome di ogni file = HMAC(percorso); contenuto = nonce(12) + AES-GCM.
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENC = os.path.join(ROOT, "docs", "e")
WORK = os.path.join(ROOT, "lavoro")
KEYFILE = os.path.join(ENC, "chiave.json")
ITER = 310000


def chiavi(password, salt, it):
    k = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, it, dklen=64)
    return AESGCM(k[:32]), k[32:]


def nome(kmac, path):
    return hmac.new(kmac, ("f:" + path).encode("utf-8"), hashlib.sha256).hexdigest()[:32] + ".bin"


def cifra(aes, data):
    n = os.urandom(12)
    return n + aes.encrypt(n, data, None)


def decifra(aes, blob):
    return aes.decrypt(blob[:12], blob[12:], None)


def impronta(kmac, data):
    return hmac.new(kmac, b"c:" + data, hashlib.sha256).hexdigest()[:32]


def prepara():
    pw = os.environ.get("DASH_PASSWORD", "")
    if not pw:
        sys.exit("Manca il segreto DASH_PASSWORD su GitHub")
    os.makedirs(ENC, exist_ok=True)
    if os.path.exists(KEYFILE):
        k = json.load(open(KEYFILE))
        salt, it = base64.b64decode(k["salt"]), k["iter"]
        aes, kmac = chiavi(pw, salt, it)
        try:
            ok = decifra(aes, base64.b64decode(k["check"])) == b"ok"
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            sys.exit("La password in DASH_PASSWORD non corrisponde a quella con cui sono cifrati i dati")
        return aes, kmac, False
    salt = os.urandom(16)
    aes, kmac = chiavi(pw, salt, ITER)
    json.dump({"salt": base64.b64encode(salt).decode(), "iter": ITER,
               "check": base64.b64encode(cifra(aes, b"ok")).decode()}, open(KEYFILE, "w"))
    return aes, kmac, True


def leggi_indice(aes, kmac):
    p = os.path.join(ENC, nome(kmac, "__indice__"))
    return json.loads(decifra(aes, open(p, "rb").read())) if os.path.exists(p) else {}


def apri():
    aes, kmac, nuovo = prepara()
    os.makedirs(WORK, exist_ok=True)
    if nuovo:
        # primo avvio: i vecchi dati in chiaro passano in lavoro/ e verranno cifrati da "sigilla"
        for sub in ("data", "thumbs"):
            src = os.path.join(ROOT, "docs", sub)
            if os.path.isdir(src):
                shutil.rmtree(os.path.join(WORK, sub), ignore_errors=True)
                shutil.move(src, os.path.join(WORK, sub))
        print("Primo avvio: dati in chiaro spostati in lavoro/")
        return
    ind = leggi_indice(aes, kmac)
    n = 0
    for path in ind:
        dst = os.path.join(WORK, path)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if path.startswith("thumbs/"):
            open(dst, "wb").close()  # basta sapere che esiste; le immagini non servono alla raccolta
            continue
        open(dst, "wb").write(decifra(aes, open(os.path.join(ENC, nome(kmac, path)), "rb").read()))
        n += 1
    print(f"Decifrati {n} file di dati ({len(ind) - n} anteprime gia' presenti)")


def sigilla():
    aes, kmac, _ = prepara()
    ind = leggi_indice(aes, kmac)
    visti, scritti = set(), 0
    for base, _, files in os.walk(WORK):
        for f in files:
            full = os.path.join(base, f)
            path = os.path.relpath(full, WORK).replace(os.sep, "/")
            visti.add(path)
            if path.startswith("thumbs/") and path in ind:
                continue  # le anteprime non cambiano mai
            data = open(full, "rb").read()
            if path.startswith("thumbs/") and not data:
                continue
            imp = impronta(kmac, data)
            if ind.get(path) == imp:
                continue
            open(os.path.join(ENC, nome(kmac, path)), "wb").write(cifra(aes, data))
            ind[path] = imp
            scritti += 1
    tolti = [p for p in ind if p not in visti]
    for p in tolti:
        try:
            os.remove(os.path.join(ENC, nome(kmac, p)))
        except FileNotFoundError:
            pass
        del ind[p]
    open(os.path.join(ENC, nome(kmac, "__indice__")), "wb").write(cifra(aes, json.dumps(ind).encode()))
    print(f"Cifrati {scritti} file nuovi o cambiati, {len(tolti)} rimossi, {len(ind)} in totale")


if __name__ == "__main__":
    {"apri": apri, "sigilla": sigilla}[sys.argv[1]]()
