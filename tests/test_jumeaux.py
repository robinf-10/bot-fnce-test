import json
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402


class TestJumeaux(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "ecuries.json").write_text(json.dumps({
            "_lisez_moi": "x",
            "1 Passif": {"base": "strategies.json"},
            "2 Value": {"base": {"univers": ["JPM", "XOM", "KO"], "garder": 2, "rythme": "immediat",
                                 "score": "decote", "hypotheses": "texte"}},
            "5 Momentum": {"base": {"univers": ["SPY", "QQQ"], "garder": 1, "rythme": "immediat"}}}))
        self.patch = mock.patch.object(bot, "DONNEES", self.tmp)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp)

    def test_un_jumeau_par_profil_pilote_par_un_agent(self):
        strats = {"5 Momentum": {"univers": ["SPY", "QQQ"], "garder": 1, "rythme": "immediat"}}
        j = bot.jumeaux(strats, ["1 Passif", "2 Value", "5 Momentum"])
        self.assertEqual(list(j), ["2 Value (jumeau)"])  # Momentum est déjà un bot ; Passif renvoie au direct
        self.assertNotIn("hypotheses", j["2 Value (jumeau)"])

    def test_rien_avant_le_depart(self):
        self.assertEqual(bot.jumeaux({}, ["2 Value"], date(2026, 12, 18), "2026-12-21"), {})
        self.assertEqual(list(bot.jumeaux({}, ["2 Value"], date(2026, 12, 21), "2026-12-21")), ["2 Value (jumeau)"])


class TestDepart(unittest.TestCase):
    CFG = {"mesure_depuis": "2026-12-21", "heure_demarrage": "19:00"}

    def file(self, etat, quand):
        return bot.file_du_jour(etat, datetime.fromisoformat(quand), self.CFG, ["2 Value", "3 Croissance"])

    def test_une_seule_fois_a_partir_de_19h(self):
        etat = {}
        self.assertEqual(self.file(etat, "2026-12-20T23:00:00"), {})
        self.assertEqual(self.file(etat, "2026-12-21T18:59:00"), {})
        self.assertEqual(self.file(etat, "2026-12-21T19:00:00"),
                         {"2 Value": [bot.DEMARRAGE], "3 Croissance": [bot.DEMARRAGE]})
        self.assertEqual(len(self.file(etat, "2026-12-21T19:15:00")["2 Value"]), 1)

    def test_depart_manque_rattrape_le_lendemain(self):
        self.assertEqual(list(self.file({}, "2026-12-22T00:10:00")), ["2 Value", "3 Croissance"])

    def test_agent_pas_encore_reveille_reporte(self):
        etat = {}
        f = self.file(etat, "2026-12-21T23:50:00")
        f.pop("2 Value")  # réveillé ; Croissance attend encore, avec une alerte du jour
        f["3 Croissance"].append("Alerte")
        self.assertEqual(self.file(etat, "2026-12-22T00:05:00"), {"3 Croissance": [bot.DEMARRAGE]})


if __name__ == "__main__":
    unittest.main()
