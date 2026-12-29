"""Bots de profil : les doctrines mécaniques traduites en règles (strategies.json), sans tokens.

Trois formes de stratégie, combinables avec des stops :
- `cibles` : poids fixes par ticker (Référence, Passif, Prudent, Alternatif) ;
- `univers` + `garder` : chaque mois, les N meilleurs sur 6-12 mois à poids égal (Momentum) ;
- `stops` seuls : le bot coupe les pertes / prend les bénéfices, l'agent choisit les titres (Small caps).
Le bot en tire des ordres ACHAT_MARCHE / VENTE_MARCHE ; traiter_ordres les exécute ensuite avec
les mêmes contrôles de liquidité que les ordres des agents.
"""

from __future__ import annotations

import re
from datetime import date

import fiscalite

RYTHMES = {"immediat", "hebdo"}  # hebdo = le lundi
JOURS_PAR_MOIS = 21  # séances de bourse
MOIS_MAX = 12  # historique disponible en direct : 13 mois
SCORES = ("momentum", "decote", "faible_volatilite", "rendement_dividende")


def _fraction(x, inclus_un=True) -> bool:
    return isinstance(x, (int, float)) and 0 < x and (x <= 1 if inclus_un else x < 1)


def valider(strat: dict) -> str | None:
    """Les agents pourront modifier strategies.json : on refuse tout ce qui est incohérent."""
    if "cibles" in strat and "univers" in strat:
        return "cibles et univers à la fois"
    if not ({"cibles", "univers", "stops"} & set(strat)):
        return "ni cibles, ni univers, ni stops"
    if "cibles" in strat:
        cibles = strat["cibles"]
        if not isinstance(cibles, dict) or not cibles:
            return "cibles manquantes"
        if any(not isinstance(t, str) or not t.strip() for t in cibles):
            return "ticker vide"
        if not all(_fraction(w) for w in cibles.values()):
            return "poids hors de ]0, 1]"
        if sum(cibles.values()) > 1.0001:
            return "somme des poids > 100 %"
        plafonds = strat.get("plafonds", {})
        if any(not _fraction(p) or p < cibles.get(t, 0) for t, p in plafonds.items()):
            return "plafond invalide ou sous la cible"
    if "univers" in strat:
        u, g = strat["univers"], strat.get("garder")
        if not isinstance(u, list) or not u or len(set(u)) != len(u) or not all(isinstance(t, str) and t for t in u):
            return "univers invalide"
        if not isinstance(g, int) or not 1 <= g <= len(u):
            return "garder doit être un entier entre 1 et la taille de l'univers"
        socle = strat.get("socle", {})
        if not isinstance(socle, dict) or not all(isinstance(t, str) and t and _fraction(w) for t, w in socle.items()):
            return "socle : {ticker: poids}"
        if sum(socle.values()) >= 1 or set(socle) & set(u):
            return "socle : poids total < 100 % et tickers hors de l'univers"
        if strat.get("score", "momentum") not in SCORES:
            return f"score inconnu (attendu : {', '.join(SCORES)})"
        if strat.get("fenetre_score_mois", 12) not in range(1, MOIS_MAX + 1):
            return f"fenetre_score_mois entre 1 et {MOIS_MAX}"
        if "plafond_ligne" in strat and not _fraction(strat["plafond_ligne"]):
            return "plafond_ligne hors de ]0, 1]"
        if strat.get("score") == "rendement_dividende":
            mini, maxi = strat.get("rendement_min", 0), strat.get("rendement_max", 1)
            if not (isinstance(mini, (int, float)) and isinstance(maxi, (int, float)) and 0 <= mini < maxi <= 1):
                return "rendement_min < rendement_max, entre 0 et 1"
        f = strat.get("fenetres_mois", [6, 12])
        # le direct ne télécharge que 13 mois d'historique
        if not isinstance(f, list) or not f or not all(isinstance(m, int) and 1 <= m <= MOIS_MAX for m in f):
            return f"fenetres_mois : liste de mois entre 1 et {MOIS_MAX}"
    if strat.get("mois_entre_classements", 1) not in (1, 2, 3, 4, 6, 12):
        return "mois_entre_classements : 1, 2, 3, 4, 6 ou 12"
    if strat.get("ponderation", "fixe") not in ("fixe", "inverse_volatilite"):
        return "ponderation : fixe ou inverse_volatilite"
    if strat.get("ponderation") == "inverse_volatilite":
        if "cibles" not in strat:
            return "inverse_volatilite demande des cibles"
        if strat.get("fenetre_vol_mois", 3) not in range(1, MOIS_MAX + 1):
            return f"fenetre_vol_mois entre 1 et {MOIS_MAX}"
    if "filtre_marche" in strat:
        fm = strat["filtre_marche"]
        if not isinstance(fm, dict) or not (isinstance(fm.get("indice"), str) and fm["indice"]):
            return "filtre_marche.indice : un ticker"
        if fm.get("mois") not in range(2, MOIS_MAX + 1) or not _fraction(fm.get("part")):
            return f"filtre_marche : mois entre 2 et {MOIS_MAX}, part dans ]0, 1]"
        if fm.get("refuge") is not None and not (isinstance(fm["refuge"], str) and fm["refuge"]):
            return "filtre_marche.refuge : un ticker, ou absent (liquidités)"
    if "filtre_tendance" in strat:
        ft = strat["filtre_tendance"]
        if not isinstance(ft, dict) or ft.get("mois") not in range(2, MOIS_MAX + 1):
            return f"filtre_tendance.mois entre 2 et {MOIS_MAX}"
        if ft.get("refuge") is not None and not (isinstance(ft["refuge"], str) and ft["refuge"]):
            return "filtre_tendance.refuge : un ticker, ou absent (liquidités)"
    if pilote_par_bot(strat):
        if strat.get("rythme") not in RYTHMES:
            return f"rythme inconnu (attendu : {', '.join(sorted(RYTHMES))})"
        if not _fraction(strat.get("part_par_achat", 1)):
            return "part_par_achat hors de ]0, 1]"
        if "ecart_max" in strat and not _fraction(strat["ecart_max"], inclus_un=False):
            return "ecart_max hors de ]0, 1["
    if "stops" in strat:
        s = strat["stops"]
        if not isinstance(s, dict) or not _fraction(s.get("perte_pct"), inclus_un=False):
            return "stops.perte_pct hors de ]0, 1["
        if "gain_pct" in s and not (isinstance(s["gain_pct"], (int, float)) and s["gain_pct"] > 0):
            return "stops.gain_pct doit être positif"
        if not _fraction(s.get("part_gain", 1)):
            return "stops.part_gain hors de ]0, 1]"
    return None


