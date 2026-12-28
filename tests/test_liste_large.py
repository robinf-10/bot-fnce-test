"""L'ouverture à toutes les actions : même liste et même jour pour l'agent, son jumeau et son mixte ; rien ne fausse la mesure."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402
import outils_mcp  # noqa: E402
import reveil  # noqa: E402

LARGE = [f"T{i}" for i in range(60)]
BASE = {"socle": {"ETF": 0.4}, "univers": ["T0", "T1"], "garder": 2, "score": "momentum", "fenetres_mois": [6, 12],
        "plafond_ligne": 0.3, "mois_entre_classements": 12, "rythme": "immediat"}
CFG = {"frais_pct": 0.5, "min_ordre_eur": 10, "ticker_reference": "REF", "minutes_entre_commits_prix": 60}


def compte(**positions):
    return {"liquidite": 1000.0, "positions": positions, "pea": {"liquidite": 0.0, "positions": {}}}


def cote(prix, jour="2027-01-04"):
    return {"cours_eur": prix, "devise": "USD", "cours_brut": prix, "cloture_veille_eur": prix, "jour": jour, "jour_veille": "2026-12-31"}


class TestListeLarge(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "ecuries.json").write_text(json.dumps({"2 Value": {"base": BASE}, "6 Small": {"base": BASE}}))
        (self.tmp / "univers_direct.json").write_text(json.dumps({"depuis": "2027-01-01", "titres": {"2 Value": LARGE}}))
        for m in (bot, outils_mcp):
            p = mock.patch.object(m, "DONNEES", self.tmp)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_meme_jour_et_meme_liste_pour_l_agent_et_l_algo(self):
        for jour, attendu in ((date(2026, 12, 31), ["T0", "T1"]), (date(2027, 1, 1), LARGE)):
            j = bot.jumeaux({}, ["2 Value", "6 Small"], jour)
            self.assertEqual(j["2 Value (jumeau)"]["univers"], attendu)
            self.assertEqual(j["6 Small (jumeau)"]["univers"], ["T0", "T1"])  # profil sans liste large : rien ne change
            agent = set(bot.univers_du_profil("2 Value", {"profil_candidats": ""})) | set(bot.liste_large(jour).get("2 Value", []))
            self.assertEqual(agent - {"ETF"}, set(attendu))
        with mock.patch.dict(os.environ, {"BOT_PROFIL": "2 Value"}):
            self.assertEqual(outils_mcp.titres_du_profil(), LARGE)

    def test_etf_reconnus(self):
        self.assertEqual(bot.etf_connus(), {"ETF"})

    def test_petites_societes_pour_l_agent_seul(self):
        (self.tmp / "univers_direct.json").write_text(json.dumps({"depuis": "2027-01-04", "titres": {"2 Value": LARGE},
                                                                  "agent_seul": {"6 Small": ["P1", "P2"]}}))
        jour = date(2027, 1, 4)
        self.assertEqual(bot.liste_large(jour, agent=True)["6 Small"], ["P1", "P2"])
        self.assertEqual(bot.liste_large(date(2027, 1, 3), agent=True), {})
        self.assertNotIn("6 Small", bot.liste_large())  # pas de cours chaque heure pour elles
        self.assertEqual(bot.jumeaux({}, ["6 Small"], jour)["6 Small (jumeau)"]["univers"], ["T0", "T1"])  # l'algo garde ses ETF
        with mock.patch.dict(os.environ, {"BOT_PROFIL": "6 Small"}):
            self.assertEqual(outils_mcp.titres_du_profil(), ["P1", "P2"])
        prompt, autorises = reveil.construire_prompt("6 Small", ["Départ"], {**compte(), "impots": 0}, {}, [], {}, [],
                                                     {"outils": True, "agent_seul": True}, datetime(2027, 1, 4, 10), ["ETF"], ["P1", "P2"])
        self.assertEqual(set(autorises), {"ETF", "P1", "P2"})
        self.assertIn("SmallCap 600", prompt)
        self.assertNotIn("exactement la même liste", prompt)

    def test_l_agent_peut_acheter_sans_voir_les_500_titres(self):
        c = {**compte(), "impots": 0}
        prompt, autorises = reveil.construire_prompt("2 Value", ["Versement"], c, {}, [], {"T7": 5.0}, [], {"outils": True},
                                                     datetime(2027, 1, 1, 10), ["ETF"], LARGE)
        self.assertEqual(set(autorises), {"ETF", *LARGE})
        self.assertNotIn("T7", prompt)
        self.assertIn("60 actions de ta liste", prompt)

    def test_le_jumeau_et_le_mixte_choisissent_pareil_en_un_telechargement(self):
        appels = []

        def historique(ts):
            appels.append(len(ts))
            return {t: [1.0] * 253 + [1.0 + (LARGE.index(t) if t in LARGE else 0)] for t in ts}
        noms = ["2 Value (jumeau)", "2 Value (mixte)"]
        cours, etat = {"ETF": cote(10), "REF": cote(1)}, {}
        ordres = bot.ordres_des_bots({n: dict(BASE, univers=LARGE) for n in noms}, {n: compte() for n in noms}, cours,
                                     date(2027, 1, 4), CFG, etat, historique, (), lambda ts: {},
                                     lambda ts, d: {t: cote(2) for t in ts})
        choix = [sorted(o["ticker"] for o in ordres if o["profil"] == n) for n in noms]
        self.assertEqual(choix, [["ETF", "T58", "T59"]] * 2)
        self.assertEqual(appels, [61])
        self.assertIn("T59", cours)  # l'ordre peut passer dès ce passage

    def test_liste_recue_a_moitie_pas_de_classement(self):
        etat = {}
        ordres = bot.ordres_des_bots({"A": dict(BASE, univers=LARGE)}, {"A": compte()}, {"ETF": cote(1), "REF": cote(1)}, date(2027, 1, 4),
                                     CFG, etat, lambda ts: {t: [1.0] * 254 for t in ts[:30]}, (), lambda ts: {}, lambda ts, d: {})
        self.assertEqual((ordres, etat["strategies_faites"]["2027-01-04"]), ([], []))  # réessayé au passage suivant

    def test_societe_rachetee_ne_bloque_pas_l_algo(self):
        histo, vus = [{"date": "2027-03-01", "ticker": "T1", "cours_eur": "50"}], {}
        for j, attendu in ((2, None), (6, None), (7, 50.0), (9, 50.0)):
            cours = {"ETF": cote(1)}
            bot.completer_disparus(cours, {"T1", "ETF"}, histo, vus, date(2027, 3, j))
            self.assertEqual(cours.get("T1", {}).get("cours_eur"), attendu)
        bot.completer_disparus({"T1": cote(51), "ETF": cote(1)}, {"T1", "ETF"}, histo, vus, date(2027, 3, 10))
        self.assertEqual(vus, {})  # le cours est revenu

    def test_versement_du_mois_reveille_chaque_agent_une_fois(self):
        v = [{"date": "2026-12-21"}, {"date": "2027-01-01"}, {"date": "2027-02-01"}]
        cfg, agents, etat = {"mesure_depuis": ""}, ["2 Value", "3 Croissance"], {}
        lire = lambda quand: bot.file_du_jour(etat, datetime.fromisoformat(quand), cfg, agents, v)
        self.assertEqual(lire("2026-12-31T10:00:00"), {})
        f = lire("2027-01-01T00:10:00")
        self.assertEqual(sorted(f), agents)
        f.pop("2 Value")
        f["3 Croissance"].append("Alerte")
        self.assertEqual(len(lire("2027-01-01T12:00:00")["3 Croissance"]), 2)
        self.assertEqual([len(e) for e in lire("2027-01-02T00:10:00").values()], [1])  # reporté, sans l'alerte d'hier
        self.assertEqual(sorted(lire("2027-02-01T00:10:00")), agents)

    def test_budget_atteint_le_versement_attend(self):
        cfg = {**bot.CONFIG_DEFAUT, "reveils_econome_semaine": ""}
        v, midi = f"{reveil.VERSEMENT} du 2027-02-01", datetime(2027, 2, 1, 12).astimezone()
        file, reveilles = {"2 Value": [v], "3 Croissance": [v, "Alerte"]}, []
        with mock.patch.dict(os.environ, {"BOT_REVEIL_SYNCHRONE": "1"}), mock.patch.object(bot, "A_REVEILLER", reveilles), \
                mock.patch.object(bot, "reveil_en_cours", lambda: False), mock.patch.object(bot, "depense_du_jour", lambda j: 4.0):
            for _ in range(2):
                bot.lancer_reveil(file, {}, midi, cfg)
            self.assertEqual((reveilles, file), ([("3 Croissance", ["Alerte"])], {"2 Value": [v], "3 Croissance": [v]}))
            with mock.patch.object(bot, "depense_du_jour", lambda j: 0.0):
                bot.lancer_reveil(file, {}, midi, cfg)
        self.assertEqual((reveilles[-1], file), (("2 Value", [v]), {"3 Croissance": [v]}))

    def test_releve_large_a_part_et_sans_risque(self):
        midi, etat = datetime(2027, 1, 4, 12).astimezone(), {}
        with mock.patch.object(bot, "PRIX_MARCHE", self.tmp / "m.csv"):
            bot.relever_marche({"T0"}, etat, midi, CFG, lambda *a: 1 / 0)  # Yahoo en panne : le passage continue
            self.assertFalse(bot.PRIX_MARCHE.exists())
            bot.relever_marche({"T0"}, etat, midi, CFG, lambda *a: self.fail("une fois par heure"))
            bot.relever_marche({"T0"}, {}, midi, CFG, lambda ts, d: {t: cote(2) for t in ts})
            self.assertEqual(len(bot.lire_csv(bot.PRIX_MARCHE)), 59)


if __name__ == "__main__":
    unittest.main()
