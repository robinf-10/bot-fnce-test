"""Ce qu'il resterait après impôts, en PEA ou en compte-titres (argent FICTIF, recherche uniquement).

Repart du journal d'exécutions d'un backtest (`backtest.simuler`), sans le modifier :
- compte-titres (CTO) : prélèvement forfaitaire unique (PFU) sur les plus-values de l'année (prix moyen
  pondéré d'achat, pertes reportables 10 ans) et sur les dividendes ; payé le 15/09 de l'année suivante,
  il ne fructifie plus ensuite ;
- PEA : rien pendant la vie du plan ; à la sortie après 5 ans, prélèvements sociaux sur le gain total
  (avant 5 ans : PFU). Seuls les titres éligibles peuvent y être logés.
Hypothèses simplifiées : sortie totale à la fin, plafond du PEA ignoré, dividendes estimés par le rendement
glissant sur 12 mois (les cours sont déjà dividendes réinvestis).

Le rapport du labo (rejeu de chaque profil après impôts) vit dans le repo de données : code/fiscalite_rapport.py.
Sorties : <données>/tableau/fiscalite.json et <données>/backtests/<date>/fiscalite.md
"""

from __future__ import annotations

import bisect
import json
from datetime import date

# Taux 2026 (LFSS 2026, art. 12 : CSG de 9,2 à 10,6 % sur les revenus du capital). Vérifié le 18/12/2026 sur
# https://www.hagnere-patrimoine.fr/guides-patrimoine/comment-payer-moins-impots/lfss-2026-article-12-prelevements-sociaux
# Le PEA suit-il la hausse ? Les sources divergent : hypothèse prudente 18,6 %. À confirmer (Service-Public F2329).
TAUX = {"pfu": 0.314, "prelevements_sociaux": 0.186}
ANS_PEA = 5
REPORT_PERTES_ANS = 10

# Éligibilité PEA : hypothèse à vérifier chez le courtier avant tout achat réel.
ETF_PEA = {"DCAM.PA", "PSP5.PA", "PUST.PA", "MEUD.PA", "PTPXE.PA", "PAEEM.PA", "CG1.PA"}
NON_PEA = {"4GLD.DE", "XEON.DE", "IBGL.AS", "PMEH.PA",  # or, monétaire, obligations, immobilier
           "URW.PA"}  # foncière cotée (SIIC) : hors PEA par prudence, texte officiel pas encore relu
SUFFIXES_UE = (".PA", ".DE", ".AS", ".MI", ".MC", ".BR", ".HE", ".LS", ".IR", ".VI")


def eligible_pea(ticker: str) -> bool:
    return ticker in ETF_PEA or (ticker.endswith(SUFFIXES_UE) and ticker not in NON_PEA)


# Taxe sur les transactions financières : 0,4 % du prix d'achat, frais non compris, sur les sociétés françaises de plus
# d'un milliard d'euros ; ni les ETF, ni les ventes. Comptée en PEA aussi : le texte ne distingue pas les comptes.
# Taux : https://bofip.impots.gouv.fr/node/367607 ; liste pour 2027, vérifiée le 22/12/2026 :
# https://bofip.impots.gouv.fr/bofip/9789-PGP.html/identifiant=BOI-ANNX-000467-20261216
# shortcut: seulement les titres suivis et les membres du CAC 40, à compléter si un profil en achète d'autres, et à relire
# chaque mois de décembre (Airbus, STMicro, ArcelorMittal, Stellantis, Euronext et Eurofins ont leur siège hors de France).
COUTS_REELS_DEPUIS = "2027-01-01"  # la taxe et les dividendes comptent à partir de ce jour, jamais avant
TAXE_ACHAT_PCT = 0.4
TAXES = {f"{t}.PA" for t in (
    "AC ACA AF AI ALO BN BNP BVI CA CAP CS DG DSY EDEN EL EN ENGI FGR FR GLE HO KER LI LR MC ML OR ORA PUB RI RMS RNO "
    "SAF SAN SGO SOI SU SW TEP TTE URW VIE VIV VK").split()}


