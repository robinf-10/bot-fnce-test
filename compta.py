"""Comptabilité des portefeuilles FICTIFS : le repo est la référence.

Tout se recalcule depuis data/versements.csv et data/executions.csv (jamais de solde stocké
à la main) : liquidité = versé − achats − frais + ventes, comme l'onglet Classement du Sheet.
Le bilan du soir note chaque décision contre la Référence MSCI World.

Deux poches par profil (depuis le 19/12/2026) : le compte-titres (CTO, clés `liquidite` et `positions` du compte)
et le PEA (`pea`), qui reçoit `part_pea_pct` de chaque versement daté d'après `pea_depuis`. Une vente avec
plus-value en CTO compte l'impôt (flat tax) sur le cumul de l'année (gains moins pertes ; une perte restante se
reporte 10 ans) ; l'impôt d'une année ne sort de la liquidité qu'au 15/09 de l'année suivante (solde de l'impôt
sur le revenu), comme dans la vraie vie : `impots` est l'impôt dû, `impots_payes` ce qui est déjà sorti.
Rien n'est retiré en PEA (les comptes valent « sans rien retirer »). Depuis le 01/01/2027 (`fiscalite.COUTS_REELS_DEPUIS`),
les dividendes de data/dividendes.csv sont versés, et la taxe française sur les achats est dans `frais_eur`.
"""

from __future__ import annotations

from datetime import date, timedelta
from math import prod

import fiscalite

TAUX_CTO = fiscalite.TAUX["pfu"]
ANNEES_REPORT = 10
PAIEMENT_IMPOT = (9, 15)  # l'impôt d'une année est prélevé vers la mi-septembre de l'année suivante
HORIZONS = (1, 7, 30, 90, 180, 365)  # jours calendaires ; les longs comptent le plus pour des doctrines de long terme


def _f(x) -> float:
    return float(str(x).replace(",", ".")) if str(x).strip() else 0.0


def part_pea(parts: dict | None, profil: str) -> float:
    """Part PEA (en %) d'un profil ; un jumeau et un mixte prennent celle de leur agent."""
    return float((parts or {}).get(profil.removesuffix(" (jumeau)").removesuffix(" (mixte)"), 0))


def poche(c: dict, enveloppe: str | None) -> dict:
    """La poche visée d'un compte : le compte lui-même pour le CTO, c["pea"] pour le PEA."""
    if (enveloppe or "CTO").strip().upper() == "PEA":
        return c.setdefault("pea", {"liquidite": 0.0, "positions": {}})
    return c


def ajuster_divisions(lignes: list[dict], divisions: list[dict]) -> list[dict]:
    """Les lignes d'avant une division d'actions, comptées en parts d'aujourd'hui, comme les cours de Yahoo : 2 parts à 500 € deviennent
    20 parts à 50 €. À appliquer à la lecture : les fichiers gardent ce qui s'est passé. Une scission (ratio 1,07) compte comme
    des parts en plus : sa valeur est réinvestie dans le titre."""
    par: dict[str, list] = {}
    for d in divisions:
        par.setdefault(d["ticker"], []).append((d["date"], _f(d["ratio"])))
    res = []
    for l in lignes:
        jour = (l.get("date_heure") or l["date"])[:10]
        ratio = prod(x for j, x in par.get(l["ticker"], []) if jour < j)
        if ratio != 1:
            l = dict(l)
            if "quantite" in l:
                l["quantite"] = _f(l["quantite"]) * ratio
            cle = "cours_eur" if "cours_eur" in l else "montant_eur"  # un dividende est un montant par part
            l[cle] = _f(l[cle]) / ratio
        res.append(l)
    return res


