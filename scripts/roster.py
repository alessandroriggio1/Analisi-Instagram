"""Costruisce l'elenco dei parlamentari Fratelli d'Italia in carica (Camera + Senato)
e associa a ciascuno l'account Instagram.

Fonti:
- dati.camera.it (SPARQL) per i deputati in carica e il loro gruppo attuale
- dati.senato.it (SPARQL) per i senatori in carica e il loro gruppo attuale
- config/handles_2022.csv: account social dei parlamentari eletti nel 2022
  (dataset ITA-ELECTION-2022, github.com/frapierri/ita-election-2022)
- config/accounts_extra.csv: correzioni manuali (hanno sempre la precedenza)

Scrive docs/data/roster.json.
"""
import csv, html, json, os, re, sys, time, unicodedata
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "lavoro", "data", "roster.json")   # in chiaro solo durante il giro: vedi cifra.py
UA = {"User-Agent": "monitor-instagram (ricerca comunicazione politica)", "Accept": "application/sparql-results+json"}

CAMERA_JSON = "https://www.camera.it/deputati/ws/elenco_deputati?_format=json&leg=19"
SENATO_SPARQL = "https://dati.senato.it/sparql"
FDI_SENATO = "http://dati.senato.it/gruppo/85"
SENATO_Q = """
PREFIX osr: <http://dati.senato.it/osr/>
PREFIX ocd: <http://dati.camera.it/ocd/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
SELECT DISTINCT ?s ?label ?nome ?cognome ?collegio ?regione WHERE {
  ?s a osr:Senatore ; ocd:aderisce ?ad ; rdfs:label ?label .
  OPTIONAL { ?s foaf:firstName ?nome } OPTIONAL { ?s foaf:lastName ?cognome }
  ?ad osr:gruppo <%s> ; osr:legislatura 19 .
  FILTER NOT EXISTS { ?ad osr:fine ?fine }
  OPTIONAL { ?s osr:mandato ?m . ?m osr:legislatura 19 .
    OPTIONAL { ?m osr:collegioElezione ?collegio } OPTIONAL { ?m osr:regioneElezione ?regione } }
}""" % FDI_SENATO
SENATO_SOCIAL_Q = """
PREFIX osr: <http://dati.senato.it/osr/>
PREFIX ocd: <http://dati.camera.it/ocd/>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
SELECT DISTINCT ?s ?o WHERE {
  ?s ocd:aderisce ?ad . ?ad osr:gruppo <%s> ; osr:legislatura 19 .
  FILTER NOT EXISTS { ?ad osr:fine ?fine }
  ?s ?p ?acc . ?acc a foaf:OnlineAccount ; ?q ?o .
  FILTER(CONTAINS(LCASE(STR(?o)), "instagram"))
}""" % FDI_SENATO


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", s.lower().replace("'", " ")).split()


def key(cognome, nome):
    return " ".join(norm(cognome) + norm(nome)[:1])


COLLEGI = os.path.join(ROOT, "config", "collegi.csv")
WEB = {"User-Agent": "Mozilla/5.0 (monitor-instagram)"}
MINUSCOLE = {"di", "del", "della", "dei", "e", "da"}


def bello(s):
    """MAIUSCOLO -> Iniziali Maiuscole; URZI' -> Urzì."""
    s = " ".join((s or "").replace("’", "'").split()).title()
    acc = {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù"}
    s = s.replace("Schiano Di ", "Schiano di ").replace("Terzi Di ", "Terzi di ")
    return re.sub(r"([aeiou])'(?=\s|$)", lambda m: acc[m.group(1)], s)


def bel_collegio(s):
    """PIEMONTE - U02 (MONCALIERI) -> Piemonte - U02 (Moncalieri)."""
    s = re.sub(r"(?i)^collegio (plurinominale|uninominale)\s*", "", " ".join((s or "").split())).strip()
    if s.isupper():
        s = re.sub(r"\b(Di|Del|Della|Dei|E|Da)\b", lambda m: m.group(1).lower(), s.title())
        s = re.sub(r"\b([Xvi]+)\b", lambda m: m.group(1).upper(), s) if "Municipio" in s else s
        s = re.sub(r"Municipio ([A-Za-z]+)", lambda m: "Municipio " + m.group(1).upper(), s)
    return s


def collegi_camera(mancanti):
    """Collegio di elezione dalle schede ufficiali su camera.it. mancanti: {(COGNOME, NOME)}"""
    out = {}
    for lettera in sorted({c[0] for c, _ in mancanti}):
        try:
            t = requests.get(f"https://www.camera.it/deputati/elenco?leg=19&lettera={lettera}", headers=WEB, timeout=60).text
        except Exception as e:  # noqa: BLE001
            print(f"ATTENZIONE: elenco Camera {lettera} non letto ({e})")
            continue
        ids = {html.unescape(n).strip().upper(): i for i, n in
               re.findall(r'/deputati/elenco/19-(\d+)"\s+title="Vai alla scheda di ([^"]+)"', t)}
        for c, n in mancanti:
            i = ids.get(f"{c} {n}".upper()) if c[0] == lettera else None
            if not i:
                continue
            try:
                x = requests.get(f"https://www.camera.it/deputati/elenco/19-{i}", headers=WEB, timeout=60).text
                x = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x)))
                m = re.search(r"COLLEGIO DI ELEZIONE (.+?) (?:COALIZIONE DI ELEZIONE|LISTA DI ELEZIONE|PROCLAMAZIONE|ELEZIONE CONVALIDATA|SUBENTRA)", x)
                m = m or re.search(r"CIRCOSCRIZIONE DI ELEZIONE (.+?) (?:COALIZIONE DI ELEZIONE|LISTA DI ELEZIONE|PROCLAMAZIONE)", x)
                if m:
                    out[(c, n)] = bel_collegio(m.group(1))
                else:
                    print(f"ATTENZIONE: collegio non trovato per {c} {n}")
            except Exception as e:  # noqa: BLE001
                print(f"ATTENZIONE: scheda {c} {n} non letta ({e})")
            time.sleep(0.2)
    return out


