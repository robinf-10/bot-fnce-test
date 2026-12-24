"""Dossier d'un titre pour les agents (argent FICTIF) : cours passés, comptes officiels, fréquence passée. Sans token.

Tout est calculé par du code à partir de Yahoo Finance et de la SEC (sociétés déposant en normes américaines).
Chaque chiffre annuel garde la date du premier dépôt : `au` permet de ne lire que ce qui était public à une date.
"""

from __future__ import annotations

import json
from datetime import date

FORMES_ANNUELLES = ("10-K", "10-K/A", "10-KT", "20-F", "40-F")
# chaque ligne : les noms possibles d'un même poste, du plus courant au moins courant
POSTES = {
    "ventes": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
               "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "exploitation": ("OperatingIncomeLoss",),
    "benefice": ("NetIncomeLoss", "ProfitLoss"),
    "flux": ("NetCashProvidedByUsedInOperatingActivities",),
    "investissements": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    "fonds_propres": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    "dette_longue": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "actions": ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"),
}
HORIZON = 63  # séances de bourse : 3 mois


def pct(x) -> str:
    return f"{100 * x:+.1f} %" if isinstance(x, (int, float)) else "—"


def nb(x, f="{:.1f}") -> str:
    return f.format(x) if isinstance(x, (int, float)) else "—"