def calculer_comptes(profils: list[str], versements: list[dict], executions: list[dict],
                     jour: date, parts_pea: dict | None = None, pea_depuis: str = "",
                     dividendes: list[dict] = ()) -> dict[str, dict]:
    """{profil: {verse, liquidite, positions: {ticker: {quantite, investi, cout}}, pea: {...}, impots, ...}}."""
    comptes = {}
    for p in profils:
        part = part_pea(parts_pea, p) / 100
        verse = pea = 0.0
        for v in versements:
            if date.fromisoformat(v["date"]) <= jour:
                m = _f(v["montant_eur"])
                verse += m
                if pea_depuis and v["date"] >= pea_depuis:
                    pea += m * part
        comptes[p] = {"verse": verse, "liquidite": verse - pea, "positions": {},
                      "pea": {"liquidite": pea, "positions": {}}, "impots": 0.0, "impots_ordres": {},
                      "fisc": {"annee": None, "realise": 0.0, "paye": 0.0, "reports": []}}
    # un dividende va à qui détenait le titre la veille du détachement : il passe avant les ordres de ce jour-là
    a_verser = sorted((d for d in dividendes if fiscalite.COUTS_REELS_DEPUIS <= d["date"] <= jour.isoformat()),
                      key=lambda d: d["date"])
    verses = dict.fromkeys(comptes, 0)
    for e in executions:
        c = comptes.get(e["profil"])
        if c is None:
            continue  # profil inconnu : signalé par verifier_ordre, pas compté
        while verses[e["profil"]] < len(a_verser) and a_verser[verses[e["profil"]]]["date"] <= e["date_heure"][:10]:
            _verser_dividende(c, a_verser[verses[e["profil"]]])
            verses[e["profil"]] += 1
        _appliquer_une(c, e)
    for p, c in comptes.items():
        for d in a_verser[verses[p]:]:
            _verser_dividende(c, d)
    for c in comptes.values():
        for an, m in c.get("impots_par_an", {}).items():
            if jour >= date(an + 1, *PAIEMENT_IMPOT):
                c["liquidite"] -= m
                c["impots_payes"] = round(c.get("impots_payes", 0.0) + m, 2)
        for q in (c, c["pea"]):
            q["liquidite"] = round(q["liquidite"], 2)
            q["positions"] = {t: x for t, x in q["positions"].items() if abs(x["quantite"]) > 1e-9}
    return comptes


def _impot_cto(c: dict, annee: int, gain: float) -> float:
    """Ajoute un gain (ou une perte) réalisé en CTO ; renvoie l'impôt à retirer (négatif = rendu)."""
    f = c.setdefault("fisc", {"annee": None, "realise": 0.0, "paye": 0.0, "reports": []})
    if f["annee"] != annee:
        if f["annee"] is not None:  # clôture de l'année précédente
            if f["realise"] < 0:
                f["reports"].append([f["annee"], -f["realise"]])
            else:
                reste = f["realise"]
                for r in f["reports"]:
                    pris = min(r[1], reste)
                    r[1] -= pris
                    reste -= pris
        f["reports"] = [r for r in f["reports"] if r[1] > 1e-9 and r[0] >= annee - ANNEES_REPORT]
        f.update(annee=annee, realise=0.0, paye=0.0)
    f["realise"] += gain
    dispo = sum(r[1] for r in f["reports"])
    du = round(TAUX_CTO * max(0.0, f["realise"] - dispo), 2)
    delta = round(du - f["paye"], 2)
    f["paye"] = du
    return delta


def _verser_dividende(c: dict, d: dict) -> None:
    """Crédite un dividende (brut, en euros par part) : impôt pris au versement en compte-titres, rien en PEA.

    shortcut: versé le jour du détachement, pas quelques jours ou semaines après ; la retenue à la source étrangère est
    supposée récupérée par le crédit d'impôt, donc ignorée, même en PEA où elle est perdue. À affiner si elle pèse."""
    for q_poche in (c, c["pea"]):
        brut = round(q_poche["positions"].get(d["ticker"], {}).get("quantite", 0.0) * _f(d["montant_eur"]), 2)
        if brut <= 0:
            continue
        impot = round(brut * TAUX_CTO, 2) if q_poche is c else 0.0
        q_poche["liquidite"] += brut - impot
        if q_poche is c and fiscalite.en_dollars(d["ticker"]):
            c["dollars"] = c.get("dollars", 0.0) + brut - impot
        c["impots"] = round(c["impots"] + impot, 2)
        c["impots_payes"] = round(c.get("impots_payes", 0.0) + impot, 2)
        c["dividendes"] = round(c.get("dividendes", 0.0) + brut, 2)