def plurinominali_senato():
    """I dati aperti del Senato danno solo la regione agli eletti nel proporzionale:
    il numero del collegio plurinominale viene dall'elenco di Wikipedia. {(chiave, regione): 'Veneto - P01'}"""
    r = requests.get("https://it.wikipedia.org/w/api.php", headers=WEB, timeout=60, params={
        "action": "parse", "page": "Senatori della XIX legislatura della Repubblica Italiana",
        "prop": "wikitext", "format": "json", "redirects": 1}).json()
    out = {}
    for riga in r["parse"]["wikitext"]["*"].split("|-"):
        n = re.search(r"\{\{sortname\|([^|}]+)\|([^|}]+)", riga)
        c = re.search(r"\[\[Collegio plurinominale [^|\]]+\|([^\]]+?) - (\d+)\]\]", riga)
        if n and c:
            out[(" ".join(sorted(norm(n.group(1) + " " + n.group(2)))), c.group(1).strip())] = f"{c.group(1).strip()} - P{c.group(2)}"
    return out


def sparql(url, q):
    r = requests.get(url, params={"query": q, "format": "json"}, headers=UA, timeout=90)
    r.raise_for_status()
    return [{k: v["value"] for k, v in b.items()} for b in r.json()["results"]["bindings"]]


def is_fdi(gruppo):
    g = (gruppo or "").lower().replace("’", "'")
    return "fratelli d'italia" in g


def handle_from_url(u):
    m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", u or "")
    return m.group(1).lower() if m else ""


