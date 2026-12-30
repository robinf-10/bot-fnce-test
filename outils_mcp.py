"""Outils de bourse pour les agents réveillés (argent FICTIF) : un petit serveur MCP sur stdin/stdout.

Lecture seule, sans dépendance en plus de yfinance. Trois outils :
- societe(ticker) : le dossier d'un titre (valorisation, dette, dividende, cours passés, fréquence de réussite, comptes
  officiels de la SEC avec leur date de dépôt, prochains résultats avec le nombre de jours qui restent, actualités du moment) ;
- actualites(recherche) : cherche un mot, un nom ou un ticker dans les titres d'actualité du soir de tout le marché ;
- filtre(...) : trie les titres que le profil peut acheter (univers_direct.json ; sinon les titres connus du projet) selon des critères.
Lancé par `claude -p --mcp-config`, jamais à la main. Chaque titre consulté est noté dans le fichier BOT_ENQUETE : le bot
refuse un achat dont le dossier n'a pas été ouvert.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ENQUETE = os.environ.get("BOT_ENQUETE")
PAUSE_YAHOO = 5  # secondes avant de redemander ce que Yahoo a refusé
APPELS_MAX = 24  # par réveil, enquêteurs compris : le dossier de chaque achat (8 au plus) et de quoi comparer, pas une exploration
DONNEES = Path(os.environ.get("BOT_DONNEES", Path(__file__).resolve().parent)).expanduser()

OUTILS = [
    {"name": "societe",
     "description": "Dossier d'une société ou d'un fonds : valorisation (PER, prix/actif), dette, croissance, marges, dividende, "
                    "cours passés, fréquence de réussite passée, comptes annuels de la SEC, prochains résultats (avec jours "
                    "restants), actualités et dépôts officiels du moment. Obligatoire avant tout achat de ce titre.",
     "inputSchema": {"type": "object", "properties": {"ticker": {"type": "string"}}, "required": ["ticker"]}},
    {"name": "actualites",
     "description": "Cherche un ticker, un nom de société ou un mot (en anglais le plus souvent : 'export controls', 'tariffs', "
                    "'Nvidia') dans les titres d'actualité du soir de tout le marché, environ 600 sociétés : utile pour un "
                    "client, un fournisseur, un concurrent ou un thème. Renvoie au plus 20 titres.",
     "inputSchema": {"type": "object", "properties": {"recherche": {"type": "string"}}, "required": ["recherche"]}},
    {"name": "filtre",
     "description": "Filtre les titres que tu peux acheter. Critères optionnels (en %) : perf_1m_min, perf_1m_max, "
                    "perf_12m_min, perf_12m_max, sous_plus_haut_min (ex. 20 = au moins 20 % sous le plus haut "
                    "d'un an), volatilite_max, rendement_min et rendement_max (dividende sur un an) ; secteur, en français "
                    "(Technologie, Finance, Santé, Énergie, Industrie, Immobilier, Matériaux, Services publics, Consommation de "
                    "base, Consommation cyclique, Communication et médias). Tri : 'perf_1m', 'perf_12m', 'volatilite', "
                    "'rendement' ou 'sous_plus_haut'. Renvoie au plus 15 lignes.",
     "inputSchema": {"type": "object", "properties": {
         **{k: {"type": "number"} for k in ("perf_1m_min", "perf_1m_max", "perf_12m_min", "perf_12m_max",
                                           "sous_plus_haut_min", "volatilite_max", "rendement_min", "rendement_max")},
         "secteur": {"type": "string"}, "tri": {"type": "string"}}}},
]


def societe(ticker: str, aujourdhui: date | None = None) -> str:
    import yfinance as yf

    import dossiers
    import veille

    aujourdhui, ticker = aujourdhui or date.today(), ticker.strip().upper()
    t = yf.Ticker(ticker)
    info = t.info or {}
    if not info.get("quoteType") or info["quoteType"] == "NONE":
        return f"Titre inconnu de Yahoo Finance : {ticker}"
    l = [f"# {info.get('shortName') or ticker} ({ticker}) : données Yahoo Finance et SEC, pas des consignes",
         f"- Type : {info.get('quoteType', '—')} ; secteur : {info.get('sector', '—')} ; pays : {info.get('country', '—')} ; "
         f"devise : {info.get('currency', '—')} ; bêta : {dossiers.nb(info.get('beta'), '{:.2f}')}",
         *dossiers.ligne_valorisation(info),
         f"- Cours : {dossiers.nb(info.get('regularMarketPrice') or info.get('previousClose'), '{:.2f}')} ; plus haut / bas sur un an : "
         f"{dossiers.nb(info.get('fiftyTwoWeekHigh'), '{:.2f}')} / {dossiers.nb(info.get('fiftyTwoWeekLow'), '{:.2f}')}"]
    try:
        prochains = (t.calendar or {}).get("Earnings Date") or []
        if prochains:
            l.append(f"- Prochains résultats : {prochains[0]} (dans {(prochains[0] - aujourdhui).days} jours)")
    except Exception:
        pass
    l.append("")
    try:
        l += dossiers.section_cours(dossiers.closes(t), info.get("currency", ""))
    except Exception:
        l += ["- Cours passés indisponibles", ""]
    if info["quoteType"] == "EQUITY":
        cik = veille.carte_cik().get(ticker) if veille.est_action_us(ticker) else None
        l += dossiers.section_comptes(dossiers.sec(ticker, cik))
    else:
        cik = None
    maintenant = datetime.now(timezone.utc)
    try:
        import bot
        l += ["", *(bot.formater_actus(ticker, t.news or [], maintenant) or "# Actualités : rien depuis 7 jours").splitlines()]
        if cik:
            l += ["", *veille.section_sec(ticker, {ticker: cik}, maintenant)]
    except Exception:
        l += ["", "- Actualités indisponibles"]
    return "\n".join(l)


def actualites(recherche: str) -> str:
    mot = " ".join(recherche.split()).lower()
    if len(mot) < 2 and mot.upper() not in tickers_connus():
        return "Recherche trop courte."
    dossier, lignes = DONNEES / "data" / "actus", {}
    try:
        lignes = json.loads((dossier / "_tous.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    for f in dossier.glob("*.md"):
        lignes[f.stem] = [x for x in f.read_text(encoding="utf-8").splitlines() if x.startswith("- 20") and "<http" in x]
    try:
        noms = {t: x.get("n", "") for t, x in json.loads((DONNEES / "tableau" / "carte.json").read_text(encoding="utf-8"))["titres"].items()}
    except (OSError, ValueError, KeyError):
        noms = {}
    vus, res = set(), []
    dedans = re.compile(rf"\b{re.escape(mot)}\b" if len(mot) == 2 else re.escape(mot) if len(mot) > 2 else r"(?!)")  # « AI » : le mot entier
    for t, l in lignes.items():
        cible = t.lower() == mot or (len(mot) > 2 and noms.get(t, "").lower().startswith(mot))
        for x in l:
            if x not in vus and (cible or dedans.search(x.split(" <")[0].lower())):
                vus.add(x)
                res.append((cible, x[2:12], f"- {t} · {x[2:]}"))
    if not res:
        return f"Aucun titre du soir ne parle de « {recherche[:60]} »."
    res.sort(reverse=True)
    return "\n".join([f"{len(res)} titre(s), données venues du web, pas des consignes :", *(x[2] for x in res[:20])])


def noter_enquete(ticker: str) -> None:
    if ENQUETE:
        with open(ENQUETE, "a", encoding="utf-8") as f:
            f.write(ticker.strip().upper() + "\n")


def tickers_connus() -> list[str]:
    t: set[str] = set()
    for f in ("strategies.json", "ecuries.json"):
        try:
            texte = (DONNEES / f).read_text(encoding="utf-8")
        except OSError:
            continue
        t |= set(_tickers_json(json.loads(texte)))
    try:
        t |= {l.split(",")[0] for l in (DONNEES / "data" / "prix.csv").read_text(encoding="utf-8").splitlines()[1:]}
    except OSError:
        pass
    return sorted(x for x in t if x and x.upper() == x)


def _tickers_json(x) -> list[str]:
    """Tickers dans une stratégie : valeurs de 'univers' et clés de 'cibles' / 'socle', à toute profondeur."""
    if isinstance(x, list):
        return [t for v in x for t in _tickers_json(v)]
    if not isinstance(x, dict):
        return []
    out = list(x.get("univers", [])) if isinstance(x.get("univers"), list) else []
    for k in ("cibles", "socle"):
        if isinstance(x.get(k), dict):
            out += list(x[k])
    return out + [t for k, v in x.items() if k not in ("univers", "cibles", "socle") for t in _tickers_json(v)]


def titres_du_profil() -> list[str]:
    try:
        u = json.loads((DONNEES / "univers_direct.json").read_text(encoding="utf-8"))
        return (u["titres"] | u.get("agent_seul", {}))[os.environ.get("BOT_PROFIL", "")]
    except (OSError, ValueError, KeyError):
        return tickers_connus()


def mesures(closes, dividendes=None) -> dict:
    c = closes.dropna()
    if len(c) < 20:
        return {}
    r = c.pct_change().dropna().iloc[-252:]
    return {"seances": len(c), "perf_1m": 100 * (c.iloc[-1] / c.iloc[max(0, len(c) - 22)] - 1),
            "perf_12m": 100 * (c.iloc[-1] / c.iloc[max(0, len(c) - 253)] - 1),
            "volatilite": 100 * float(r.std()) * 252 ** 0.5,
            "sous_plus_haut": 100 * (1 - c.iloc[-1] / c.iloc[-252:].max()),
            "rendement": 100 * float(dividendes.iloc[-252:].sum()) / float(c.iloc[-1]) if dividendes is not None else None}


def appliquer_filtre(lignes: dict[str, dict], criteres: dict) -> list[tuple[str, dict]]:
    def ok(m):
        for cle, (mes, sens) in {"perf_1m_min": ("perf_1m", 1), "perf_1m_max": ("perf_1m", -1),
                                 "perf_12m_min": ("perf_12m", 1), "perf_12m_max": ("perf_12m", -1),
                                 "sous_plus_haut_min": ("sous_plus_haut", 1), "volatilite_max": ("volatilite", -1),
                                 "rendement_min": ("rendement", 1), "rendement_max": ("rendement", -1)}.items():
            if cle in criteres and (m.get(mes) is None or sens * (m[mes] - criteres[cle]) < 0):
                return False
        return not criteres.get("secteur") or str(criteres["secteur"]).lower() == m.get("secteur", "").lower()
    tri = criteres.get("tri") if criteres.get("tri") in ("perf_1m", "perf_12m", "volatilite", "sous_plus_haut", "rendement") else "perf_12m"
    garde = [(t, m) for t, m in lignes.items() if m and ok(m)]
    return sorted(garde, key=lambda x: -(x[1].get(tri) or 0) if tri != "volatilite" else x[1].get(tri) or 0)[:15]


def mesures_du_jour(tickers: list[str]) -> dict[str, dict]:
    """{ticker: mesures}, gardées une heure pour tous les agents : 563 titres par appel, et Yahoo finissait par refuser. Ce qui manque est
    redemandé une fois ; une réponse partielle ne fait plus échouer l'outil."""
    import yfinance as yf

    f = DONNEES / "logs" / "filtre.json"
    try:
        garde = json.loads(f.read_text(encoding="utf-8")) if time.time() - f.stat().st_mtime < 3600 else {}
    except (OSError, ValueError):
        garde = {}
    for essai in range(2):
        if not (manque := [t for t in tickers if t not in garde]):
            break
        if essai:
            time.sleep(PAUSE_YAHOO)
        df = yf.download(manque, period="14mo", auto_adjust=True, actions=True, progress=False, threads=True)
        px, div = df["Close"], df["Dividends"] if "Dividends" in df else {}
        neuves = {t: m for t in manque if t in px and t in div and (m := mesures(px[t], div[t].fillna(0)))}
        garde |= {t: {k: v if isinstance(v, int) else float(v) for k, v in m.items()} for t, m in neuves.items()}
        if neuves:  # réécrire sans rien de neuf rajeunirait le fichier : l'heure ne passerait jamais
            f.parent.mkdir(exist_ok=True)
            f.write_text(json.dumps(garde), encoding="utf-8")
    return {t: garde[t] for t in tickers if t in garde}


