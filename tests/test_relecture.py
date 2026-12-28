"""Les sept bugs trouvés à la relecture du 28/12/2026 : un test (ou plus) pour chacun."""
import json
import sys
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot  # noqa: E402
import compta  # noqa: E402
import reveil  # noqa: E402
import strategies  # noqa: E402
import test_mixte  # noqa: E402

LUNDI = datetime(2027, 2, 1, 15, 35, tzinfo=test_mixte.PARIS)


def compte(liquidite, positions=None):
    return {"liquidite": liquidite, "positions": {t: {"quantite": q, "investi": 0.0, "cout": q * 100} for t, q in (positions or {}).items()},
            "pea": {"liquidite": 0.0, "positions": {}}, "impots": 0.0}


def execution(operation, quantite, montant, jour, raison="", ticker="X", **k):
    return {"date_heure": f"{jour}T10:00:00+01:00", "ordre_id": f"{operation}{jour}", "profil": "P", "operation": operation, "ticker": ticker,
            "quantite": str(quantite), "cours_eur": str(montant / quantite), "montant_eur": str(montant), "frais_eur": "0", "raison": raison,
            "enveloppe": "CTO", **k}


def yahoo(closes, devises=None, divisions=None):
    """Un faux yfinance ; `devises` : une valeur absente donne une réponse sans devise, une exception est levée."""
    mod = types.ModuleType("yfinance")

    class Ticker:
        def __init__(self, t):
            self.t = t

        @property
        def info(self):
            d = (devises or {}).get(self.t)
            if isinstance(d, Exception):
                raise d
            return {"currency": d} if d else {}

    def download(tickers, **kw):
        jours = pd.date_range("2027-02-01", periods=max(map(len, closes.values())))
        cols = {}
        for t in tickers:
            cols[t, "Close"] = pd.Series(closes.get(t, []), index=jours[:len(closes.get(t, []))], dtype=float)
            if kw.get("actions"):
                cols[t, "Stock Splits"] = pd.Series({pd.Timestamp(j): r for j, r in (divisions or {}).get(t, {}).items()}, dtype=float)
        return pd.DataFrame(cols, index=jours)

    mod.Ticker, mod.download = Ticker, download
    return mock.patch.dict(sys.modules, {"yfinance": mod})


class Test1Devise(unittest.TestCase):
    def test_pas_de_devise_pas_de_cours(self):
        """Une action à 100 $ dont Yahoo ne dit pas la devise ne vaut pas 100 € : elle attend, et rien de faux n'est gardé."""
        for panne in (OSError("base verrouillée"), None):
            devises = {}
            with yahoo({"AAPL": [99, 100], "VTV": [10, 10], "USDEUR=X": [.9, .9]}, {"AAPL": panne, "VTV": "USD"}):
                self.assertEqual(list(bot.recuperer_cours(["AAPL", "VTV"], devises)), ["VTV"])
            self.assertEqual(devises, {"VTV": "USD"})


