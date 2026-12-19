import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import outils_mcp  # noqa: E402


class TestOutilsMcp(unittest.TestCase):
    def test_protocole(self):
        r = outils_mcp.repondre({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "x"}})
        self.assertEqual(r["result"]["serverInfo"]["name"], "bourse")
        noms = [o["name"] for o in outils_mcp.repondre({"id": 2, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(noms, ["societe", "filtre"])
        self.assertIsNone(outils_mcp.repondre({"method": "notifications/initialized"}))
        r = outils_mcp.repondre({"id": 3, "method": "tools/call", "params": {"name": "inconnu", "arguments": {}}})
        self.assertIn("Outil inconnu", r["result"]["content"][0]["text"])

    def test_filtre(self):
        lignes = {"A": {"perf_1m": -25, "perf_12m": 5, "volatilite": 30, "sous_plus_haut": 30},
                  "B": {"perf_1m": 3, "perf_12m": 40, "volatilite": 15, "sous_plus_haut": 2},
                  "C": {}}
        self.assertEqual([t for t, _ in outils_mcp.appliquer_filtre(lignes, {"sous_plus_haut_min": 20})], ["A"])
        self.assertEqual([t for t, _ in outils_mcp.appliquer_filtre(lignes, {"tri": "volatilite"})], ["B", "A"])

    def test_tickers_des_strategies(self):
        x = {"5 Momentum": {"univers": ["SPY", "QQQ"], "socle": {"DCAM.PA": 0.2}},
             "ecuries": {"2 Value": {"base": {"cibles": {"VTV": 1.0}}}}}
        self.assertEqual(sorted(outils_mcp._tickers_json(x)), ["DCAM.PA", "QQQ", "SPY", "VTV"])


if __name__ == "__main__":
    unittest.main()
