import sys
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fiscalite  # noqa: E402


def sim_simple():
    """1 000 € versés, 10 titres achetés à 100, vendus à 150 la 2e année ; valeur constante ensuite."""
    dates = [date(2020, 1, 2), date(2021, 6, 1), date(2026, 1, 2)]
    ex = [{"date_heure": "2020-01-02", "ticker": "A", "operation": "Achat", "quantite": 10, "cours_eur": 100,
           "frais_eur": 0},
          {"date_heure": "2021-06-01", "ticker": "A", "operation": "Vente", "quantite": 10, "cours_eur": 150,
           "frais_eur": 0}]
    return {"dates": dates, "valeurs": [1000, 1500, 1500], "flux": [1000, 0, 0], "executions": ex}


class TestFiscalite(unittest.TestCase):
    def setUp(self):
        self.cours = pd.DataFrame({"A": [100, 150, 150]}, index=pd.to_datetime(["2020-01-02", "2021-06-01",
                                                                                 "2026-01-02"]))

    def test_cto_impose_la_plus_value_a_la_vente(self):
        r = fiscalite.net_apres_impots(sim_simple(), self.cours, None, "cto")
        self.assertAlmostEqual(r["impots_payes"], 0.314 * 500, places=2)
        self.assertAlmostEqual(r["net"], 1500 - 0.314 * 500, places=2)  # valeur constante : pas de croissance perdue

    def test_pea_apres_5_ans_prelevements_sociaux_seulement(self):
        r = fiscalite.net_apres_impots(sim_simple(), self.cours, None, "pea")
        self.assertAlmostEqual(r["net"], 1500 - 0.186 * 500, places=2)
        self.assertGreater(r["net"], fiscalite.net_apres_impots(sim_simple(), self.cours, None, "cto")["net"])

    def test_perte_reportee(self):
        s = sim_simple()
        s["executions"] = [
            {"date_heure": "2020-01-02", "ticker": "A", "operation": "Achat", "quantite": 10, "cours_eur": 100},
            {"date_heure": "2020-06-01", "ticker": "A", "operation": "Vente", "quantite": 10, "cours_eur": 80},
            {"date_heure": "2021-01-04", "ticker": "A", "operation": "Achat", "quantite": 10, "cours_eur": 80},
            {"date_heure": "2021-06-01", "ticker": "A", "operation": "Vente", "quantite": 10, "cours_eur": 150}]
        r = fiscalite.net_apres_impots(s, self.cours, None, "cto")
        self.assertAlmostEqual(r["impots_payes"], 0.314 * (700 - 200), places=2)  # la perte de 200 € s'impute

    def test_argent_des_impots_taxe_une_seule_fois(self):
        """Doubler, vendre, payer, doubler, vendre : le net est celui d'un compte qui paie vraiment en route."""
        dates = [date(2020, 1, 2), date(2020, 6, 1), date(2021, 9, 15), date(2022, 6, 1), date(2024, 1, 2)]
        o = lambda d, op, q, c: {"date_heure": d, "ticker": "A", "operation": op, "quantite": q, "cours_eur": c}
        s = {"dates": dates, "valeurs": [1000, 2000, 2000, 4000, 4000], "flux": [1000, 0, 0, 0, 0],
             "executions": [o("2020-01-02", "Achat", 10, 100), o("2020-06-01", "Vente", 10, 200),
                            o("2021-09-15", "Achat", 10, 200), o("2022-06-01", "Vente", 10, 400)]}
        r = fiscalite.net_apres_impots(s, self.cours, None, "cto")
        apres_1 = 2000 - 0.314 * 1000  # payé le 15/09/2021, le reste double
        self.assertAlmostEqual(r["impots_payes"], 0.314 * 1000 + 0.314 * apres_1, places=2)
        self.assertAlmostEqual(r["net"], 2 * apres_1 - 0.314 * apres_1, places=2)

    def test_eligibilite(self):
        self.assertTrue(fiscalite.eligible_pea("DCAM.PA"))
        self.assertTrue(fiscalite.eligible_pea("SAP.DE"))
        self.assertFalse(fiscalite.eligible_pea("4GLD.DE"))
        self.assertFalse(fiscalite.eligible_pea("QQQ"))


class TestTarif(unittest.TestCase):
    T = fiscalite.TARIF

    def test_un_euro_en_compte_titres_un_demi_pourcent_au_plus_en_pea(self):
        self.assertEqual([fiscalite.cout_ordre(m, self.T) for m in (100, 5000, 0.4)], [1, 1, 0.4])  # jamais plus que l'ordre
        self.assertEqual([fiscalite.cout_ordre(m, self.T, "PEA") for m in (50, 200, 5000)], [0.25, 1, 1])
        self.assertAlmostEqual(fiscalite.cout_ordre(100, self.T, taxe=0.4), 1.4)
        self.assertEqual(fiscalite.cout_ordre(100, 0.5), 0.5)  # un nombre : tout en %, comme les essais déjà publiés

    def test_l_achat_possible_depense_tout_le_budget(self):
        for tarif in (self.T, self.T._replace(en_plus_pct=0.1), 0.5):
            for env in ("CTO", "PEA"):
                for budget in (50, 201, 1000):
                    m = fiscalite.achat_possible(budget, tarif, env, 0.4)
                    self.assertAlmostEqual(m + fiscalite.cout_ordre(m, tarif, env, 0.4), budget)
        self.assertEqual(fiscalite.achat_possible(0.5, self.T), 0)

    def test_une_crypto_paie_1_49_pourcent_avec_un_minimum(self):
        cout = lambda m, t=self.T: fiscalite.cout_ordre(m, t, ticker="BTC-EUR")  # noqa: E731
        self.assertEqual([cout(m) for m in (50, 120, 180)], [1.99, 2.49, 2.99])
        self.assertAlmostEqual(cout(1000), 14.9)
        self.assertEqual(cout(1000, 0.5), 5)  # les essais déjà publiés gardent leur modèle
        for budget in (100, 101, 150.5, 201, 5000):
            m = fiscalite.achat_possible(budget, self.T, ticker="BTC-EUR")
            self.assertLessEqual(m + cout(m), budget + 1e-9)
            self.assertGreater(m + cout(m), budget * 0.99)

    def test_change_un_pourcent_au_dela_de_mille_euros_par_mois(self):
        self.assertEqual([fiscalite.frais_change(m, deja, self.T) for m, deja in ((1000, 0), (1500, 0), (300, 900), (300, 2000))], [0, 5, 2, 3])
        self.assertEqual(fiscalite.frais_change(5000, 0, 0.5), 0)
        self.assertEqual([fiscalite.en_dollars(t) for t in ("AAPL", "BRK-B", "MC.PA", "BTC-EUR", "")], [True, True, False, False, False])


if __name__ == "__main__":
    unittest.main()
