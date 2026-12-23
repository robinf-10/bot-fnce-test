import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
import bot  # noqa: E402
import conseiller  # noqa: E402

SOIR = datetime(2027, 2, 10, 22, 35, tzinfo=ZoneInfo("Europe/Paris"))
JOUR = SOIR.date()


def achat(ident="a1", profil="2 Value", ticker="KO", quand="2027-02-10T15:40:00+01:00", operation="Achat"):
    return {"date_heure": quand, "ordre_id": ident, "profil": profil, "operation": operation, "ticker": ticker, "montant_eur": "100", "raison": "peu chère"}


def note(ident, valeur, profil="2 Value"):
    return {"date": "2027-01-05", "ordre_id": ident, "profil": profil, "operation": "Achat", "ticker": "KO", "note_30j": valeur}


def avis(ident="a1", p=55):
    return {"ordre_id": ident, "proba_30j": p, "proba_90j": 52, "proba_365j": 50, "raison": "dette faible"}


class TestConseiller(unittest.TestCase):
    def test_a_juger(self):
        execs = [achat(), achat("a2", "2 Value (jumeau)"), achat("a3", operation="Vente"), achat("a4", quand="2027-02-09T15:00:00+01:00"),
                 achat("a5"), achat("a6", ticker="DCAM.PA")]
        self.assertEqual([e["ordre_id"] for e in conseiller.a_juger(execs, [{"ordre_id": "a5"}], ["2 Value"], JOUR, "DCAM.PA")], ["a1"])

    def test_faiblesse_prouvee(self):
        notes = [note("v1", -3), note("v2", -1), note("v3", -0.5), note("v4", 2), note("v5", ""), note("c1", -9, "3 Croissance")]
        f = lambda *ids: conseiller.faiblesses({"points_faibles": [{"profil": "2 Value", "faiblesse": "dette ignorée", "ordre_ids": list(ids)}]}, notes, JOUR)  # noqa: E731
        self.assertEqual(f("v1", "v2", "v3", "v4")[0]["ordre_ids"], ["v1", "v2", "v3"])
        for ids in (("v1", "v2", "v2"), ("v1", "v2", "v4"), ("v1", "v2", "v5"), ("v1", "v2", "c1"), ("v1", "v2", "invente")):
            self.assertEqual(f(*ids), [])

    def test_lignes(self):
        r = conseiller.lignes({"avis": [avis(), avis(p=90), avis("invente")]}, [achat()], {"KO": 60.0}, "q", "m")
        self.assertEqual([(x["ordre_id"], x["proba_30j"], x["cours_eur"]) for x in r], [("a1", 55, 60.0)])

    def soir(self, appeler, **cfg):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            noms = {"EXECUTIONS": "e.csv", "NOTES": "n.csv", "PRIX": "p.csv", "CONSEILS": "c.csv", "REVEILS": "r.csv", "REFLEXIONS": "x.jsonl", "FAIBLES": "f.json", "ACTUS": "actus"}
            with mock.patch.multiple(bot, **{k: d / v for k, v in noms.items()}), mock.patch.object(bot, "liste_large", return_value={"2 Value": ["KO"]}), \
                    mock.patch.object(bot.reveil, "fiche", return_value="doctrine"), mock.patch("builtins.print"):
                bot.ajouter_csv(bot.EXECUTIONS, bot.CHAMPS_EXECUTIONS, [achat()])
                bot.ecrire_csv(bot.PRIX, bot.CHAMPS_PRIX, [{"ticker": "KO", "cours_eur": 60}])
                c = bot.CONFIG_DEFAUT | {"profils": ["2 Value"], "conseiller_depuis": "2027-01-04"} | cfg
                return bot.faire_conseil(c, SOIR, False, appeler), bot.lire_csv(bot.CONSEILS), bot.lire_csv(bot.REVEILS), bot.faire_conseil(c, SOIR, False, appeler)

    def test_soir(self):
        appeler = mock.Mock(return_value={"structured_output": {"avis": [avis()], "points_faibles": []}, "total_cost_usd": 0.05, "modelUsage": {"m": {}}})
        ligne, conseils, reveils, encore = self.soir(appeler)
        self.assertEqual((ligne["decision"], len(conseils), reveils[0]["cout_usd"], encore), ("avis", 1, "0.05", None))
        self.assertIn("clôture du soir 60.00", appeler.call_args.args[0])

    def test_sans_appel_et_panne(self):
        appeler = mock.Mock(side_effect=RuntimeError("quota"))
        self.assertIsNone(self.soir(appeler, conseiller_depuis="")[0])
        self.assertIsNone(self.soir(appeler, conseiller_depuis="2027-03-01")[0])
        appeler.assert_not_called()
        with mock.patch("sys.stderr"):
            ligne, conseils, _, _ = self.soir(appeler)
        self.assertEqual((ligne["decision"], conseils), ("erreur", []))


if __name__ == "__main__":
    unittest.main()
