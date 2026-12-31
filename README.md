# Analisi Instagram - FdI

Raccolta automatica (ogni ora un blocco di account, GitHub Actions) di dati Instagram pubblici dei parlamentari di Fratelli d'Italia tramite la Business Discovery API di Meta, con dashboard in `docs/`.

- `scripts/roster.py` – elenco dei parlamentari FdI in carica (dati.camera.it, dati.senato.it) e associazione degli account Instagram
- `scripts/collect.py` – follower, post 2026 e metriche; scrive `docs/data/`
- `config/accounts_extra.csv` – correzioni manuali degli account (nome, camera, username)
- Segreto richiesto: `IG_TOKEN` (token dell'utente di sistema Meta)
- `config/collegi.csv` – collegio di elezione dei deputati, dalle schede di camera.it
- `docs/data/idx/` – indice di tutti i post, un file per mese