class Test2Divisions(unittest.TestCase):
    DIV = [{"date": "2027-02-10", "ticker": "X", "ratio": "10.0"}]

    def test_yahoo_annonce_la_division(self):
        with yahoo({"X": [10, 10.1]}, {"X": "EUR"}, {"X": {"2027-02-02": 10.0}}):
            cours = bot.recuperer_cours(["X"], {})
        self.assertEqual(bot.divisions_nouvelles(cours, []), [{"date": "2027-02-02", "ticker": "X", "ratio": 10.0}])
        self.assertEqual(bot.divisions_nouvelles(cours, [{"date": "2027-02-02", "ticker": "X", "ratio": "10.0"}]), [])

    def test_le_compte_ne_bouge_pas(self):
        versements = [{"date": "2027-01-04", "montant_eur": "1000"}]
        ex = [execution("Achat", 2, 1000, "2027-01-05"), execution("Vente", 5, 300, "2027-03-01")]  # achetée 500 €, puis vendue 60 €
        c = compta.calculer_comptes(["P"], versements, compta.ajuster_divisions(ex, self.DIV), date(2027, 3, 2))["P"]
        self.assertAlmostEqual(c["positions"]["X"]["quantite"], 15)
        self.assertAlmostEqual(c["positions"]["X"]["cout"], 750)
        self.assertAlmostEqual(c["impots"], round(compta.TAUX_CTO * 50, 2))  # 5 × (60 − 50) : pas une perte de 2 200 €
        self.assertEqual(ex[0]["quantite"], "2")  # le journal n'est pas touché

    def test_stops_notes_et_dividendes(self):
        ex = compta.ajuster_divisions([execution("Achat", 2, 1000, "2027-02-01")], self.DIV)
        stop = {"perte_pct": .15}
        c = {"positions": {"X": {"quantite": 20}}}
        self.assertEqual(strategies.ordres_stops("P", stop, c, ex, [], {"X": 50.0}, date(2027, 2, 10)), [])
        histo = compta.ajuster_divisions([{"date": d, "ticker": t, "cours_eur": p} for d, x in (("2027-02-01", 500), ("2027-02-08", 550), ("2027-03-03", 60))
                                          for t, p in (("X", x), ("REF", 1))], self.DIV)
        n = compta.noter(ex, histo, "REF")[0]
        self.assertEqual((n["note_7j"], n["note_30j"]), (10.0, 20.0))
        self.assertEqual(compta.ajuster_divisions([{"date": "2027-02-01", "ticker": "X", "montant_eur": "5"}], self.DIV)[0]["montant_eur"], .5)

    def test_dividende_rattrape_apres_la_division(self):
        """Yahoo donne 0,5 € par nouvelle part pour un détachement d'avant : le fichier garde 5 € par ancienne part."""
        prix = [{"ticker": "X", "cours_eur": "50", "cours_brut": "50"}]
        r = bot.dividendes_nouveaux({"X": {"2027-02-08": .5, "2027-02-11": .5}}, prix, [], date(2027, 2, 12), self.DIV)
        self.assertEqual([x["montant_eur"] for x in r], [5.0, .5])

    def test_division_pas_encore_annoncee(self):
        """Yahoo a déjà divisé les cours passés sans annoncer la division : le titre attend, sinon son stop vendrait à tort."""
        info = {"cours_eur": 50.0, "cloture_veille_eur": 50.0, "jour": "2027-02-09", "jour_veille": "2027-02-08"}
        histo = [{"date": "2027-02-08", "ticker": t, "cours_eur": c} for t, c in (("X", "500"), ("Y", "52"))]
        cours = {"X": dict(info), "Y": dict(info), "NEUF": dict(info)}
        bot.ecarter_cours_divises(cours, histo)
        self.assertEqual(sorted(cours), ["NEUF", "Y"])

    def test_vente_de_toute_la_ligne_malgre_l_arrondi(self):
        c = {"P": compte(0.0, {"X": 3.3333334})}
        ordres = [{"id": "v", "profil": "P", "type": "VENTE_MARCHE", "ticker": "X", "quantite": "3.333333", "montant_eur": "", "seuil_eur": "",
                   "expire_le": "", "statut": "ouvert"}]
        bot.traiter_ordres(ordres, {"X": {"cours_eur": 10.0}}, 0.5, LUNDI, c)
        self.assertEqual((ordres[0]["statut"], c["P"]["positions"]), ("execute", {}))


class Test2Circuit(test_mixte.TestCircuit):
    """Le bot entier : KO est divisée par 10 le 6 janvier, à l'ouverture."""

    def test_division_en_direct(self):
        self.jouer(date(2027, 1, 4), 2, lambda p: [])
        avant, normal = self.compte(test_mixte.J), bot.recuperer_cours
        bot.ecrire_csv(bot.ORDRES, bot.CHAMPS_ORDRES, bot.lire_csv(bot.ORDRES) + [test_mixte.propose(
            "limite", "KO", profil="2 Value", statut="ouvert", type="ACHAT_LIMITE", montant_eur="", quantite="1", seuil_eur="20", cree_le="2027-01-05",
            expire_le="2027-01-30")])

        def divise(tickers, devises):
            res = normal(tickers, devises)
            res["KO"].update(cours_eur=res["KO"]["cours_eur"] / 10, cloture_veille_eur=res["KO"]["cloture_veille_eur"] / 10, divisions={"2027-01-06": 10.0})
            return res
        n = len(bot.lire_csv(bot.EXECUTIONS))
        with mock.patch.object(bot, "recuperer_cours", divise):
            self.jouer(date(2027, 1, 6), 2, lambda p: [])
        apres = self.compte(test_mixte.J)
        self.assertGreater(float(avant["positions_eur"]), 300)
        self.assertAlmostEqual(float(apres["total_eur"]), float(avant["total_eur"]), delta=float(avant["total_eur"]) * .02)
        self.assertEqual(len(bot.lire_csv(bot.EXECUTIONS)), n)  # ni vente ni rachat
        self.assertEqual(len(bot.lire_csv(bot.DIVISIONS)), 1)
        limite = next(o for o in bot.lire_csv(bot.ORDRES) if o["id"] == "limite")
        self.assertEqual((float(limite["quantite"]), float(limite["seuil_eur"])), (10, 2))  # convertie une seule fois


# seul le nouveau test tourne ici : les autres du circuit sont déjà joués par test_mixte
for _nom in [n for n in dir(test_mixte.TestCircuit) if n.startswith("test_")]:
    setattr(Test2Circuit, _nom, None)


