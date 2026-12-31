"""Diagnostica: scheda deputato."""
import re, html, requests
UA = {"User-Agent": "Mozilla/5.0 (monitor-instagram)"}
t = requests.get("https://www.camera.it/deputati/elenco?leg=19&lettera=M", headers=UA, timeout=60).text
i = t.upper().find("MALAGOLA"); print("LISTA", re.sub(r"\s+", " ", t[i-900:i+900]))
print("PAGINE", re.findall(r'href="([^"]*page=[^"]*)"', t)[:10], len(set(re.findall(r"/deputati/elenco/19-\d+", t))))
ids = [m for m in re.findall(r"/deputati/elenco/19-\d+", t[max(0,i-900):i+900])]
for u in dict.fromkeys(ids):
    s = requests.get("https://www.camera.it" + u, headers=UA, timeout=60).text
    x = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", "", s))))
    print("SCHEDA", u, len(x))
    for m in list(re.finditer(r"(?i)colleg|elett[oa] |circoscriz|instagram", x))[:8]: print("   ...", x[max(0, m.start()-100):m.end()+200])
    print("   SOCIAL", re.findall(r'https?://[^"]*instagram[^"]*', s))