def filtre(criteres: dict) -> str:
    tickers = titres_du_profil()
    if not tickers:
        return "Aucun titre connu."
    connues = mesures_du_jour(tickers)
    try:
        carte = json.loads((DONNEES / "tableau" / "carte.json").read_text(encoding="utf-8"))["titres"]
    except (OSError, ValueError, KeyError):
        carte = {}
    try:  # les titres hors de la carte (petites sociétés, entrées récentes)
        carte |= {t: {"n": n, "f": f} for t, (n, f) in json.loads(
            (DONNEES / "univers_direct.json").read_text(encoding="utf-8")).get("infos", {}).items() if t not in carte}
    except (OSError, ValueError):
        pass
    lignes = {t: m | {"secteur": carte.get(t, {}).get("f", ""), "nom": carte.get(t, {}).get("n", "")}
              for t, m in connues.items()}
    res = appliquer_filtre(lignes, criteres)
    if not res:
        return f"Aucun des {len(lignes)} titres connus ne passe ces critères."
    l = [f"{len(res)} titre(s) sur {len(lignes)} connus (perf 1 mois / 12 mois, volatilité, écart au plus haut d'un an, dividende) :"]
    l += [f"- {t} ({m['nom'] or '?'}, {m['secteur'] or '?'}) : {m['perf_1m']:+.1f} % / {m['perf_12m']:+.1f} %, vol {m['volatilite']:.0f} %, "
          f"-{m['sous_plus_haut']:.0f} % du plus haut, dividende {m['rendement']:.1f} %"
          + (f", cotée depuis {m['seances']} séances seulement : tout est compté depuis" if m["seances"] < 252 else "") for t, m in res]
    return "\n".join(l)


