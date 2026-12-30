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
from typing import NamedTuple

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


def taxe_pct(ticker: str, jour) -> float:
    """La taxe d'un achat, en % de son montant."""
    return TAXE_ACHAT_PCT if ticker in TAXES and str(jour)[:10] >= COUTS_REELS_DEPUIS else 0.0


class Tarif(NamedTuple):
    """Ce que prend le courtier à chaque ordre, achat ou vente : `fixe_eur` en compte-titres ; en PEA, la même somme mais au plus
    `pea_max_pct` % de l'ordre. `en_plus_pct` : % ajouté partout (glissement de prix du labo). `change_pct` : sur ce qui est changé
    au-delà de CHANGE_LIBRE_EUR par mois. `crypto_pct` : à la place du fixe pour une cryptomonnaie, avec un minimum (CRYPTO_MIN)."""
    fixe_eur: float
    pea_max_pct: float
    en_plus_pct: float = 0.0
    change_pct: float = 0.0
    crypto_pct: float = 0.0


# 1 € par ordre en compte-titres (Revolut) : https://help.revolut.com/fr-FR/help/wealth/stocks/trading-stocks/trading-fees/
# PEA : 0,5 % au plus pour un ordre en ligne (décret 2020-95). Vérifiés le 29/12/2026, https://www.amf-france.org/fr/actualites-publications/
# actualites/plafonnement-des-frais-pour-le-pea-que-faut-il-retenir
# Change, formule Standard en France : 1 % au-delà de 1 000 € par mois, crypto comprise (tarifs du 19/12/2026, archivés par MoneyVox :
# https://www.moneyvox.fr/tarif-bancaire/revolut/pdf/tarifs-decembre-2026-b.pdf). Le supplément du week-end ne joue pas :
# une action s'achète Bourse ouverte, une crypto se paie en euros.
# Crypto : 1,49 %, avec un minimum sous 200 € (barème officiel d'octobre 2026) :
# https://cdn.revolut.com/terms_and_conditions/pdf/personal_fees_exchanging_cryptocurrencies_2636198c_1.0.7_1792410083_en.pdf
# shortcut: les centimes des autorités américaines (0,01 à 0,02 $ par vente) et l'écart de prix de Revolut ne sont pas comptés.
TARIF = Tarif(1.0, 0.5, change_pct=1.0, crypto_pct=1.49)
MIN_ORDRE = 10  # €, le plus petit ordre d'un agent en compte-titres : au-dessus, c'est à lui de juger si l'ordre vaut son 1 € de frais
CHANGE_LIBRE_EUR = 1000.0
CRYPTO_MIN = ((5, 0.99), (25, 1.49), (100, 1.99), (150, 2.49), (float("inf"), 2.99))  # (jusqu'à ce montant, minimum)


def est_crypto(ticker: str) -> bool:
    return ticker.endswith("-EUR")


def en_dollars(ticker: str) -> bool:
    """New York n'a pas de suffixe chez Yahoo ; les Bourses suivies en Europe cotent en euros."""
    return bool(ticker) and "." not in ticker and not est_crypto(ticker)


def _tarif(t) -> Tarif:
    return t if isinstance(t, Tarif) else Tarif(0.0, 0.0, t)  # un nombre : tout en %, le modèle d'avant le 29/12/2026


def cout_ordre(montant: float, tarif, enveloppe: str = "CTO", taxe: float = 0.0, ticker: str = "") -> float:
    """En euros, ce qu'un ordre coûte en plus de son montant (`taxe` en %, pour un achat), change à part. Le fixe ne dépasse jamais l'ordre."""
    t = _tarif(tarif)
    if t.crypto_pct and est_crypto(ticker):
        fixe = max(min(montant, next(f for haut, f in CRYPTO_MIN if montant < haut)), montant * t.crypto_pct / 100)
    else:
        fixe = min(t.fixe_eur, montant * (t.pea_max_pct / 100 if enveloppe == "PEA" else 1))
    return fixe + montant * (t.en_plus_pct + taxe) / 100


def frais_change(montant: float, deja: float, tarif) -> float:
    """Le change de `montant` euros quand `deja` euros ont été changés ce mois-ci."""
    return min(montant, max(0.0, deja + montant - CHANGE_LIBRE_EUR)) * _tarif(tarif).change_pct / 100


def achat_possible(budget: float, tarif, enveloppe: str = "CTO", taxe: float = 0.0, ticker: str = "") -> float:
    """Le plus gros achat qui tient dans `budget`, coût compris (l'inverse de cout_ordre ; à quelques centimes près pour une crypto)."""
    t = _tarif(tarif)
    if t.crypto_pct and est_crypto(ticker):
        return max(0.0, budget - cout_ordre(budget, tarif, enveloppe, taxe, ticker))
    pct = 1 + (t.en_plus_pct + taxe) / 100
    return max(0.0, (budget - t.fixe_eur) / pct, budget / (pct + t.pea_max_pct / 100) if enveloppe == "PEA" else 0.0)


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
        div_par_an = {} if rendements is None else _dividendes_par_an(sim["executions"], dates, cours, rendements)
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


def _dernier(cours, t) -> float:
    s = cours[t].dropna()
    return float(s.iloc[-1]) if len(s) else 0.0


def _dividendes_par_an(executions: list[dict], dates: list[date], cours, rendements) -> dict[int, float]:
    """Dividendes estimés au jour le jour : valeur de chaque ligne le soir × rendement glissant / 252, sommés par année."""
    import numpy as np
    import pandas as pd
    tickers = sorted({e["ticker"] for e in executions} & set(rendements.columns) & set(cours.columns))
    colonne, ligne = {t: i for i, t in enumerate(tickers)}, {d.isoformat(): i for i, d in enumerate(dates)}
    q = np.zeros((len(dates), len(tickers)))
    for e in executions:
        if e["ticker"] in colonne:
            q[ligne[str(e["date_heure"])[:10]], colonne[e["ticker"]]] += (1 if e["operation"] == "Achat" else -1) * _f(e["quantite"])
    q, jours = q.cumsum(axis=0), pd.DatetimeIndex(dates)
    p = cours[tickers].reindex(jours).to_numpy()
    y = rendements[tickers].reindex(cours.index).ffill().reindex(jours).to_numpy()
    par_jour = np.nansum(np.where(q > 0, q * p * y / 252, 0.0), axis=1)
    return {int(a): float(x) for a, x in pd.Series(par_jour).groupby(jours.year).sum().items() if x}
