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

    def test_eligibilite(self):
        self.assertTrue(fiscalite.eligible_pea("DCAM.PA"))
        self.assertTrue(fiscalite.eligible_pea("SAP.DE"))
        self.assertFalse(fiscalite.eligible_pea("4GLD.DE"))
        self.assertFalse(fiscalite.eligible_pea("QQQ"))


if __name__ == "__main__":
    unittest.main()
