import json
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
import bot  # noqa: E402
import mixte  # noqa: E402
import reveil  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
M, J = "2 Value (mixte)", "2 Value (jumeau)"
MAINTENANT = datetime(2027, 1, 4, 9, 45, tzinfo=PARIS)
COURS = {"VTV": 200.0, "KO": 50.0}


def propose(ident="a1", ticker="KO", **kw):
    return {"id": ident, "cree_le": "2027-01-04", "profil": M, "type": "ACHAT_MARCHE", "ticker": ticker, "quantite": "",
            "montant_eur": 100, "seuil_eur": "", "expire_le": "2027-01-04", "statut": "propose", "raison": "bot : x", **kw}


def avis(ident="a1", choix="bloque", **kw):
    return {"ordre_id": ident, "avis": choix, "part_gardee_pct": None, "motif": "mauvaise_nouvelle", "fait": "enquête ouverte",
            "date_fait": "2027-01-03", "source": "https://sec.gov/x", "explication": "risque", **kw}


class TestAvis(unittest.TestCase):
    def appliquer(self, *a, ordres=None):
        ordres = ordres or [propose()]
        j, f = mixte.appliquer({"avis": list(a)}, M, ordres, COURS, MAINTENANT, 10)
        return ordres, j, f

    def test_confirme(self):
        o, j, f = self.appliquer(avis(choix="confirme"))
        self.assertEqual((o[0]["statut"], o[0]["montant_eur"], f, j[0]["avis"]), ("ouvert", 100, [], "confirme"))

    def test_bloque_puis_reduit(self):
        o, j, f = self.appliquer(avis())
        self.assertEqual((o[0]["statut"], f[0]["statut"], f[0]["montant_eur"], f[0]["expire_le"]),
                         ("bloque", "freine", 100, "2027-02-03"))
        o, j, f = self.appliquer(avis(choix="reduit", part_gardee_pct=40))
        self.assertEqual((o[0]["statut"], o[0]["montant_eur"], f[0]["montant_eur"], j[0]["montant_eur"]), ("ouvert", 40, 60, 100))

    def test_reduction_trop_petite_pour_etre_passee(self):
        o, j, f = self.appliquer(avis(choix="reduit", part_gardee_pct=5))
        self.assertEqual((o[0]["statut"], f[0]["montant_eur"], j[0]["part_gardee_pct"]), ("bloque", 100, 0))

    def test_l_agent_sait_qu_un_reste_trop_petit_est_retenu(self):
        t = mixte.construire_prompt(M, [propose()], {"liquidite": 0, "positions": {}}, {}, COURS, {}, MAINTENANT, 100)
        self.assertIn("Un ordre réduit à moins de 100 € est trop petit pour partir : il est retenu en entier, 30 jours.", t)

    def test_vente_en_quantite(self):
        o, j, f = self.appliquer(avis(choix="reporte"), ordres=[propose(type="VENTE_MARCHE", montant_eur="", quantite=3)])
        self.assertEqual((f[0]["quantite"], f[0]["expire_le"], j[0]["montant_eur"]), (3, "2027-01-11", 150))

    def test_frein_sans_preuve_refuse(self):
        for manque in ({"motif": "aucun"}, {"fait": " "}, {"source": ""}, {"date_fait": None}, {"date_fait": "2026-10-01"},
                       {"choix": "reduit"}):
            o, j, f = self.appliquer(avis(**manque))
            self.assertEqual((o[0]["statut"], o[0]["montant_eur"], f, j[0]["avis"]), ("ouvert", 100, [], "confirme"), manque)

    def test_silence_ou_ordre_inconnu(self):
        o, j, f = self.appliquer(avis("inventé"))
        self.assertEqual((o[0]["statut"], j[0]["avis"], f), ("ouvert", "sans_avis", []))

    def test_titre_freine_pas_repropose(self):
        o, _, f = self.appliquer(avis())
        demain = [propose("b1", statut="ouvert"), propose("b2", "VTV", statut="ouvert"),
                  propose("b3", statut="ouvert", type="VENTE_MARCHE"), propose("b4", statut="ouvert", enveloppe="PEA")]
        r = mixte.proposer(demain, o + f, date(2027, 1, 5))
        self.assertEqual([(x["id"], x["statut"]) for x in r], [("b2", "propose"), ("b3", "propose"), ("b4", "ouvert")])
        self.assertEqual(len(mixte.proposer(demain, o + f, date(2027, 2, 4))), 4)  # le frein a pris fin