def cout_achat_pct(ticker: str, jour, frais_pct: float) -> float:
    """Ce qu'un achat coûte en plus de son montant, en % : les frais, et la taxe si le titre y est soumis."""
    return frais_pct + (TAXE_ACHAT_PCT if ticker in TAXES and str(jour)[:10] >= COUTS_REELS_DEPUIS else 0)


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def net_apres_impots(sim: dict, cours, rendements, enveloppe: str, taux: dict = TAUX) -> dict:
    """{brut, net, verse, impots, part_du_gain_imposee_pct} pour une sortie totale au dernier jour."""
    dates, valeurs, flux = sim["dates"], sim["valeurs"], sim["flux"]
    verse, brut = sum(flux), valeurs[-1]
    # indice de croissance (insensible aux versements) : un euro d'impôt payé au jour i aurait valu
    # indice[fin] / indice[i] à la fin
    indice = [1.0]
    for i in range(1, len(valeurs)):
        indice.append(indice[-1] * ((valeurs[i] - flux[i]) / valeurs[i - 1] if valeurs[i - 1] > 0 else 1.0))

    qte, pmp = {}, {}
    gains_par_an: dict[int, float] = {}
    for e in sorted(sim["executions"], key=lambda e: e["date_heure"]):
        t, q, c = e["ticker"], _f(e["quantite"]), _f(e["cours_eur"])
        if e["operation"] == "Achat":
            cout = q * c + _f(e.get("frais_eur"))
            pmp[t] = (qte.get(t, 0) * pmp.get(t, 0) + cout) / (qte.get(t, 0) + q) if qte.get(t, 0) + q else 0
            qte[t] = qte.get(t, 0) + q
        else:
            an = int(str(e["date_heure"])[:4])
            gains_par_an[an] = gains_par_an.get(an, 0) + q * c - _f(e.get("frais_eur")) - q * pmp.get(t, 0)
            qte[t] = qte.get(t, 0) - q

    impots, cout_total = 0.0, 0.0  # impots : payés ; cout_total : avec la croissance perdue
    parti = 0.0  # impôts déjà payés, en parts d'indice

    def a_moi(i: int) -> float:
        """Le backtest garde investi l'argent des impôts : cette part ne gagne plus rien, donc ne paie plus rien."""
        return max(0.0, 1 - parti * indice[i] / valeurs[i]) if valeurs[i] > 0 else 0.0

    if enveloppe == "cto":
        # dividendes : estimés au jour le jour (valeur de la ligne × rendement glissant / 252)
        div_par_an: dict[int, float] = {}
        if rendements is not None:
            positions = _positions_par_jour(sim["executions"], dates)
            r = rendements.reindex(cours.index).ffill()
            for d, pos in positions.items():
                for t, q in pos.items():
                    if q > 0 and t in r.columns:
                        y, p = r.at[_ts(d), t], cours.at[_ts(d), t]
                        if y == y and p == p:
                            div_par_an[d.year] = div_par_an.get(d.year, 0) + q * p * y / 252
        reports: list[tuple[int, float]] = []  # (année, perte restante)
        for an in sorted(set(gains_par_an) | set(div_par_an)):
            g = gains_par_an.get(an, 0)
            reports = [(a, p) for a, p in reports if an - a <= REPORT_PERTES_ANS]
            if g < 0:
                reports.append((an, -g))
                g = 0
            for k, (a, p) in enumerate(reports):
                use = min(p, g)
                g -= use
                reports[k] = (a, p - use)
            fin_an = bisect.bisect_right(dates, date(an, 12, 31)) - 1
            impot = taux["pfu"] * (g + div_par_an.get(an, 0)) * a_moi(fin_an)
            # payé au 15/09 de l'année suivante ; si la période finit avant, il part avec l'impôt de sortie
            paye = min(bisect.bisect_left(dates, date(an + 1, 9, 15)), len(dates) - 1)
            impots += impot
            cout_total += impot * indice[-1] / indice[paye]
            if date(an + 1, 9, 15) <= dates[-1]:
                parti += impot / indice[paye]
        latent = sum(q * _dernier(cours, t) - q * pmp.get(t, 0) for t, q in qte.items() if q > 1e-9)
        reste_pertes = sum(p for _, p in reports)
        sortie = taux["pfu"] * max(0.0, latent - reste_pertes) * a_moi(-1)
    else:
        annees = (dates[-1] - dates[0]).days / 365.25
        sortie = (taux["prelevements_sociaux"] if annees >= ANS_PEA else taux["pfu"]) * max(0.0, brut - verse)
    impots += sortie
    cout_total += sortie
    net = brut - cout_total
    gain = brut - verse
    return {"enveloppe": enveloppe, "brut": round(brut, 2), "net": round(net, 2), "verse": round(verse, 2),
            "impots_payes": round(impots, 2),
            "part_du_gain_perdue_pct": round(100 * cout_total / gain, 1) if gain > 0 else 0.0}


def _ts(d):
    import pandas as pd
    return pd.Timestamp(d)


def _dernier(cours, t) -> float:
    s = cours[t].dropna()
    return float(s.iloc[-1]) if len(s) else 0.0


def _positions_par_jour(executions: list[dict], dates: list[date]) -> dict:
    """Quantités détenues à la fin de chaque jour."""
    par_jour: dict[str, list[dict]] = {}
    for e in executions:
        par_jour.setdefault(str(e["date_heure"])[:10], []).append(e)
    qte, res = {}, {}
    for d in dates:
        for e in par_jour.get(d.isoformat(), []):
            signe = 1 if e["operation"] == "Achat" else -1
            qte[e["ticker"]] = qte.get(e["ticker"], 0) + signe * _f(e["quantite"])
        res[d] = dict(qte)
    return res
