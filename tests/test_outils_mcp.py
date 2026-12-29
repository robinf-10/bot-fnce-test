import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402
import outils_mcp  # noqa: E402


class TestOutilsMcp(unittest.TestCase):
    def test_protocole(self):
        r = outils_mcp.repondre({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "x"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "bourse")
        noms = [o["name"] for o in outils_mcp.repondre({"id": 2, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(noms, ["societe", "actualites", "filtre"])
        self.assertIsNone(outils_mcp.repondre({"method": "notifications/initialized"}))
        r = outils_mcp.repondre({"id": 3, "method": "tools/call", "params": {"name": "inconnu", "arguments": {}}})
        self.assertIn("Outil inconnu", r["result"]["content"][0]["text"])

    def test_mesures_partielles(self):
        """Yahoo refuse un titre : il est redemandé une fois, puis les mesures servent une heure sans nouvel appel."""
        import pandas as pd
        jours = pd.bdate_range("2026-01-01", periods=30)

        def reponse(*titres):
            return pd.concat({"Close": pd.DataFrame({t: range(10, 40) for t in titres}, index=jours, dtype=float),
                              "Dividends": pd.DataFrame({t: 0.1 for t in titres}, index=jours)}, axis=1)
        with tempfile.TemporaryDirectory() as t, mock.patch.object(outils_mcp, "DONNEES", Path(t)), mock.patch.object(outils_mcp, "PAUSE_YAHOO", 0), \
                mock.patch("yfinance.download", side_effect=[reponse("A"), reponse("B")]) as dl:
            self.assertEqual(sorted(outils_mcp.mesures_du_jour(["A", "B"])), ["A", "B"])
            self.assertEqual(outils_mcp.mesures_du_jour(["B"])["B"]["seances"], 30)
            self.assertEqual([c.args[0] for c in dl.call_args_list], [["A", "B"], ["B"]])
            f = Path(t) / "logs" / "filtre.json"
            os.utime(f, (time.time() - 3000,) * 2)
            outils_mcp.mesures_du_jour(["A"])
            self.assertGreater(time.time() - f.stat().st_mtime, 2900)  # relire ne rajeunit pas le fichier : il expire bien au bout d'une heure

    def test_filtre(self):
        lignes = {"A": {"perf_1m": -25, "perf_12m": 5, "volatilite": 30, "sous_plus_haut": 30},
                  "B": {"perf_1m": 3, "perf_12m": 40, "volatilite": 15, "sous_plus_haut": 2},
                  "C": {}}
        self.assertEqual([t for t, _ in outils_mcp.appliquer_filtre(lignes, {"sous_plus_haut_min": 20})], ["A"])
        self.assertEqual([t for t, _ in outils_mcp.appliquer_filtre(lignes, {"tri": "volatilite"})], ["B", "A"])

    def test_societe_tout_juste_cotee_visible(self):
        import pandas as pd
        m = outils_mcp.mesures(pd.Series([100.0 + j for j in range(23)]))
        self.assertEqual((m["seances"], round(m["perf_12m"])), (23, 22))
        self.assertEqual(outils_mcp.mesures(pd.Series([100.0] * 10)), {})

    def test_actualites_de_tout_le_marche(self):
        """La récolte du soir, puis la recherche : par ticker, par nom, par thème."""
        art = lambda titre: {"content": {"title": titre, "pubDate": "2026-12-22T10:00:00Z", "provider": {"displayName": "S"},
                                         "canonicalUrl": {"url": "https://exemple.test/" + titre[:3]}}}
        news = {"AAA": [art("Alpha wins a chip contract")], "BBB": [art("Beta hit by export controls")], "CCC": []}

        def lire(t):
            if t == "DDD":
                raise OSError
            return news[t]
        avant = bot.DONNEES, bot.ACTUS, outils_mcp.DONNEES
        with tempfile.TemporaryDirectory() as d:
            racine = Path(d)
            (racine / "data" / "actus").mkdir(parents=True)
            (racine / "tableau").mkdir()
            (racine / "tableau" / "carte.json").write_text(json.dumps({"titres": {t: {"n": n} for t, n in (
                ("AAA", "Alpha Corp"), ("BBB", "Beta Inc"), ("CCC", "C"), ("DDD", "D"), ("MU", "Micron"))}}))
            (racine / "data" / "actus" / "MU.md").write_text("- 2026-12-21 · S · Micron and export controls <https://x.test>\n- Volume <b>\n")
            bot.DONNEES, bot.ACTUS, outils_mcp.DONNEES = racine, racine / "data" / "actus", racine
            try:
                bot.ecrire_actus_marche({"MU"}, datetime(2026, 12, 22, 22, tzinfo=timezone.utc), lire)
                self.assertEqual(set(json.loads((bot.ACTUS / "_tous.json").read_text())), {"AAA", "BBB"})
                self.assertEqual(outils_mcp.actualites("export controls").count("\n- "), 2)
                self.assertIn("Alpha wins", outils_mcp.actualites("aaa"))
                self.assertIn("Beta hit", outils_mcp.actualites("Beta"))
                self.assertIn("Aucun titre", outils_mcp.actualites("tariffs"))
                self.assertEqual(outils_mcp.actualites("by").count("\n- "), 1)  # deux lettres : le mot entier (« AI »)
                self.assertIn("Aucun titre", outils_mcp.actualites("hi"))  # pas un morceau de « chip »
                bot.ecrire_actus_marche(set(), datetime(2026, 12, 22, 22, tzinfo=timezone.utc), lambda t: 1 / 0)
                self.assertTrue((bot.ACTUS / "_tous.json").exists())  # Yahoo en panne : on garde la veille
            finally:
                bot.DONNEES, bot.ACTUS, outils_mcp.DONNEES = avant

    def test_tickers_des_strategies(self):
        x = {"5 Momentum": {"univers": ["SPY", "QQQ"], "socle": {"DCAM.PA": 0.2}},
             "ecuries": {"2 Value": {"base": {"cibles": {"VTV": 1.0}}}}}
        self.assertEqual(sorted(outils_mcp._tickers_json(x)), ["DCAM.PA", "QQQ", "SPY", "VTV"])


if __name__ == "__main__":
    unittest.main()