class TestCircuit(unittest.TestCase):
    """Le bot entier, avec une horloge et des cours simulés, du rodage au premier mois du mixte."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        d = self.tmp / "data"
        d.mkdir()
        (d / "versements.csv").write_text("date,montant_eur\n2026-12-18,400\n2027-01-01,500\n")
        (self.tmp / "config.json").write_text(json.dumps({
            "profils": ["2 Value"], "mesure_depuis": "2026-12-21", "mixte_depuis": "2027-01-01", "heure_bilan": "23:59",
            "part_pea_pct": {"2 Value": 25}, "reveils_econome_semaine": ""}))
        (self.tmp / "ecuries.json").write_text(json.dumps({"2 Value": {"base": {
            "cibles": {"VTV": 0.6, "KO": 0.4}, "rythme": "immediat", "ecart_max": 0.05}}}))
        chemins = {k: d / v.name for k, v in vars(bot).items() if isinstance(v, Path) and v.parent == bot.DATA}
        self.quand = None
        test = self

        class Horloge(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.quand

        def cours(tickers, devises):
            px = {"VTV": 200.0, "KO": 50.0 + (self.quand.date() - date(2026, 12, 21)).days, "DCAM.PA": 6.0}
            return {t: {"cours_eur": px[t], "devise": "EUR", "cours_brut": px[t], "cloture_veille_eur": px[t],
                        "jour": self.quand.date().isoformat(), "jour_veille": ""} for t in tickers}

        self.patchs = [mock.patch.multiple(bot, DATA=d, DONNEES=self.tmp, CONFIG=self.tmp / "config.json",
                                           STRATEGIES=self.tmp / "strategies.json", AGENTS=self.tmp / "agents",
                                           datetime=Horloge, recuperer_cours=cours, **chemins),
                       mock.patch.dict("os.environ", {"BOT_REVEIL_SYNCHRONE": "1"})]
        for p in self.patchs:
            p.start()
        bot.A_REVEILLER.clear()

    def tearDown(self):
        for p in self.patchs:
            p.stop()
        bot.A_REVEILLER.clear()
        shutil.rmtree(self.tmp)

    def jouer(self, debut, jours, reponse):
        """Un passage toutes les heures ; les réveils du mixte reçoivent `reponse(ordres proposés)`, ceux de l'agent rien."""
        for n in range(jours):
            for h in range(9, 22):
                self.quand = datetime.combine(debut + timedelta(days=n), datetime.min.time(), PARIS).replace(hour=h, minute=40)
                cfg = bot.lire_config()
                bot.passage(cfg, False)
                while bot.A_REVEILLER:
                    profil, _ = bot.A_REVEILLER.pop(0)
                    if profil == M:
                        prop = [o for o in bot.lire_csv(bot.ORDRES) if o["profil"] == M and o["statut"] == "propose"]
                        bot.faire_reveil_mixte(M, cfg, False, lambda *a, **k: {"structured_output": {"avis": reponse(prop)}, "enquete": ["KO"],
                                                                                        "fiches": [{"ticker": "KO", "fiche": "faits"}]})

    def compte(self, profil):
        r = next(r for r in bot.lire_csv(bot.COMPTES) if r["profil"] == profil)
        return {k: v for k, v in r.items() if k != "profil"}

    def test_limite_claude_les_ordres_passent_et_les_reveils_font_une_pause(self):
        self.jouer(date(2026, 12, 21), 3, lambda p: [])
        limite = mock.Mock(side_effect=reveil.EchecClaude("", {"result": "You've hit your 5-hour limit · resets 1:30am"}))
        self.jouer(date(2027, 1, 4), 1, limite)
        journal = bot.lire_etat()["journal_reveils"]
        self.assertEqual((limite.call_count, journal["pause"][:16], journal["par_profil"][M]), (1, "2027-01-04T10:40", []))
        self.assertEqual({o["statut"] for o in bot.lire_csv(bot.ORDRES) if o["profil"] == M}, {"execute"})

    def test_depart_copie_puis_identique_si_l_agent_confirme(self):
        self.jouer(date(2026, 12, 21), 3, lambda p: [])
        self.assertNotIn(M, [r["profil"] for r in bot.lire_csv(bot.COMPTES)])  # rien avant le départ
        self.jouer(date(2027, 1, 1), 1, lambda p: [])  # jour férié : dans la vraie vie, aucun cours du jour
        self.jouer(date(2027, 1, 4), 8, lambda p: [avis(o["id"], "confirme") for o in p])
        self.assertEqual(self.compte(M), self.compte(J))
        self.assertGreater(len(bot.lire_csv(bot.MIXTE)), 0)
        self.assertEqual({a["profil"] for a in bot.lire_csv(bot.MIXTE)}, {M})
        r = json.loads(bot.REFLEXIONS.read_text().splitlines()[0])  # la fiche de l'enquêteur, retrouvée depuis l'avis par la même heure
        self.assertEqual((r["profil"], r["etapes"][0]["quoi"], r["etapes"][0]["fiches"][0]["fiche"]), (M, "avis", "faits"))
        self.assertIn(r["date_heure"], {a["date_heure"] for a in bot.lire_csv(bot.MIXTE)})

    def test_depart_officiel(self):
        """L'essai de décembre est archivé ; le jour dit, l'agent, l'algo et le mixte partent vides, avec la même somme."""
        c = json.loads(bot.CONFIG.read_text()) | {"depart_officiel": "2027-01-04", "mixte_depuis": "2027-01-04", "heure_demarrage": "09:30",
                                                  "heure_bilan": "21:30"}
        bot.CONFIG.write_text(json.dumps(c))
        with mock.patch.object(bot, "ecrire_actus", lambda *a: None), mock.patch.object(bot, "recuperer_dividendes", lambda *a: {}):  # sans réseau
            self.jouer(date(2026, 12, 21), 3, lambda p: [])
            essai = bot.EXECUTIONS.read_bytes()
            self.assertTrue(bot.lire_csv(bot.EXECUTIONS))
            self.assertTrue(bot.lire_csv(bot.HISTO_COMPTES))
            bot.ecrire_etat(bot.lire_etat() | {"rendez_vous": {"2 Value": {"date": "2027-01-04", "raison": "fixé pendant l'essai"}}})
            self.quand = datetime(2027, 1, 4, 0, 5, tzinfo=PARIS)
            bot.passage(bot.lire_config(), False)
            self.assertEqual({(r["profil"], r["verse_eur"], r["positions_eur"]) for r in bot.lire_csv(bot.COMPTES)},
                             {("2 Value", "900.0", "0.0"), (J, "900.0", "0.0"), (M, "900.0", "0.0")})
            self.assertEqual(bot.lire_etat()["file_reveils"], {})  # la nuit, personne n'est réveillé
            self.quand = datetime(2027, 1, 4, 9, 40, tzinfo=PARIS)
            bot.passage(bot.lire_config(), False)
            file = bot.lire_etat()["file_reveils"] | dict(bot.A_REVEILLER)
            self.assertEqual(file["2 Value"], [bot.DEMARRAGE])
            self.assertIn(M, file)
            bot.A_REVEILLER.clear()
            self.jouer(date(2027, 1, 4), 3, lambda p: [avis(o["id"], "confirme", date_fait="2027-01-04") for o in p])
        self.assertEqual((bot.ESSAI / "executions.csv").read_bytes(), essai)
        self.assertEqual(min(e["date_heure"][:10] for e in bot.lire_csv(bot.EXECUTIONS)), "2027-01-04")
        self.assertEqual({r["date"] for r in bot.lire_csv(bot.HISTO_COMPTES)} & {"2026-12-21", "2026-12-23"}, set())
        self.assertEqual(self.compte(M), self.compte(J))
        self.assertGreater(float(self.compte(J)["positions_eur"]), 800)

    def test_arret_general(self):
        """Interrupteur : ni ordre ni réveil, mais les comptes vivent ; à la reprise, les algos repartent."""
        cfg = json.loads(bot.CONFIG.read_text())
        bot.CONFIG.write_text(json.dumps(cfg | {"arret_general": True}))
        self.quand = datetime(2027, 1, 4, 9, 40, tzinfo=PARIS)
        bot.ecrire_csv(bot.ORDRES, bot.CHAMPS_ORDRES, [propose(profil="2 Value", statut="ouvert", expire_le="2027-01-08")])
        self.jouer(date(2027, 1, 4), 1, lambda p: self.fail("aucun réveil"))
        self.assertEqual(bot.lire_csv(bot.EXECUTIONS), [])
        self.assertEqual([o["statut"] for o in bot.lire_csv(bot.ORDRES)], ["ouvert"])
        self.assertEqual(self.compte("2 Value")["total_eur"], "900.0")
        bot.CONFIG.write_text(json.dumps(cfg))
        self.jouer(date(2027, 1, 5), 1, lambda p: [])
        self.assertIn(J, {e["profil"] for e in bot.lire_csv(bot.EXECUTIONS)})
        self.assertIn("2 Value", {e["profil"] for e in bot.lire_csv(bot.EXECUTIONS)})

    def test_arret_general_pousse_sur_github(self):
        """L'interrupteur reçu par le git pull du passage vaut tout de suite, pas au passage d'après."""
        cfg = bot.lire_config()
        self.quand = datetime(2027, 1, 4, 9, 40, tzinfo=PARIS)
        tirer = lambda: bot.CONFIG.write_text(json.dumps(json.loads(bot.CONFIG.read_text()) | {"arret_general": True}))
        with mock.patch.object(bot, "git_pull", tirer), mock.patch.object(bot, "git_push"):
            bot.passage(cfg, True)
        self.assertEqual(bot.lire_csv(bot.ORDRES), [])

    def test_ligne_sans_cours_garde_sa_valeur(self):
        self.jouer(date(2027, 1, 4), 1, lambda p: [])
        avant, normal = self.compte(J), bot.recuperer_cours
        self.assertGreater(float(avant["positions_eur"]), 0)
        with mock.patch.object(bot, "recuperer_cours", lambda t, d: {k: v for k, v in normal(t, d).items() if k != "KO"}):
            for minute in (45, 55):  # au second passage, le dernier cours de KO doit encore être connu
                self.quand = self.quand.replace(minute=minute)
                bot.passage(bot.lire_config(), False)
        self.assertEqual(self.compte(J), avant)

    def test_agent_muet_les_ordres_passent(self):
        self.jouer(date(2027, 1, 4), 2, lambda p: [])
        self.assertEqual({a["avis"] for a in bot.lire_csv(bot.MIXTE)}, {"sans_avis"})
        self.assertEqual(self.compte(M), self.compte(J))

    def test_frein_garde_l_argent_et_n_est_pas_repropose(self):
        self.jouer(date(2027, 1, 4), 5, lambda p: [
            avis(o["id"], "bloque" if o["ticker"] == "KO" else "confirme", date_fait="2027-01-04") for o in p])
        pos = {(r["profil"], r["ticker"]) for r in bot.lire_csv(bot.POSITIONS)}
        self.assertIn((J, "KO"), pos)
        self.assertNotIn((M, "KO"), pos)
        self.assertEqual(sum(a["avis"] == "bloque" for a in bot.lire_csv(bot.MIXTE)), 1)
        self.assertFalse([o for o in bot.lire_csv(bot.ORDRES) if o["statut"].startswith("erreur")])

    def test_sans_reveil_l_ordre_passe_apres_trois_heures(self):
        with mock.patch.dict("os.environ", {"BOT_SANS_REVEIL": "1"}):
            self.jouer(date(2027, 1, 4), 1, lambda p: [])
        ex = [e for e in bot.lire_csv(bot.EXECUTIONS) if e["profil"] == M and e["enveloppe"] != "PEA"]
        self.assertTrue(ex)
        self.assertEqual({a["avis"] for a in bot.lire_csv(bot.MIXTE)}, {"sans_avis"})