def changer(c: dict, operation: str, ticker: str, montant: float, frais: float, enveloppe: str, mois: str, tarif) -> tuple[float, float]:
    """(euros changés pour cet ordre : + en dollars, − en euros ; frais de change). Le produit d'une vente à New York reste en dollars
    et paie les achats suivants ; seul le reste est changé. Une crypto se paie en euros mais compte dans la limite du mois.

    shortcut: les dollars gardés valent leur prix en euros du jour de la vente, à revoir si un compte en garde des mois."""
    if (enveloppe or "CTO").strip().upper() == "PEA":
        return 0.0, 0.0
    dollars, change = c.get("dollars", 0.0), 0.0
    if operation == "Achat":
        if fiscalite.en_dollars(ticker):
            change = max(0.0, montant - dollars)
        else:
            change = -min(dollars, max(0.0, montant + frais - (c["liquidite"] - dollars)))
    m, deja = c.get("change_mois", ("", 0.0))
    return change, fiscalite.frais_change(abs(change) + (montant if fiscalite.est_crypto(ticker) else 0.0), deja if m == mois else 0.0, tarif)


def _suivre_dollars(c: dict, e: dict, montant: float) -> None:
    change, mois = _f(e.get("change_eur") or 0), e["date_heure"][:7]
    if fiscalite.en_dollars(e["ticker"]):
        change_net = change + (montant if e["operation"] == "Vente" else -montant)
    else:
        change_net = change
    c["dollars"] = max(0.0, c.get("dollars", 0.0) + change_net)
    m, deja = c.get("change_mois", ("", 0.0))
    c["change_mois"] = (mois, (deja if m == mois else 0.0) + abs(change) + (montant if fiscalite.est_crypto(e["ticker"]) else 0.0))


def _appliquer_une(c: dict, e: dict) -> None:
    q_poche = poche(c, e.get("enveloppe"))
    montant, frais, q = _f(e["montant_eur"]), _f(e["frais_eur"]), _f(e["quantite"])
    if q_poche is c:
        _suivre_dollars(c, e, montant)
    pos = q_poche["positions"].setdefault(e["ticker"], {"quantite": 0.0, "investi": 0.0, "cout": 0.0})
    pos.setdefault("cout", pos["investi"])
    if e["operation"] == "Achat":
        q_poche["liquidite"] -= montant + frais
        pos["quantite"] += q
        pos["investi"] += montant + frais
        pos["cout"] += montant + frais
        return
    cout = pos["cout"] * q / pos["quantite"] if pos["quantite"] > 1e-9 else 0.0  # prix moyen pondéré
    q_poche["liquidite"] += montant - frais
    pos["quantite"] -= q
    pos["investi"] -= montant - frais
    pos["cout"] -= cout
    if q_poche is c:  # vente en compte-titres : impôt dû, payé en septembre suivant (calculer_comptes)
        an = int(e["date_heure"][:4])
        impot = _impot_cto(c, an, montant - frais - cout)
        if impot:
            par_an = c.setdefault("impots_par_an", {})
            par_an[an] = round(par_an.get(an, 0.0) + impot, 2)
            c["impots"] = round(c.get("impots", 0.0) + impot, 2)
            c.setdefault("impots_ordres", {})[e["ordre_id"]] = impot