def pilote_par_bot(strat: dict) -> bool:
    """Vrai si le bot choisit les titres (pas seulement les stops) : l'agent n'est alors pas réveillé."""
    return "cibles" in strat or "univers" in strat


def _ordre(profil: str, jour: date, etiquette: str, type_ordre: str, ticker: str, raison: str,
           montant: float | None = None, quantite: float | None = None) -> dict:
    slug = re.sub(r"[^a-z0-9]", "", profil.lower())
    return {
        "id": f"{jour:%Y%m%d}-{slug}-{etiquette}", "cree_le": jour.isoformat(), "profil": profil,
        "type": type_ordre, "ticker": ticker,
        "quantite": round(quantite, 6) if quantite else "", "montant_eur": montant or "",
        "seuil_eur": "", "expire_le": jour.isoformat(), "statut": "ouvert", "raison": f"bot : {raison}",
    }


# ---------- poids cibles ----------

RAISONS_STOPS = ("bot : stop à", "bot : prise de bénéfice")


def debut_periode(jour: date, mois_entre: int = 1) -> date:
    """1er jour de la période de classement en cours (tous les `mois_entre` mois depuis janvier)."""
    return date(jour.year, jour.month - (jour.month - 1) % mois_entre, 1)


def bloques_par_stops(executions: list[dict], profil: str, depuis: date) -> set[str]:
    """Tickers vendus par un stop ou une prise de bénéfice depuis `depuis` : pas de rachat avant le prochain
    classement (sinon la stratégie rachète aussitôt et la prise de bénéfice se répète, frais à chaque tour)."""
    return {e["ticker"] for e in executions if e.get("profil") == profil and e.get("operation") == "Vente"
            and e.get("date_heure", "")[:10] >= depuis.isoformat()
            and str(e.get("raison", "")).startswith(RAISONS_STOPS)}