class TestArgentReserve(unittest.TestCase):
    """Algo qui choisit 4 titres une fois par an : le titre freiné reste choisi, son argent l'attend."""
    STRAT = {"univers": list("ABCDE"), "score": "momentum", "fenetres_mois": [6, 12], "garder": 4, "plafond_ligne": 0.4,
             "mois_entre_classements": 12, "rythme": "immediat"}

    def matin(self, jour, ordres, positions=("A", "B", "C"), liquidite=225.0):
        compte = {"liquidite": liquidite, "positions": {t: {"quantite": 2.25, "pmp": 100.0} for t in positions}, "pea": {}}
        histo = lambda ts: {t: [100 + i * (5 - "ABCDE".index(t)) * .1 for i in range(270)] for t in ts}
        cours = lambda ts, devises: {t: {"cours_eur": 100.0} for t in ts}
        with mock.patch("sys.stdout"):
            return bot.ordres_des_bots({M: self.STRAT}, {M: compte}, cours("ABC", {}), jour, {"min_ordre_eur": 10},
                                       {}, historique=histo, lire_cours=cours, ordres=ordres)

    def test_l_argent_attend_puis_l_ordre_revient(self):
        ordres = [propose("d1", "D", montant_eur=225)]
        ordres += mixte.appliquer({"avis": [avis("d1")]}, M, ordres, {"D": 100.0}, MAINTENANT, 10)[1]
        for jour in (date(2027, 1, 5), date(2027, 2, 3)):  # frein en cours : rien ne part, ni vers D ni vers les autres
            self.assertEqual(mixte.proposer(self.matin(jour, ordres), ordres, jour), [])
        jour = date(2027, 2, 4)
        self.assertEqual([(o["ticker"], o["statut"]) for o in mixte.proposer(self.matin(jour, ordres), ordres, jour)], [("D", "propose")])
        self.assertEqual(mixte.retenus(ordres, M, date(2028, 1, 1)), [])  # classement suivant : le frein est oublié

    def test_sans_frein_rien_ne_change(self):
        self.assertEqual({o["ticker"] for o in self.matin(date(2027, 1, 5), [])}, {"A", "B", "C"})

    def test_tout_freine_ne_reclasse_pas(self):
        ordres = [propose(f"x{t}", t, statut="freine", expire_le="2027-02-03") for t in "ABCD"]
        with mock.patch.object(bot.strategies, "scorer", side_effect=AssertionError("reclassé")):
            self.matin(date(2027, 1, 5), ordres, positions=(), liquidite=900.0)


if __name__ == "__main__":
    unittest.main()