def verifier_ordre(comptes: dict, profil: str, operation: str, ticker: str,
                   quantite: float, cout_total: float, enveloppe: str = "CTO") -> str | None:
    """Renvoie le statut d'erreur si l'ordre est impossible, sinon None."""
    if comptes.get(profil) is None:
        return "erreur_profil"
    if (enveloppe or "CTO").strip().upper() not in ("CTO", "PEA"):
        return "erreur_enveloppe"
    if (enveloppe or "").strip().upper() == "PEA" and operation == "Achat" and not fiscalite.eligible_pea(ticker):
        return "erreur_pea"
    c = poche(comptes[profil], enveloppe)
    if operation == "Achat" and cout_total > c["liquidite"] + 1e-6:
        return "erreur_liquidite"
    if operation == "Vente" and quantite > c["positions"].get(ticker, {}).get("quantite", 0) + 1e-9:
        return "erreur_position"
    return None


def appliquer(comptes: dict, execution: dict) -> None:
    """Met à jour les comptes après une exécution (pour enchaîner les ordres d'un même passage)."""
    c = comptes[execution["profil"]]
    _appliquer_une(c, execution)
    for q in (c, c.get("pea") or {"positions": {}, "liquidite": 0.0}):
        q["liquidite"] = round(q["liquidite"], 2)
        q["positions"] = {t: x for t, x in q["positions"].items() if abs(x["quantite"]) > 1e-9}


def lignes_comptes(comptes: dict, cours: dict[str, float]) -> tuple[list[dict], list[dict]]:
    """Lignes de data/comptes.csv et data/positions.csv au cours du moment (total = CTO + PEA - impôt encore à payer)."""
    resume, positions = [], []
    for profil, c in comptes.items():
        valeurs = {}
        for env, q in (("CTO", c), ("PEA", c.get("pea") or {"liquidite": 0.0, "positions": {}})):
            valeur_pos = 0.0
            for t, p in sorted(q["positions"].items()):
                if abs(p["quantite"]) < 1e-9:
                    continue
                prix = cours.get(t)
                valeur = round(p["quantite"] * prix, 2) if prix is not None else None
                valeur_pos += valeur or 0
                positions.append({
                    "profil": profil, "enveloppe": env, "ticker": t, "quantite": round(p["quantite"], 6),
                    "cours_eur": prix, "valeur_eur": valeur, "investi_net_eur": round(p["investi"], 2),
                    "plus_value_eur": round(valeur - p.get("cout", p["investi"]), 2) if valeur is not None else None,
                })
            valeurs[env] = (q["liquidite"], valeur_pos)
        liq = valeurs["CTO"][0] + valeurs["PEA"][0]
        valeur_pos = valeurs["CTO"][1] + valeurs["PEA"][1]
        # l'impôt des ventes de l'année sort en septembre suivant : déjà retiré du total, sinon vendre avec un gain paraîtrait gratuit au verdict
        total = round(liq + valeur_pos - (c.get("impots", 0.0) - c.get("impots_payes", 0.0)), 2)
        resume.append({
            "profil": profil, "verse_eur": round(c["verse"], 2), "liquidite_eur": round(liq, 2),
            "positions_eur": round(valeur_pos, 2), "total_eur": total,
            "gain_eur": round(total - c["verse"], 2),
            "performance_pct": round((total / c["verse"] - 1) * 100, 2) if c["verse"] else 0,
            "pea_eur": round(sum(valeurs["PEA"]), 2), "liquidite_pea_eur": round(valeurs["PEA"][0], 2),
            "impots_eur": round(c.get("impots", 0.0), 2),
        })
    return resume, positions


def cours_le(historique: list[dict], ticker: str, jour: date) -> float | None:
    """Premier cours de clôture relevé à partir de `jour` (le bilan du soir peut manquer un jour)."""
    dates = sorted((h["date"], _f(h["cours_eur"])) for h in historique
                   if h["ticker"] == ticker and h["date"] >= jour.isoformat())
    return dates[0][1] if dates else None