def ordres_du_jour(profil: str, strat: dict, compte: dict, cours: dict[str, float], jour: date,
                   tarif, min_ordre: float, reequilibrer: bool = False,
                   bloques: set[str] = frozenset(), enveloppe: str = "CTO") -> list[dict]:
    """Ordres que la doctrine impose aujourd'hui (vide si rien à faire). `bloques` : tickers à ne pas racheter.

    reequilibrer=True force un retour aux cibles (classement mensuel du momentum) ; sinon le
    rééquilibrage n'a lieu que si une ligne s'écarte de sa cible de plus de `ecart_max`.
    """
    plafonds = strat.get("plafonds", {})
    # des poids calculés peuvent dépasser un plafond : la vente « vers la cible » aurait alors une quantité négative
    cibles = {t: min(w, plafonds.get(t, 1)) for t, w in strat["cibles"].items()}
    if any(t not in cours for t in list(cibles) + list(compte["positions"])):
        return []  # un cours manque : on attend plutôt que de déséquilibrer
    valeurs = {t: p["quantite"] * cours[t] for t, p in compte["positions"].items() if p["quantite"] > 1e-9}
    total = compte["liquidite"] + sum(valeurs.values())
    if total <= 0:
        return []
    ordres, apres, produit = [], dict(valeurs), 0.0
    n = 0

    def vendre(t: str, valeur: float, raison: str):
        nonlocal produit, n
        n += 1
        ordres.append(_ordre(profil, jour, f"auto{n}", "VENTE_MARCHE", t, raison, quantite=valeur / cours[t]))
        apres[t] -= valeur
        produit += valeur - fiscalite.cout_ordre(valeur, tarif, enveloppe, ticker=t)

    # 1. une ligne au-dessus de son plafond revient à sa cible
    for t, plafond in plafonds.items():
        v = valeurs.get(t, 0)
        if v / total > plafond:
            vendre(t, v - cibles.get(t, 0) * total, f"{t} à {v / total:.0%}, au-dessus du plafond de {plafond:.0%}")

    # 2. rééquilibrage : tout ce qui dépasse sa cible est vendu (une ligne hors cibles l'est en entier)
    ecart = strat.get("ecart_max")
    if not reequilibrer and ecart:
        reequilibrer = any(abs(apres.get(t, 0) / total - cibles.get(t, 0)) > ecart for t in set(cibles) | set(apres))
    if reequilibrer:
        for t, v in list(apres.items()):
            surplus = v - cibles.get(t, 0) * total
            if surplus >= min_ordre or (t not in cibles and v > 0):
                vendre(t, surplus, "rééquilibrage vers la cible" if t in cibles else "sort des cibles")

    # 3. investir la liquidité vers les cibles, en commençant par les lignes en retard
    if not reequilibrer and strat["rythme"] == "hebdo" and jour.weekday() != 0:
        return ordres
    budget = (compte["liquidite"] if reequilibrer else compte["liquidite"] * strat.get("part_par_achat", 1)) + produit
    if budget < min_ordre:
        return ordres
    eligibles = {t: w for t, w in cibles.items() if apres.get(t, 0) / total < plafonds.get(t, 1) and t not in bloques}
    manques = {t: max(0.0, w * total - apres.get(t, 0)) for t, w in eligibles.items()}
    poids = {t: m for t, m in (manques if sum(manques.values()) > 0 else eligibles).items() if m > 0}
    budget = min(budget, sum(manques.values()) or budget)  # le reste doit rester liquide (stop, frein du mixte, part gardée)

    def achat(t: str, part: float) -> float:
        return int(fiscalite.achat_possible(part, tarif, enveloppe, fiscalite.taxe_pct(t, jour), t) * 100) / 100

    def montant(t: str) -> float:
        return achat(t, min(budget * poids[t] / sum(poids.values()), plafonds.get(t, 1) * total - apres.get(t, 0)))

    def mini(t: str) -> float:  # ouvrir une ligne à sa cible reste permis : écartée, elle serait oubliée jusqu'au prochain classement
        return min_ordre if t in valeurs else min(min_ordre, achat(t, cibles[t] * total) - 0.02)

    # frais fixes : quelques ordres d'au moins `min_ordre` sur les lignes les plus en retard, plutôt que de l'argent qui dort
    while petits := [t for t in poids if montant(t) < mini(t)]:
        del poids[min(petits, key=poids.get)]
    for t in poids:
        n += 1
        ordres.append(_ordre(profil, jour, f"auto{n}", "ACHAT_MARCHE", t, f"vers la cible de {cibles[t]:.0%}", montant=montant(t)))
    return ordres