def comptes_annuels(faits: dict, au: date | None = None, n: int = 5) -> list[dict]:
    """Les n derniers exercices : {fin, depot, ventes, …}, du plus ancien au plus récent (format companyfacts de la SEC)."""
    gaap = (faits.get("facts") or {}).get("us-gaap") or {}
    ans: dict[str, dict] = {}
    for poste, noms in POSTES.items():
        for nom in noms:
            vus: dict[str, tuple] = {}
            for x in ((gaap.get(nom) or {}).get("units") or {}).get("shares" if poste == "actions" else "USD", []):
                if x.get("form") not in FORMES_ANNUELLES or (au and x["filed"] > au.isoformat()):
                    continue
                if x.get("start") and not 340 <= (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days <= 380:
                    continue  # un trimestre ou un cumul, pas un exercice
                premier, dernier, _ = vus.get(x["end"], (x["filed"], "", None))
                if x["filed"] >= dernier:  # chiffre corrigé plus tard : on garde le dernier publié
                    vus[x["end"]] = (min(premier, x["filed"]), x["filed"], x["val"])
                else:
                    vus[x["end"]] = (min(premier, x["filed"]), dernier, vus[x["end"]][2])
            for fin, (depot, _, val) in vus.items():
                a = ans.setdefault(fin, {"fin": fin, "depot": depot})
                a["depot"] = min(a["depot"], depot)
                a.setdefault(poste, val)
    # une date de bilan isolée (fonds propres d'un trimestre repris au 10-K) n'est pas un exercice
    return sorted((a for a in ans.values() if "benefice" in a or "ventes" in a), key=lambda a: a["fin"])[-n:]


def section_comptes(faits: dict | None, au: date | None = None) -> list[str]:
    ans = comptes_annuels(faits or {}, au)
    if not ans:
        return ["## Comptes annuels (SEC)", "", "- Pas de comptes SEC lisibles pour ce titre (société européenne, fonds, "
                "ou normes comptables différentes) : le dire si la doctrine en a besoin.", ""]

    def milliards(x):  # une petite société : 0,0007 et non 0,00, qui se lit « aucune vente »
        return nb(x / 1e9, "{:.2f}" if abs(x) >= 1e8 or not x else "{:.4f}")

    def md(a, cle):
        return milliards(a[cle]) if cle in a else "—"

    l = ["## Comptes annuels (SEC, en milliards de dollars)", "",
         "| Exercice fini le | Déposé le | Ventes | Résultat d'exploitation | Bénéfice | Trésorerie libre | Fonds propres | Dette longue |",
         "|---|---|---|---|---|---|---|---|"]
    for a in ans:
        libre = milliards(a["flux"] - a["investissements"]) if {"flux", "investissements"} <= set(a) else "—"
        l.append(f"| {a['fin']} | {a['depot']} | {md(a, 'ventes')} | {md(a, 'exploitation')} | {md(a, 'benefice')} | {libre} | "
                 f"{md(a, 'fonds_propres')} | {md(a, 'dette_longue')} |")
    n = [a.get("actions") for a in ans[-2:]]
    if len(n) == 2 and all(n):  # deux exercices du même rapport annuel : une division d'actions y est déjà corrigée
        l += ["", f"- Nombre d'actions en un an : {pct(n[1] / n[0] - 1)} (en baisse : la société rachète ses actions, chacune pèse plus ; "
              "en hausse : elle en crée, chacune pèse moins)"]
    return l + [""]


def _etat(c: list[float], i: int) -> tuple[bool, int]:
    """La situation d'un jour : au-dessus de sa moyenne de 200 séances ? et à quelle distance de son plus haut d'un an ?"""
    baisse = 1 - c[i] / max(c[i - 251:i + 1])
    return c[i] > sum(c[i - 199:i + 1]) / 200, 0 if baisse < .05 else 1 if baisse < .20 else 2


def frequence(c: list[float]) -> dict | None:
    """Que s'est-il passé 3 mois après, les autres fois où ce titre était dans la situation d'aujourd'hui ?

    Les cas sont espacés de 3 mois : des jours voisins raconteraient la même histoire plusieurs fois."""
    if len(c) < 252 + 2 * HORIZON:
        return None
    ici = _etat(c, len(c) - 1)
    cas, tous, i = [], [], 251
    while i + HORIZON < len(c):
        if _etat(c, i) == ici:
            cas.append(c[i + HORIZON] / c[i] - 1)
            i += HORIZON
        else:
            i += 1
    tous = [c[j + HORIZON] / c[j] - 1 for j in range(251, len(c) - HORIZON, HORIZON)]
    return {"etat": ici, "cas": sorted(cas), "tous": sorted(tous)}


def section_cours(c: list[float], devise: str = "") -> list[str]:
    """Cours passés (clôtures dans la devise du titre, dividendes réinvestis) et fréquence de réussite."""
    if len(c) < 64:
        return []

    def perf(j):
        return pct(c[-1] / c[-1 - j] - 1) if len(c) > j else "—"

    an = c[-253:]
    r = [b / a - 1 for a, b in zip(an, an[1:])]
    moy = sum(r) / len(r)
    vol = (sum((x - moy) ** 2 for x in r) / max(1, len(r) - 1)) ** .5 * 252 ** .5
    haut, pire = 0.0, 0.0
    for x in c[-1260:]:
        haut = max(haut, x)
        pire = min(pire, x / haut - 1)
    change = f" ; en {devise}, le change avec l'euro s'y ajoute" if devise and devise != "EUR" else ""
    l = [f"## Cours passés (calcul du bot{change})", "",
         f"- 1 mois {perf(21)} ; 3 mois {perf(63)} ; 1 an {perf(252)} ; 3 ans {perf(756)} ; 5 ans {perf(1259)}",
         f"- Volatilité sur un an : {100 * vol:.0f} % ; pire baisse sur 5 ans : {pct(pire)} ; "
         f"écart au plus haut d'un an : {pct(c[-1] / max(an) - 1)}"]
    f = frequence(c)
    if f:
        sens = "au-dessus" if f["etat"][0] else "en dessous"
        loin = ("à moins de 5 %", "entre 5 et 20 %", "à plus de 20 %")[f["etat"][1]]
        n = len(f["cas"])
        base = f"toutes périodes confondues : {100 * sum(x > 0 for x in f['tous']) / len(f['tous']):.0f} % ({len(f['tous'])} cas)"
        if n < 8:
            l.append(f"- Fréquence passée : seulement {n} cas comparables, trop peu pour conclure ; {base}")
        else:
            l.append(f"- Fréquence passée : {n} fois dans la même situation ({sens} de sa moyenne de 200 jours, {loin} sous son plus "
                     f"haut d'un an), en hausse 3 mois après {100 * sum(x > 0 for x in f['cas']) / n:.0f} % des fois ; {base} ; "
                     f"8 fois sur 10 entre {pct(f['cas'][n // 10])} et {pct(f['cas'][n - 1 - n // 10])}")
    return l + [""]


def ligne_valorisation(info: dict) -> list[str]:
    """Les critères que les fiches exigent (PER, rendement, dette) ; vide si Yahoo n'a rien."""
    div = info.get("dividendYield")
    if info.get("quoteType") == "ETF":
        frais = info.get("netExpenseRatio")
        return [f"- Fonds : rendement {nb(div, '{:.2f}')} % ; frais annuels {nb(frais, '{:.2f}')} %"] if div or frais else []
    if info.get("quoteType") != "EQUITY":
        return []
    return [f"- PER passé : {nb(info.get('trailingPE'))} ; PER attendu : {nb(info.get('forwardPE'))} ; prix / actif net : "
            f"{nb(info.get('priceToBook'))} ; capitalisation : {nb((info.get('marketCap') or 0) / 1e9)} Md {info.get('currency', '')} ; "
            f"actions en circulation : {nb((info.get('impliedSharesOutstanding') or info.get('sharesOutstanding') or 0) / 1e6, '{:.0f}')} M",
            f"- Dividende : {nb(div, '{:.2f}')} % ; part des bénéfices distribuée : {pct(info.get('payoutRatio'))} ; "
            f"dette / fonds propres : {nb(info.get('debtToEquity'))} % ; marge nette : {pct(info.get('profitMargins'))} ; "
            f"croissance des ventes : {pct(info.get('revenueGrowth'))} ; des bénéfices : {pct(info.get('earningsGrowth'))}"]


def closes(t, periode: str = "10y") -> list[float]:
    return [float(x) for x in t.history(period=periode, auto_adjust=True)["Close"].dropna()]


def sec(ticker: str, cik: int | None) -> dict | None:
    import veille

    brut = veille._get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", 30) if cik else None
    try:
        return json.loads(brut) if brut else None
    except ValueError:
        return None