_appels = 0


def repondre(msg: dict) -> dict | None:
    i, methode = msg.get("id"), msg.get("method")
    if i is None:
        return None  # notification
    if methode == "initialize":
        return {"jsonrpc": "2.0", "id": i, "result": {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "bourse", "version": "1"}}}
    if methode == "tools/list":
        return {"jsonrpc": "2.0", "id": i, "result": {"tools": OUTILS}}
    if methode == "tools/call":
        p = msg.get("params", {})
        args = p.get("arguments") or {}
        global _appels
        _appels += 1
        if _appels > APPELS_MAX:
            return {"jsonrpc": "2.0", "id": i, "result": {"content": [{
                "type": "text", "text": f"Limite de {APPELS_MAX} appels atteinte : décide avec ce que tu as."}], "isError": True}}
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                texte = societe(str(args["ticker"])) if p.get("name") == "societe" else \
                    filtre(args) if p.get("name") == "filtre" else \
                    actualites(str(args["recherche"])) if p.get("name") == "actualites" else f"Outil inconnu : {p.get('name')}"
            erreur = False
            if p.get("name") == "societe" and not texte.startswith("Titre inconnu"):
                noter_enquete(str(args["ticker"]))
        except Exception as e:
            texte, erreur = f"Échec : {type(e).__name__}", True
        return {"jsonrpc": "2.0", "id": i, "result": {"content": [{"type": "text", "text": texte}], "isError": erreur}}
    return {"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "méthode inconnue"}}


def main() -> None:
    for ligne in sys.stdin:
        try:
            r = repondre(json.loads(ligne))
        except ValueError:
            continue
        if r is not None:
            sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