# ---------- momentum ----------

def premier_jour_ouvre(jour: date) -> bool:
    # shortcut: seuls le 1er janvier et le 1er mai comptent comme fériés, à revoir si Pâques tombe un 1er du mois (2029)
    def ouvre(d: date) -> bool:
        return d.weekday() < 5 and (d.month, d.day) not in ((1, 1), (5, 1))
    return ouvre(jour) and not any(ouvre(jour.replace(day=d)) for d in range(1, jour.day))


def classer(univers: list[str], closes: dict[str, list[float]], garder: int,
            fenetres_mois: list[int] = (6, 12)) -> list[tuple[str, float]]:
    """Les `garder` meilleurs : moyenne des performances sur les fenêtres (6 et 12 mois par défaut), dividendes compris."""
    scores = []
    jours = [m * JOURS_PAR_MOIS for m in fenetres_mois]
    for t in univers:
        c = closes.get(t, [])
        if len(c) <= max(jours) or not all(c[-j - 1] for j in jours):
            continue  # historique trop court : pas classé
        scores.append((t, sum(c[-1] / c[-j - 1] - 1 for j in jours) / len(jours)))
    return sorted(scores, key=lambda x: -x[1])[:garder]


def scorer(strat: dict, closes: dict[str, list[float]], rendements: dict[str, float] | None = None
           ) -> list[tuple[str, float]]:
    """Les `garder` meilleurs de l'univers selon `score` (le plus haut d'abord). Historique trop court : pas classé.

    momentum : hausse moyenne sur `fenetres_mois` ; decote : écart au plus haut sur `fenetre_score_mois`
    (les plus loin d'abord) ; faible_volatilite : les moins volatils ; rendement_dividende : dividendes versés
    sur 12 mois / cours, entre rendement_min et rendement_max.
    """
    nature, u, garder = strat.get("score", "momentum"), strat["univers"], strat["garder"]
    if nature == "momentum":
        return classer(u, closes, garder, strat.get("fenetres_mois", [6, 12]))
    jours = strat.get("fenetre_score_mois", 12) * JOURS_PAR_MOIS
    scores = []
    for t in u:
        c = closes.get(t, [])
        if len(c) <= jours:
            continue
        if nature == "decote":
            haut = max(c[-jours:])
            if haut:
                scores.append((t, 1 - c[-1] / haut))
        elif nature == "faible_volatilite":
            v = _volatilite(c, jours)
            if v:
                scores.append((t, -v))
        else:
            y = (rendements or {}).get(t)
            if y is not None and strat.get("rendement_min", 0) <= y <= strat.get("rendement_max", 1):
                scores.append((t, y))
    return sorted(scores, key=lambda x: -x[1])[:garder]


def poids_selection(strat: dict) -> float:
    """Poids de chaque ligne choisie : le reste après le socle, à parts égales, sous le plafond par ligne."""
    w = (1 - sum(strat.get("socle", {}).values())) / strat["garder"]
    return min(w, strat.get("plafond_ligne", 1))


def a_besoin_d_historique(strat: dict) -> bool:
    return ("univers" in strat or strat.get("ponderation") == "inverse_volatilite" or "filtre_tendance" in strat
            or "filtre_marche" in strat)


def _volatilite(c: list[float], jours: int) -> float | None:
    if len(c) <= jours:
        return None
    r = [c[i] / c[i - 1] - 1 for i in range(len(c) - jours, len(c)) if c[i - 1]]
    m = sum(r) / len(r)
    v = (sum((x - m) ** 2 for x in r) / max(1, len(r) - 1)) ** 0.5
    return v or None