def noter(executions: list[dict], historique: list[dict], reference: str,
          impots: dict[str, float] | None = None, dividendes: list[dict] = ()) -> list[dict]:
    """Note de chaque décision : écart (en points) avec la Référence sur 1, 7, 30, 90, 180 et 365 jours.

    Positive = mieux que d'acheter la Référence. Une vente est bonne si le titre baisse ensuite, moins ce
    qu'elle a coûté (frais et impôt payé, en points du montant) : garder ne coûte rien. Un achat est noté
    avant ses frais (1 €, soit 1 point pour 100 €, 2 pour 50 €), qui se lisent dans la valeur du compte : seule la taxe sur
    les actions françaises est retirée. Les dividendes détachés entre-temps comptent, puisque la Référence réinvestit les siens.
    shortcut: la Référence est prise à sa clôture du jour de l'ordre, pas à l'heure exacte ;
    passer à des cours horaires si les ordres intrajournaliers deviennent nombreux.
    """
    notes = []
    for e in executions:
        d0 = date.fromisoformat(e["date_heure"][:10])
        r0 = cours_le(historique, reference, d0)
        p0 = _f(e["cours_eur"])
        ligne = {k: e[k] for k in ("ordre_id", "profil", "operation", "ticker")}
        ligne["date"] = d0.isoformat()
        for h in HORIZONS:
            p = cours_le(historique, e["ticker"], d0 + timedelta(days=h))
            r = cours_le(historique, reference, d0 + timedelta(days=h))
            if None in (p, r, r0) or not p0:
                ligne[f"note_{h}j"] = ""
                continue
            fin = (d0 + timedelta(days=h)).isoformat()
            p += sum(_f(d["montant_eur"]) for d in dividendes if d["ticker"] == e["ticker"] and d0.isoformat() < d["date"] <= fin)
            ecart = (p / p0 - 1) - (r / r0 - 1)
            if e["operation"] == "Achat":
                ligne[f"note_{h}j"] = round(100 * ecart - fiscalite.taxe_pct(e["ticker"], d0), 2)
            else:
                m = _f(e["montant_eur"])
                cout = (_f(e.get("frais_eur") or 0) + (impots or {}).get(e["ordre_id"], 0.0)) / m if m else 0.0
                ligne[f"note_{h}j"] = round(100 * (-ecart - cout), 2)
        notes.append(ligne)
    return notes


def bilan_markdown(jour: date, resume: list[dict], notes: list[dict]) -> str:
    """Le bilan du soir : court, pour être lu par un agent sans dépenser de tokens."""
    ref = next((r for r in resume if r["profil"].startswith("Référence")), None)
    lignes = [f"# Bilan du {jour.isoformat()} (argent fictif)", "",
              "| Profil | Total € | Perf. | vs Référence | Meilleur coup | Pire coup |",
              "|---|---|---|---|---|---|"]
    for r in sorted(resume, key=lambda r: -r["performance_pct"]):
        mes = [n for n in notes if n["profil"] == r["profil"]]
        notees = [(_meilleure_note(n), n) for n in mes if _meilleure_note(n) is not None]
        top = max(notees, key=lambda x: x[0], default=None)
        flop = min(notees, key=lambda x: x[0], default=None)
        vs = f"{r['performance_pct'] - ref['performance_pct']:+.2f} pts" if ref else ""
        lignes.append(f"| {r['profil']} | {r['total_eur']:.2f} | {r['performance_pct']:+.2f} % | {vs} | "
                      f"{_coup(top)} | {_coup(flop)} |")
    lignes += ["", "Note d'un coup = écart en points avec la Référence depuis l'ordre "
               "(30 j si disponible, sinon 7 j, sinon 1 j). Une note sur 1 jour est surtout du bruit. "
               "Une vente compte ses frais et l'impôt payé (compte-titres)."]
    return "\n".join(lignes) + "\n"


def _meilleure_note(n: dict) -> float | None:
    for h in reversed(HORIZONS):
        if n.get(f"note_{h}j") not in ("", None):
            return float(n[f"note_{h}j"])
    return None


def _coup(x) -> str:
    if not x:
        return "—"
    note, n = x
    return f"{n['operation']} {n['ticker']} du {n['date']} ({note:+.2f})"
