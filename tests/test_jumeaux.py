import json
import shutil
import sys
import tempfile
import unittest
from datetime import date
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


if __name__ == "__main__":
    unittest.main()