def _sous_tendance(c: list[float], jours: int) -> bool:
    """Cours sous sa moyenne mobile de `jours` séances (historique trop court : non)."""
    return len(c) >= jours and c[-1] < sum(c[-jours:]) / jours


def cibles_du_jour(strat: dict, compte: dict, jour: date, historique,
                   premier_du_mois: bool | None = None, rendements=None, freines=()) -> tuple[dict | None, bool]:
    """(stratégie avec ses poids cibles du jour, rééquilibrer ?).

    Modèles : poids fixes ; momentum (`univers`) ; pondération par inverse de la volatilité ; filtre de tendance
    (une ligne sous sa moyenne mobile passe au refuge, ou en liquidités) ; sélection dans un univers avec un
    socle d'ETF à poids fixe (`socle`, `score`, `plafond_ligne`). `rendements(tickers)` : rendements du dividende. Les poids dynamiques sont recalculés
    chaque jour pour l'argent frais ; on ne revend pour rééquilibrer qu'au jour de classement : le 1er jour ouvré
    du mois, tous les `mois_entre_classements` mois. `premier_du_mois` : le backtest connaît les fériés.
    `freines` : titres choisis au dernier classement mais retenus par l'agent du mixte ; leur part reste réservée.
    """
    if not a_besoin_d_historique(strat):
        return strat, False
    if premier_du_mois is None:
        premier_du_mois = premier_jour_ouvre(jour)
    classement = premier_du_mois and (jour.month - 1) % strat.get("mois_entre_classements", 1) == 0
    ft = strat.get("filtre_tendance")
    fm = strat.get("filtre_marche")
    besoin = (list(strat.get("univers") or strat["cibles"]) + list(strat.get("socle") or {})
              + ([ft["refuge"]] if ft and ft.get("refuge") else [])
              + ([fm["indice"]] + ([fm["refuge"]] if fm.get("refuge") else []) if fm else []))
    closes = None

    def histo():
        nonlocal closes
        if closes is None:
            closes = historique(besoin)
        return closes

    reequilibrer = False
    if "univers" in strat:
        poids, socle = poids_selection(strat), strat.get("socle", {})
        detenus = [t for t in dict.fromkeys([*compte["positions"], *freines]) if t in strat["univers"]]
        if classement or not detenus:
            r = rendements(strat["univers"]) if strat.get("score") == "rendement_dividende" and rendements else None
            top = scorer(strat, histo(), r)
            if not top or ("score" not in strat and len(top) < strat["garder"]):
                return None, False  # historique incomplet : réessayer plus tard
            s, reequilibrer = {**strat, "cibles": {**socle, **{t: poids for t, _ in top}}, "classement": top}, True
        else:
            s = {**strat, "cibles": {**socle, **{t: poids for t in detenus}}}
    else:
        s, reequilibrer = dict(strat), classement
        if strat.get("ponderation") == "inverse_volatilite":
            jours = strat.get("fenetre_vol_mois", 3) * JOURS_PAR_MOIS
            vols = {t: _volatilite(histo().get(t, []), jours) for t in strat["cibles"]}
            if all(vols.values()):  # sinon (historique court) : poids fixes
                total = sum(strat["cibles"].values())
                inv = {t: 1 / v for t, v in vols.items()}
                s["cibles"] = {t: round(total * x / sum(inv.values()), 4) for t, x in inv.items()}
    if ft:
        jours, refuge = ft["mois"] * JOURS_PAR_MOIS, ft.get("refuge")
        cibles = {}
        for t, w in s["cibles"].items():
            dest = refuge if t != refuge and _sous_tendance(histo().get(t, []), jours) else t
            if dest:
                cibles[dest] = round(cibles.get(dest, 0) + w, 4)
        s["cibles"] = cibles
    if fm:
        # marché sous sa tendance : `part` de chaque ligne passe au refuge (ou reste en liquidités)
        risque = _sous_tendance(histo().get(fm["indice"], []), fm["mois"] * JOURS_PAR_MOIS)
        s["marche_risque"] = risque
        reequilibrer = reequilibrer or premier_du_mois  # entrée et sortie du refuge chaque début de mois
        if risque:
            garde = 1 - fm["part"]
            retire = sum(w for t, w in s["cibles"].items() if t != fm.get("refuge")) * fm["part"]
            s["cibles"] = {t: (w if t == fm.get("refuge") else round(w * garde, 4)) for t, w in s["cibles"].items()}
            if fm.get("refuge"):
                s["cibles"][fm["refuge"]] = round(s["cibles"].get(fm["refuge"], 0) + retire, 4)

    s["cibles"] = {t: w for t, w in s["cibles"].items() if w > 0}
    return s, reequilibrer