def main():
    people, social = [], {}
    try:
        rows = requests.get(CAMERA_JSON, headers={"User-Agent": UA["User-Agent"]}, timeout=90).json()
        fdi = [r for r in rows if is_fdi(r.get("gruppo")) and not (r.get("data_cessazione") or "").strip()]
        print(f"Camera: {len(rows)} deputati, {len(fdi)} FdI in carica")
        for r in fdi:
            people.append({"nome": bello(f"{r['nome']} {r['cognome']}"), "cn": bello(f"{r['cognome']} {r['nome']}"), "camera": "Camera",
                           "raw": (r["cognome"].strip(), r["nome"].strip()),
                           "keys": {key(r["cognome"], r["nome"])}})
    except Exception as e:  # noqa: BLE001
        print(f"ATTENZIONE: Camera non letta ({e})", file=sys.stderr)
    try:
        rows = sparql(SENATO_SPARQL, SENATO_Q)
        print(f"Senato: {len(rows)} senatori FdI in carica")
        try:
            for r in sparql(SENATO_SPARQL, SENATO_SOCIAL_Q):
                h = handle_from_url(r["o"]) or (r["o"].strip().lstrip("@").lower() if re.fullmatch(r"@?[A-Za-z0-9._]{2,30}", r["o"].strip()) else "")
                if h and h not in ("instagram", "p", "accounts"):
                    social[r["s"]] = h
            print(f"Senato: {len(social)} account Instagram dai dati ufficiali")
        except Exception as e:  # noqa: BLE001
            print(f"ATTENZIONE: account social Senato non letti ({e})", file=sys.stderr)
        plur = {}
        try:
            plur = plurinominali_senato()
        except Exception as e:  # noqa: BLE001
            print(f"ATTENZIONE: collegi plurinominali Senato non letti ({e})")
        cognomi = {}
        with open(os.path.join(ROOT, "config", "handles_2022.csv"), encoding="utf-8") as f:
            for x in csv.DictReader(f):
                cognomi[" ".join(sorted(norm(x["Cognome e nome"])))] = x["Cognome e nome"]
        visti = set()
        for r in rows:
            if r["s"] in visti:
                continue
            visti.add(r["s"])
            parts = r["label"].split()
            keys = {key(" ".join(parts[i:]), " ".join(parts[:i])) for i in range(1, len(parts))}
            if r.get("cognome") and r.get("nome"):
                keys.add(key(r["cognome"], r["nome"]))
            k = " ".join(sorted(norm(r["label"])))
            if r.get("cognome") and r.get("nome"):
                cn = f"{r['cognome']} {r['nome']}"
            elif k in cognomi:
                cn = cognomi[k]
            else:   # il cognome comincia dalla prima particella, altrimenti e' l'ultima parola
                j = next((i for i, w in enumerate(parts) if i and w.lower() in ("de", "di", "della", "la", "lo", "terzi", "garnero")), len(parts) - 1)
                cn = " ".join(parts[j:] + parts[:j])
                print(f"Cognome dedotto: {cn}")
            coll = bel_collegio(r.get("collegio")) or plur.get((k, r.get("regione", ""))) or r.get("regione", "")
            people.append({"nome": bello(r["label"]), "cn": bello(cn), "camera": "Senato", "collegio": coll,
                           "keys": keys, "ig": social.get(r["s"], "")})
    except Exception as e:  # noqa: BLE001
        print(f"ATTENZIONE: Senato non letto ({e})", file=sys.stderr)

    # collegi dei deputati: letti una volta dalle schede ufficiali e conservati in config/collegi.csv
    noti = {}
    if os.path.exists(COLLEGI):
        with open(COLLEGI, encoding="utf-8") as f:
            noti = {x["deputato"]: x["collegio"] for x in csv.DictReader(f)}
    dep = [x for x in people if x["camera"] == "Camera"]
    nuovi = collegi_camera({x["raw"] for x in dep if x["cn"] not in noti})
    for x in dep:
        if x["raw"] in nuovi:
            noti[x["cn"]] = nuovi[x["raw"]]
        x["collegio"] = noti.get(x["cn"], "")
    with open(COLLEGI, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["deputato", "collegio"])
        w.writerows(sorted(noti.items()))
    print(f"Collegi: {sum(1 for x in people if x.get('collegio'))} su {len(people)}")

    # account 2022
    handles = {}
    with open(os.path.join(ROOT, "config", "handles_2022.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            parts = r["Cognome e nome"].split()
            # il cognome può essere composto: proviamo tutte le divisioni
            for i in range(1, len(parts)):
                handles[key(" ".join(parts[:i]), " ".join(parts[i:]))] = handle_from_url(r["INSTAGRAM"])

    # correzioni manuali
    extra = {}
    p = os.path.join(ROOT, "config", "accounts_extra.csv")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("nome"):
                    extra[" ".join(norm(r["nome"]))] = r

    prev = {}
    if os.path.exists(OUT):
        prev = {x["nome"]: x for x in json.load(open(OUT, encoding="utf-8"))}

    out = []
    for p_ in people:
        h = next((handles[k] for k in p_["keys"] if handles.get(k)), "")
        src = "dataset 2022" if h else ""
        if p_.get("ig"):
            h, src = p_["ig"], "Senato"
        e = None
        for ek, ev in extra.items():
            if set(ek.split()) == set(norm(p_["nome"])):
                e = ev
        if e is not None:
            h = (e.get("username") or "").strip().lstrip("@").lower()
            src = "manuale"
        old = prev.get(p_["nome"], {})
        out.append({"nome": p_["nome"], "cn": p_["cn"], "camera": p_["camera"], "collegio": p_.get("collegio", ""), "username": h, "fonte": src,
                    "stato": old.get("stato", "") if old.get("username") == h else ""})

    # account manuali di persone non trovate nei dati ufficiali (es. altri profili da seguire)
    names = {" ".join(sorted(norm(x["nome"]))) for x in out}
    for ek, ev in extra.items():
        if " ".join(sorted(ek.split())) not in names and ev.get("username"):
            out.append({"nome": ev["nome"], "cn": ev["nome"], "collegio": "", "camera": ev.get("camera", "Altro"),
                        "username": ev["username"].strip().lstrip("@").lower(), "fonte": "manuale", "stato": ""})

    if not out and prev:
        print("Nessun dato ufficiale: mantengo l'elenco precedente")
        return
    for ramo in ("Camera", "Senato"):   # se una fonte non risponde, tiene l'elenco precedente di quel ramo
        if not any(p_["camera"] == ramo for p_ in people):
            out = [x for x in out if x["camera"] != ramo] + [x for x in prev.values() if x["camera"] == ramo]
    out.sort(key=lambda x: (x["camera"], norm(x["cn"])))
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Elenco: {len(out)} persone, {sum(1 for x in out if x['username'])} con account")


if __name__ == "__main__":
    main()
