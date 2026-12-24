import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dossiers  # noqa: E402
import outils_mcp  # noqa: E402


def fait(fin, val, depot, debut=None, forme="10-K"):
    return {"end": fin, "val": val, "filed": depot, "form": forme, **({"start": debut} if debut else {})}


FAITS = {"facts": {"us-gaap": {
    "SalesRevenueNet": {"units": {"USD": [fait("2023-12-31", 80e9, "2024-02-01", "2023-01-01")]}},
    "Revenues": {"units": {"USD": [
        fait("2024-12-31", 100e9, "2025-02-01", "2024-01-01"),
        fait("2024-12-31", 98e9, "2026-02-01", "2024-01-01"),  # corrigé un an plus tard
        fait("2024-12-31", 25e9, "2025-02-01", "2024-10-01"),  # un trimestre
        fait("2025-12-31", 110e9, "2026-02-01", "2025-01-01"),
        fait("2026-06-30", 55e9, "2026-08-01", "2025-07-01", "10-Q")]}},
    "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
        fait("2024-12-31", 100e6, "2025-02-01", "2024-01-01"),
        fait("2024-12-31", 1000e6, "2026-02-01", "2024-01-01"),  # recompté après une division par 10
        fait("2025-12-31", 950e6, "2026-02-01", "2025-01-01")]}},
    "StockholdersEquity": {"units": {"USD": [fait("2025-12-31", 40e9, "2026-02-01"), fait("2025-09-30", 1, "2026-02-01")]}}}}}


class TestComptes(unittest.TestCase):
    def test_exercices_et_date_de_depot(self):
        a = dossiers.comptes_annuels(FAITS)
        self.assertEqual([(x["fin"], x["depot"], x["ventes"]) for x in a], [
            ("2023-12-31", "2024-02-01", 80e9), ("2024-12-31", "2025-02-01", 98e9), ("2025-12-31", "2026-02-01", 110e9)])
        self.assertEqual(a[-1]["fonds_propres"], 40e9)

    def test_nombre_d_actions_apres_une_division(self):
        self.assertIn("Nombre d'actions en un an : -5.0 %", "\n".join(dossiers.section_comptes(FAITS)))
        self.assertNotIn("Nombre d'actions", "\n".join(dossiers.section_comptes(FAITS, au=date(2025, 6, 1))))

    def test_rien_de_futur(self):
        a = dossiers.comptes_annuels(FAITS, au=date(2025, 6, 1))
        self.assertEqual([(x["fin"], x["ventes"]) for x in a], [("2023-12-31", 80e9), ("2024-12-31", 100e9)])

    def test_petites_ventes_pas_arrondies_a_zero(self):
        faits = json.loads(json.dumps(FAITS).replace("110000000000.0", "694980"))
        self.assertIn("| 0.0007 |", "\n".join(dossiers.section_comptes(faits)))

    def test_sans_comptes(self):
        self.assertIn("Pas de comptes SEC", "\n".join(dossiers.section_comptes(None)))


class TestFrequence(unittest.TestCase):
    def test_hausse_reguliere(self):
        c = [1.001 ** i for i in range(2520)]
        f = dossiers.frequence(c)
        self.assertEqual(f["etat"], (True, 0))
        self.assertTrue(all(abs(x - (1.001 ** 63 - 1)) < 1e-9 for x in f["cas"]))
        self.assertLessEqual(len(f["cas"]), (2520 - 251) // 63 + 1)  # cas espacés de 3 mois
        self.assertIn("100 % des fois", "\n".join(dossiers.section_cours(c)))

    def test_trop_court(self):
        self.assertIsNone(dossiers.frequence([1.0] * 300))
        self.assertEqual(dossiers.section_cours([1.0] * 10), [])


class TestLimite(unittest.TestCase):
    def test_nombre_d_appels(self):
        appel = {"id": 1, "method": "tools/call", "params": {"name": "inconnu", "arguments": {}}}
        outils_mcp._appels = outils_mcp.APPELS_MAX - 1
        try:
            self.assertFalse(outils_mcp.repondre(appel)["result"]["isError"])
            self.assertTrue(outils_mcp.repondre(appel)["result"]["isError"])
        finally:
            outils_mcp._appels = 0


if __name__ == "__main__":
    unittest.main()