# ---------- stops ----------

def resume_ajouter(resume: dict, e: dict) -> None:
    """Tient, par ticker du compte-titres (les stops ne vendent que là), la quantité et le coût de ce qui reste et la dernière prise de
    bénéfice : le backtest le met à jour à chaque exécution au lieu de relire tout le journal chaque jour (c'était 60 % du temps
    de calcul). Un titre entièrement vendu est oublié : son rachat repart du nouveau prix."""
    if (e.get("enveloppe") or "CTO").strip().upper() == "PEA":
        return
    r = resume.setdefault(e["ticker"], {"q": 0, "cout": 0, "tp": None})
    if e["operation"] == "Achat":
        r["q"] += float(e["quantite"])
        r["cout"] += float(e["montant_eur"]) + float(e["frais_eur"] or 0)
        return
    reste = r["q"] - float(e["quantite"])
    if reste <= 1e-6:
        del resume[e["ticker"]]
        return
    r["cout"] *= reste / r["q"]
    r["q"] = reste
    if str(e.get("raison", "")).startswith("bot : prise de bénéfice"):
        r["tp"] = e


def resume_stops(executions: list[dict], profil: str) -> dict:
    resume = {}
    for e in executions:
        if e["profil"] == profil:
            resume_ajouter(resume, e)
    return resume


def ordres_stops(profil: str, stops: dict, compte: dict, executions: list[dict], ordres: list[dict],
                 cours: dict[str, float], jour: date, resume: dict | None = None) -> list[dict]:
    """Stop de perte depuis le prix de revient moyen ; prise de bénéfice partielle à +gain_pct du prix de revient,
    puis de nouveau à +gain_pct au-dessus du prix de la dernière prise de bénéfice.
    `resume` : resume_stops(executions, profil) déjà tenu à jour (sinon calculé ici)."""
    if resume is None:
        resume = resume_stops(executions, profil)
    nouveaux = []
    for t, pos in compte["positions"].items():
        if pos["quantite"] <= 1e-9 or t not in cours:
            continue
        if any(o["profil"] == profil and o["ticker"].strip() == t and o.get("statut") == "ouvert"
               and (o["type"].startswith("VENTE") or o["type"] == "STOP_LOSS") for o in ordres):
            continue  # une vente est déjà posée
        r = resume.get(t)
        q_achat = r["q"] if r else 0
        if not q_achat:
            continue
        pru = r["cout"] / q_achat
        prix = cours[t]
        if prix <= pru * (1 - stops["perte_pct"]):
            nouveaux.append(_ordre(profil, jour, f"stop-{t}", "VENTE_MARCHE", t,
                                   f"stop à −{stops['perte_pct']:.0%} (prix de revient {pru:.2f} €)",
                                   quantite=pos["quantite"]))
        elif "gain_pct" in stops:
            # après une prise de bénéfice, la suivante attend +gain_pct au-dessus du prix de cette vente :
            # on laisse courir le reste (sinon chaque rachat la redéclenche, frais à chaque tour)
            reference = pru
            if (v := r["tp"]):
                reference = max(pru, float(v["montant_eur"]) / float(v["quantite"]))
            if prix >= reference * (1 + stops["gain_pct"]):
                nouveaux.append(_ordre(profil, jour, f"tp-{t}", "VENTE_MARCHE", t,
                                       f"prise de bénéfice à +{stops['gain_pct']:.0%} (référence {reference:.2f} €)",
                                       quantite=pos["quantite"] * stops.get("part_gain", 1)))
    return nouveaux