class Test3Stop(unittest.TestCase):
    STOP = {"perte_pct": .15, "gain_pct": .3}

    def stops(self, executions, quantite, prix):
        return [o["raison"] for o in strategies.ordres_stops("P", self.STOP, {"positions": {"X": {"quantite": quantite}}}, executions, [], {"X": prix}, date(2027, 3, 1))]

    def test_un_rachat_repart_de_zero(self):
        ex = [execution("Achat", 10, 1000, "2027-01-04"), execution("Vente", 10, 850, "2027-02-01", "bot : stop à"), execution("Achat", 15, 975, "2027-03-01")]
        self.assertEqual(self.stops(ex, 15, 65.0), [])
        self.assertEqual(len(self.stops(ex, 15, 55.0)), 1)  # 65 × 0,85 = 55,25 : le vrai stop marche toujours

    def test_une_ancienne_prise_de_benefice_est_oubliee(self):
        ex = [execution("Achat", 10, 1000, "2027-01-04"), execution("Vente", 5, 1000, "2027-01-20", "bot : prise de bénéfice"),
              execution("Vente", 5, 1000, "2027-02-01"), execution("Achat", 10, 1000, "2027-03-01")]
        self.assertEqual(len(self.stops(ex, 10, 131.0)), 1)

    def test_vente_partielle_et_poche_pea(self):
        ex = [execution("Achat", 10, 1000, "2027-01-04"), execution("Vente", 5, 600, "2027-01-20"), execution("Achat", 5, 300, "2027-02-01"),
              execution("Achat", 100, 100, "2027-02-02", enveloppe="PEA")]  # prix de revient en CTO : (500 + 300) / 10 = 80
        self.assertEqual((self.stops(ex, 10, 69.0), len(self.stops(ex, 10, 67.0))), ([], 1))


class Test4Liquidite(unittest.TestCase):
    PRIX = {"A": 100.0, "B": 100.0, "C": 50.0, "D": 50.0}

    def jouer(self, baisse, raison=None):
        c = {"P": compte(5.0, {"A": 5.0, "B": 4.0})}
        ordres = strategies.ordres_du_jour("P", {"cibles": {"C": .5, "D": .5}, "rythme": "immediat"}, c["P"], self.PRIX, LUNDI.date(), .5, 10, True)
        for o in ordres:
            o["raison"] = raison or o["raison"]
        bot.traiter_ordres(ordres, {t: {"cours_eur": p * (1 - baisse if t in "AB" else 1)} for t, p in self.PRIX.items()}, .5, LUNDI, c, set())
        return [o["statut"] for o in ordres if o["type"] == "ACHAT_MARCHE"], c["P"]

    def test_le_dernier_achat_est_reduit(self):
        for baisse in (0, .005, .02, .2):
            statuts, c = self.jouer(baisse)
            self.assertEqual(statuts, ["execute", "execute"], baisse)
            self.assertTrue(0 <= c["liquidite"] < .1, c["liquidite"])

    def test_plus_rien_a_investir_ou_ordre_d_un_agent(self):
        self.assertEqual(self.jouer(.5)[0], ["execute", "erreur_liquidite"])
        self.assertEqual(self.jouer(.02, "réveil : conviction")[0], ["execute", "erreur_liquidite"])


class Test5Classement(unittest.TestCase):
    def test_un_titre_detenu_sans_cours_fait_attendre(self):
        cfg = {"frais_pct": .5, "min_ordre_eur": 10, "ticker_reference": "REF"}
        strats, etat = {"P": {"cibles": {"B": 1.0}, "rythme": "immediat", "ecart_max": .1}}, {}
        jouer = lambda cours: bot.ordres_des_bots(strats, {"P": compte(0.0, {"A": 5.0})}, cours, LUNDI.date(), cfg, etat)
        self.assertEqual((jouer({"B": {"cours_eur": 100.0}}), etat["strategies_faites"]), ([], {"2027-02-01": []}))
        self.assertEqual([o["ticker"] for o in jouer({"B": {"cours_eur": 100.0}, "A": {"cours_eur": 100.0}})], ["A", "B"])


class Test6Couverture(unittest.TestCase):
    def test_un_titre_sans_donnees_n_est_pas_recu(self):
        liste = [f"T{i}" for i in range(100)]
        for recus, attendu in ((94, 0), (95, 95)):
            with yahoo({t: [1.0, 1.1] for t in liste[:recus]}):
                self.assertEqual(len(bot.une_seule_fois(bot.recuperer_historique)(liste)), attendu)


class Test7Cout(unittest.TestCase):
    def test_un_appel_rate_compte_dans_le_budget(self):
        rate = mock.Mock(returncode=1, stderr="", stdout=json.dumps({"type": "result", "subtype": "error_max_budget_usd", "total_cost_usd": .75, "usage": {"output_tokens": 9}}))
        ligne = {"cout_usd": .1}
        with mock.patch("reveil.subprocess.run", return_value=rate), self.assertRaisesRegex(RuntimeError, "error_max_budget_usd"):
            bot.appeler_et_compter(ligne, reveil.appeler_claude, "p", [], "m")
        self.assertEqual((ligne["cout_usd"], ligne["tokens_sortie"]), (.85, 9))

    def test_panne_sans_reponse(self):
        ligne = {}
        with mock.patch("reveil.subprocess.run", return_value=mock.Mock(returncode=1, stderr="réseau", stdout="")), self.assertRaisesRegex(RuntimeError, "réseau"):
            bot.appeler_et_compter(ligne, reveil.appeler_claude, "p", [], "m")
        self.assertEqual(ligne["cout_usd"], 0)


if __name__ == "__main__":
    unittest.main()
