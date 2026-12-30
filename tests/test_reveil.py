import json
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
import bot  # noqa: E402
import mixte  # noqa: E402
import outils_mcp  # noqa: E402
import reveil  # noqa: E402

MAINTENANT = datetime(2026, 12, 21, 15, 0)
CFG = {"reveils_max_par_profil": 2, "reveils_max_par_jour": 3, "reveils_minutes_entre": 60}
TYPES = set(bot.TYPES)


def compte(liquidite=400.0, **pos):
    return {"liquidite": liquidite, "positions": {t: {"quantite": q, "investi": 0} for t, q in pos.items()}}


def ordre_rep(**kw):
    o = {"type": "ACHAT_LIMITE", "ticker": "AAPL", "quantite": None, "montant_eur": 100,
         "seuil_eur": 180, "expire_le": None, "raison": "repli"}
    o.update(kw)
    return o


class TestChoisir(unittest.TestCase):
    def test_routage(self):
        comptes = {"2 Value": compte(AAPL=1), "1 Passif": compte(AAPL=1), "9 Tech & IA": compte()}
        ordres = [{"id": "o1", "type": "ACHAT_LIMITE", "profil": "9 Tech & IA", "ticker": "AAPL", "statut": "ouvert"}]
        alertes = [{"ticker": "AAPL", "message": "AAPL en baisse de 6 %", "cours_eur": 170},
                   {"ticker": "ETH-EUR", "message": "ETH en hausse", "cours_eur": 1}]
        execs = [{"profil": "1 Passif", "ordre_id": "x", "operation": "Achat", "quantite": 1, "ticker": "DCAM.PA",
                  "cours_eur": 6, "raison": "bot : cible"}]
        evts, orphelines = reveil.choisir(execs, alertes, ordres, comptes, {"1 Passif"})
        self.assertEqual(sorted(evts), ["2 Value", "9 Tech & IA"])  # Passif est piloté par le bot
        self.assertEqual(orphelines, ["ETH en hausse"])

    def test_son_propre_ordre_au_marche_ne_le_reveille_pas(self):
        def evts(ident, typ):
            e = {"profil": "2 Value", "ordre_id": ident, "operation": "Achat", "quantite": 1, "ticker": "AAPL", "cours_eur": 6}
            return reveil.choisir([e], [], [{"id": ident, "type": typ, "profil": "2 Value", "ticker": "AAPL"}], {}, set())[0]
        self.assertEqual(evts("202612211533-2value-r1", "ACHAT_MARCHE"), {})
        self.assertIn("2 Value", evts("202612211533-2value-r1", "ACHAT_LIMITE"))  # un seuil touché est une nouvelle
        self.assertIn("2 Value", evts("20261221-2value-stop-AAPL", "VENTE_MARCHE"))  # un stop du bot aussi


class TestQuotas(unittest.TestCase):
    def test_par_profil_delai_et_total(self):
        journal = {}
        file = {"2 Value": ["e"]}
        self.assertEqual(reveil.prochain(file, journal, MAINTENANT, CFG), "2 Value")
        journal["par_profil"]["2 Value"] = [MAINTENANT.isoformat()]
        self.assertIsNone(reveil.prochain(file, journal, MAINTENANT, CFG))  # moins d'une heure
        journal["par_profil"]["2 Value"] = ["2026-12-21T09:00:00", "2026-12-21T11:00:00"]
        self.assertIsNone(reveil.prochain(file, journal, MAINTENANT, CFG))  # 2 par profil
        journal["par_profil"] = {"a": ["2026-12-21T09:00:00"] * 3}
        self.assertIsNone(reveil.prochain({"b": ["e"]}, journal, MAINTENANT, CFG))  # 3 au total

    def test_nouveau_jour_remet_a_zero(self):
        journal = {"jour": "2026-12-20", "par_profil": {"2 Value": ["x", "y"]}}
        self.assertEqual(reveil.prochain({"2 Value": ["e"]}, journal, MAINTENANT, CFG), "2 Value")

    def test_reveil_de_depart_passe_en_premier(self):
        journal = {"jour": "2026-12-21", "par_profil": {"2 Value": ["2026-12-21T09:00:00"]}}
        file = {"2 Value": ["alerte"], "9 Tech & IA": [reveil.DEMARRAGE]}
        self.assertEqual(reveil.prochain(file, journal, MAINTENANT, CFG), "9 Tech & IA")


class TestAppel(unittest.TestCase):
    def test_modele_et_effort_transmis(self):
        fini = mock.Mock(returncode=0, stdout='{"type": "result", "result": "{}"}')
        with mock.patch("reveil.subprocess.run", return_value=fini) as run:
            reveil.appeler_claude("p", ["ACHAT_MARCHE"], "claude-sonnet-5-6", effort="high")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--model") + 1], "claude-sonnet-5-6")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")

    def test_enquete_lue_dans_la_trace_du_serveur(self):
        def faux_run(cmd, **kw):
            env = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["bourse"]["env"]
            Path(env["BOT_ENQUETE"]).write_text("AAPL\nVTV\n")
            return mock.Mock(returncode=0, stdout='{"type": "result", "result": "{}"}')
        with mock.patch("reveil.subprocess.run", side_effect=faux_run):
            self.assertEqual(reveil.appeler_claude("p", ["ACHAT_MARCHE"], "m", outils=RACINE)["enquete"], ["AAPL", "VTV"])

    def test_fiches_des_enqueteurs_lues_dans_le_flux(self):
        def ev(genre, contenu, seconde, parent=None, **k):
            return {"type": genre, "parent_tool_use_id": parent, "timestamp": f"2026-12-28T16:00:{seconde:02}.123Z", "message": {"content": contenu}, **k}
        flux = [ev("assistant", [{"type": "tool_use", "id": "a", "name": "Agent", "input": {"subagent_type": "enqueteur", "prompt": "KO : dividende ?"}}], 1),
                ev("assistant", [{"type": "tool_use", "id": "b", "name": "Agent", "input": {"subagent_type": "enqueteur", "prompt": "PG : dette ?"}}], 2),
                ev("assistant", [{"type": "tool_use", "id": "x", "name": "mcp__bourse__societe", "input": {"ticker": "KO"}}], 3, "a"),
                ev("user", [{"type": "tool_result", "tool_use_id": "x", "content": "dossier"}], 4, "a"),
                {"type": "system", "subtype": "permission_denied", "message": "page hors de la liste"},  # un refus perdait toutes les fiches (30/12)
                ev("user", [{"type": "tool_result", "tool_use_id": "a", "content": "avec l'emballage"}], 9,
                   tool_use_result={"content": [{"type": "text", "text": "payé\u2028deux fois"}]}),
                {"type": "result", "result": "{}", "total_cost_usd": .1}]
        s = reveil.lire_flux("pas du JSON\n" + "\n".join(json.dumps(e, ensure_ascii=False) for e in flux) + "\n")
        ko, pg = s["fiches"]
        self.assertEqual((s["total_cost_usd"], ko["ticker"], ko["question"], ko["fiche"]), (.1, "KO", "KO : dividende ?", "payé\u2028deux fois"))
        self.assertEqual((datetime.fromisoformat(ko["fin"]) - datetime.fromisoformat(ko["debut"])).seconds, 8)
        self.assertEqual((pg["ticker"], pg["fin"], pg["fiche"]), ("", "", ""))  # enquêteur jamais revenu

    def test_fiches_illisibles_ne_coutent_pas_la_decision(self):
        flux = '{"type": "assistant", "message": {"content": [{"type": "tool_use"}]}}\n{"type": "result", "result": "{}"}'
        self.assertEqual(reveil.lire_flux(flux), {"type": "result", "result": "{}", "fiches": []})


class TestValider(unittest.TestCase):
    def run_v(self, ordres_rep, c=None, ouverts=()):
        rep = {"decision": "ordres", "ordres": ordres_rep}
        return reveil.valider(rep, "2 Value", c or compte(), list(ouverts), {"AAPL": 190.0}, ["AAPL"],
                              TYPES, date(2026, 12, 21), MAINTENANT)

    def test_ordre_correct(self):
        ok, refus = self.run_v([ordre_rep()])
        self.assertEqual(refus, [])
        self.assertEqual(ok[0]["statut"], "ouvert")
        self.assertEqual(ok[0]["expire_le"], "2027-01-04")
        self.assertTrue(ok[0]["raison"].startswith("réveil : "))

    def test_pea(self):
        c = dict(compte(), pea={"liquidite": 100.0, "positions": {}})
        ok, refus = self.run_v([ordre_rep(enveloppe="PEA", montant_eur=50)], c)
        self.assertEqual(refus, ["ACHAT_LIMITE AAPL : AAPL n'est pas éligible au PEA"])
        ok, refus = self.run_v([ordre_rep(enveloppe="CTO", montant_eur=50, type="VENTE_MARCHE", quantite=1,
                                          seuil_eur=None)], dict(c, pea={"liquidite": 0, "positions": {
                                              "AAPL": {"quantite": 2, "investi": 0}}}))
        self.assertIn("au-delà de la position CTO", refus[0])

    def test_refus(self):
        cas = [ordre_rep(ticker="TSLA"), ordre_rep(montant_eur=500), ordre_rep(seuil_eur=None),
               ordre_rep(type="STOP_LOSS", quantite=2, montant_eur=None), ordre_rep(expire_le="2027-06-01")]
        for o in cas:
            ok, refus = self.run_v([o], c=compte(AAPL=1))
            self.assertEqual(ok, [], o)
            self.assertEqual(len(refus), 1, o)

    def test_liquidite_deja_reservee(self):
        ouvert = {"profil": "2 Value", "statut": "ouvert", "type": "ACHAT_LIMITE", "ticker": "AAPL",
                  "montant_eur": "350", "quantite": "", "seuil_eur": "180"}
        ok, refus = self.run_v([ordre_rep()], ouverts=[ouvert])
        self.assertEqual(ok, [])
        self.assertIn("liquidité libre", refus[0])

    def test_plafond_par_ligne(self):
        """Compte de 1 000 € : 15 % par action, les deux poches et les achats en attente comptés ; un ETF n'est pas visé."""
        c = {"liquidite": 610.0, "positions": {"AAPL": {"quantite": 0.5, "investi": 0}},
             "pea": {"liquidite": 200.0, "positions": {"AAPL": {"quantite": 0.5, "investi": 0}}}}
        def v(*montants, ticker="AAPL", ouverts=(), plafond=25):
            rep = {"decision": "ordres", "ordres": [ordre_rep(ticker=ticker, montant_eur=m) for m in montants]}
            return reveil.valider(rep, "2 Value", c, list(ouverts), {"AAPL": 190.0, "VTV": 200.0}, ["AAPL", "VTV"], TYPES,
                                  date(2026, 12, 21), MAINTENANT, plafond_pct=plafond, hors_plafond={"VTV"})
        ok, refus = v(100)
        self.assertEqual(ok, [])
        self.assertIn("plafond de 25 % du compte par ligne : encore 60.00 € possibles", refus[0])
        self.assertEqual(v(60)[1], [])
        self.assertEqual([len(x) for x in v(40, 40)], [1, 1])  # deux ordres sur le même titre s'additionnent
        ouvert = {"profil": "2 Value", "statut": "ouvert", "type": "ACHAT_LIMITE", "ticker": "AAPL", "montant_eur": "50", "enveloppe": "PEA"}
        self.assertEqual(v(40, ouverts=[ouvert])[0], [])
        self.assertEqual(v(400, ticker="VTV")[1], [])
        self.assertEqual(v(400, plafond=None)[1], [])

    def test_huit_ordres_au_plus(self):
        """De quoi placer un versement en une fois ; chaque achat demande un dossier, donc la limite des outils suit."""
        self.assertEqual(len(self.run_v([ordre_rep(montant_eur=40)] * 9)[0]), 8)
        self.assertGreaterEqual(outils_mcp.APPELS_MAX, 2 * reveil.MAX_ORDRES)

    def test_etf_monde_au_pea_seulement(self):
        def v(enveloppe):
            rep = {"decision": "ordres", "ordres": [ordre_rep(ticker="DCAM.PA", type="ACHAT_MARCHE", seuil_eur=None, montant_eur=99, enveloppe=enveloppe)]}
            return reveil.valider(rep, "2 Value", dict(compte(), pea={"liquidite": 100.0, "positions": {}}), [], {"DCAM.PA": 6.0}, ["DCAM.PA"], TYPES,
                                  date(2026, 12, 21), MAINTENANT, enquete=set(), monde="DCAM.PA")
        self.assertEqual(v("PEA")[1], [])  # sans dossier à ouvrir
        self.assertIn("au PEA seulement", v("CTO")[1][0])

    def test_rien(self):
        self.assertEqual(reveil.valider({"decision": "rien", "ordres": [ordre_rep()]}, "2 Value", compte(), [], {},
                                        ["AAPL"], TYPES, date(2026, 12, 21), MAINTENANT), ([], []))


class TestModesEtRachat(unittest.TestCase):
    def test_mode_effectif(self):
        cfg = {"reveils_mode": "complet", "reveils_budget_jour_usd": 3}
        self.assertEqual([reveil.mode_effectif(cfg, d) for d in (0, 3, 6)], ["complet", "econome", "arret"])
        un_jour = dict(cfg, reveils_budget_dates={"2027-01-04": 8.0})  # un budget plus large pour ce seul jour
        self.assertEqual([reveil.mode_effectif(un_jour, 5, datetime(2027, 1, j, 12)) for j in (4, 5)], ["complet", "econome"])
        self.assertEqual(reveil.mode_effectif(dict(cfg, reveils_mode="econome"), 0), "econome")
        self.assertEqual(reveil.mode_effectif(dict(cfg, reveils_actifs=False), 0), "arret")
        self.assertEqual(reveil.mode_effectif(dict(cfg, arret_general=True), 0), "arret")
        cfg["reveils_econome_semaine"] = "08:00-19:00"
        lundi_midi, lundi_soir, samedi_midi = (datetime(2026, 12, 21, 12), datetime(2026, 12, 21, 20),
                                               datetime(2026, 12, 19, 12))
        self.assertEqual([reveil.mode_effectif(cfg, 0, m) for m in (lundi_midi, lundi_soir, samedi_midi)],
                         ["econome", "complet", "complet"])

    def test_pas_de_rachat_apres_une_vente(self):
        ex = [{"profil": "2 Value", "operation": "Vente", "ticker": "AAPL", "date_heure": "2026-12-18T10:00"}]
        vendus = reveil.ventes_recentes(ex, "2 Value", date(2026, 12, 21))
        ok, refus = reveil.valider({"decision": "ordres", "ordres": [ordre_rep()]}, "2 Value", compte(), [],
                                   {"AAPL": 190}, ["AAPL"], TYPES, date(2026, 12, 21), MAINTENANT, vendus)
        self.assertEqual(ok, [])
        self.assertIn("vendu il y a moins", refus[0])
        self.assertEqual(reveil.ventes_recentes(ex, "2 Value", date(2027, 1, 5)), set())

    def test_petit_achat_permis_si_l_agent_le_veut(self):
        """100 € est une préférence écrite dans la consigne ; seul un achat de moins de 10 € en compte-titres est refusé."""
        args = ("2 Value", dict(compte(), pea={"liquidite": 100.0, "positions": {}}), [], {"AAPL": 190, "MC.PA": 500}, ["AAPL", "MC.PA"], TYPES,
                date(2026, 12, 21), MAINTENANT)
        rep = lambda **k: {"decision": "ordres", "ordres": [ordre_rep(**k)]}
        self.assertEqual(reveil.valider(rep(montant_eur=40), *args)[1], [])
        self.assertIn("moins de 10 €", reveil.valider(rep(montant_eur=9), *args)[1][0])
        self.assertEqual(reveil.valider(rep(ticker="MC.PA", enveloppe="PEA", montant_eur=9), *args)[1], [])
        note = {"profil": "2 Value", "date": "2026-12-01", "operation": "Achat", "ticker": "AAPL"}
        consigne = reveil.construire_prompt("2 Value", [], {**args[1], "impots": 0}, {}, [], {}, [note], {}, MAINTENANT)[0]
        self.assertIn("un achat est noté avant ses frais", consigne)
        self.assertIn("vise 100 € ou plus par achat ; moins est permis, dès 10 €", consigne)
        self.assertIn("4 % pour un aller-retour de 50 €", consigne)

    def test_achat_sans_enquete_refuse(self):
        rep = {"decision": "ordres", "ordres": [ordre_rep()]}
        args = (rep, "2 Value", compte(), [], {"AAPL": 190}, ["AAPL"], TYPES, date(2026, 12, 21), MAINTENANT)
        self.assertIn("sans enquête", reveil.valider(*args, enquete=set())[1][0])
        self.assertEqual(len(reveil.valider(*args, enquete={"AAPL"})[0]), 1)
        vente = {"decision": "ordres", "ordres": [ordre_rep(type="VENTE_MARCHE", quantite=1, montant_eur=None, seuil_eur=None)]}
        self.assertEqual(reveil.valider(vente, "2 Value", compte(AAPL=1), *args[3:], enquete=set())[1], [])

    def test_outils_sans_terminal(self):
        o = reveil.options_outils(RACINE)
        self.assertEqual(o[o.index("--tools") + 1], "WebSearch,WebFetch,Agent")
        self.assertNotIn("Bash", " ".join(o))
        lecteur = json.loads(o[o.index("--agents") + 1])["lecteur"]
        self.assertEqual((lecteur["model"], sorted(lecteur["tools"])), ("claude-haiku-5-5", ["WebFetch", "WebSearch"]))
        self.assertIn("WebFetch(domain:sec.gov)", o)


class TestReveilComplet(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        shutil.copytree(RACINE / "exemple" / "agents", self.tmp / "agents")
        d = self.tmp / "data"
        (d / "versements.csv").write_text("date,montant_eur\n2026-12-18,400\n")
        (d / "prix.csv").write_text("ticker,cours_eur\nAAPL,190\n")
        (d / "ordres.csv").write_text(",".join(bot.CHAMPS_ORDRES) + "\n")
        noms = {k: getattr(bot, k) for k in ("ORDRES", "EXECUTIONS", "PRIX", "VERSEMENTS", "COMPTES", "NOTES",
                                            "REVEILS", "REFLEXIONS", "ETAT", "CANDIDATS", "ACTUS", "VERROU_ORDRES", "VERROU_REVEIL", "CARNETS")}
        self.patch = mock.patch.multiple(bot, AGENTS=self.tmp / "agents",
                                         **{k: d / v.name for k, v in noms.items()})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp)

    # la vraie réponse du 23/12/2026 : le réveil de Small caps, à 22 h 55, a été perdu
    LIMITE = reveil.EchecClaude("claude a échoué (1) : ", {"api_error_status": 429, "result": "You've hit your 5-hour limit · resets 1:30am"})

    def rater(self, evenements, appeler, profil="2 Value"):
        """Un réveil lancé puis raté ; rend l'état écrit et la ligne du journal."""
        fait = datetime.now().astimezone().isoformat(timespec="seconds")
        bot.ecrire_etat({"file_reveils": {}, "file_jour": fait[:10], "journal_reveils": {"jour": fait[:10], "par_profil": {profil: [fait]}}})
        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="")
        return bot.faire_reveil(profil, evenements, cfg, False, appeler), bot.lire_etat()

    def test_limite_claude_remet_en_file(self):
        ligne, etat = self.rater(["Alerte : AAPL", reveil.DEMARRAGE], mock.Mock(side_effect=self.LIMITE))
        self.assertEqual(ligne["decision"], "erreur")
        self.assertIn("remis en file", ligne["explication"])
        self.assertEqual(etat["journal_reveils"]["par_profil"]["2 Value"], [])  # le quota du profil est rendu
        file, journal, ici = etat["file_reveils"], etat["journal_reveils"], datetime.now().astimezone()
        self.assertTrue(file["2 Value"][0].endswith("Alerte : AAPL"))
        self.assertEqual(file["2 Value"][1], reveil.DEMARRAGE)
        cfg = dict(bot.CONFIG_DEFAUT)
        self.assertIsNone(reveil.prochain({"3 Croissance": ["x"]}, dict(journal), ici, cfg))  # la limite vaut pour tous
        # le lendemain, la file garde tout, et un second échec n'allonge pas l'événement
        demain = bot.file_du_jour(etat, ici + timedelta(days=1), {}, [])
        self.assertEqual(len(demain["2 Value"]), 2)
        self.assertEqual(reveil.prochain(demain, journal, ici + timedelta(days=1), cfg), "2 Value")
        self.assertEqual(self.rater(demain["2 Value"], mock.Mock(side_effect=self.LIMITE))[1]["file_reveils"], demain)

    def test_la_pause_finit(self):
        ici = MAINTENANT
        journal = {"jour": ici.date().isoformat(), "par_profil": {}, "pause": (ici + timedelta(minutes=60)).isoformat()}
        self.assertIsNone(reveil.prochain({"2 Value": ["x"]}, journal, ici + timedelta(minutes=59), bot.CONFIG_DEFAUT))
        self.assertEqual(reveil.prochain({"2 Value": ["x"]}, journal, ici + timedelta(minutes=60), bot.CONFIG_DEFAUT), "2 Value")

    def test_une_autre_panne_ne_revient_pas_en_file(self):
        for panne in (RuntimeError("réponse vide"), reveil.EchecClaude("claude a échoué (1) : error_max_budget_usd", {"subtype": "error_max_budget_usd"})):
            _, etat = self.rater(["x"], mock.Mock(side_effect=panne))
            self.assertEqual((etat["file_reveils"], "pause" in etat["journal_reveils"]), ({}, False))

    def test_limite_pendant_la_correction(self):
        """Des objections restent sans réponse : aucun ordre ne passe, donc tout le réveil est à refaire."""
        rep = {"decision": "ordres", "explication": "", "lecon": "", "carnet": "", "reflexion": {}, "ordres": [ordre_rep()]}
        appels = mock.Mock(side_effect=[{"structured_output": rep, "enquete": ["AAPL"]},
                                        {"structured_output": {"objections": [{"ticker": "AAPL", "sujet": "fait", "gravite": "bloquante", "objection": "chiffre faux", "preuve": "x"}], "non_verifie": ""}}, self.LIMITE])
        ligne, etat = self.rater(["Alerte : AAPL"], appels)
        self.assertEqual((appels.call_count, ligne["ordres_acceptes"], list(etat["file_reveils"])), (3, 0, ["2 Value"]))

    def test_reponse_vide_journalisee_en_erreur(self):
        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="")
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, lambda *a, **kw: {"result": "", "total_cost_usd": 0.1})
        self.assertEqual((ligne["decision"], ligne["cout_usd"]), ("erreur", 0.1))

    def test_bout_en_bout(self):
        vu = {}

        def faux_claude(prompt, types, modele, **kw):
            if kw["systeme"] == reveil.SYSTEME_CRITIQUE:
                return {"structured_output": {"objections": [], "non_verifie": ""}, "enquete": ["NVDA"]}
            vu["prompt"], vu["kw"] = prompt, kw
            rep = {"decision": "ordres", "explication": "repli", "lecon": "patience", "carnet": "résultats le 27/01",
                   "reflexion": {"declencheur": "baisse de 6 %"},
                   "ordres": [ordre_rep(), ordre_rep(ticker="NVDA")]}
            return {"structured_output": rep, "enquete": ["AAPL"], "usage": {"input_tokens": 10, "cache_creation_input_tokens": 3000,
                                                        "output_tokens": 200}, "total_cost_usd": 0.02}

        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="")
        ligne = bot.faire_reveil("2 Value", ["Alerte : AAPL en baisse de 6 % aujourd'hui"], cfg, False, faux_claude)
        self.assertIn("Exemple de doctrine", vu["prompt"])  # la fiche Value est dans le prompt
        self.assertIn("liquidité libre CTO : 400.00 €", vu["prompt"])
        self.assertIn("encore 1000.00 € à changer sans frais ce mois-ci", vu["prompt"])
        self.assertEqual(ligne["ordres_acceptes"], 1)
        self.assertIn("NVDA", ligne["ordres_refuses"])
        ordres = bot.lire_csv(self.tmp / "data" / "ordres.csv")
        self.assertEqual([o["ticker"] for o in ordres], ["AAPL"])
        journal = bot.lire_csv(self.tmp / "data" / "reveils.csv")
        self.assertEqual(journal[0]["tokens_entree"], "6020")  # NVDA refusé : décision + correction
        self.assertIn("NVDA", json.loads(journal[0]["relecture"])["refus"][0])
        self.assertEqual(journal[0]["mode"], "complet")
        r = json.loads((self.tmp / "data" / "reflexions.jsonl").read_text().splitlines()[0])
        self.assertEqual((r["reflexion"]["declencheur"], r["enquete"]), ("baisse de 6 %", ["AAPL"]))  # sans celle du relecteur
        self.assertEqual([o["ticker"] for o in r["ordres"]], ["AAPL"])
        self.assertEqual([e["quoi"] for e in r["etapes"]], ["decide", "relit", "tranche"])
        self.assertEqual(vu["kw"]["outils"], bot.RACINE)  # mode complet : outils donnés
        self.assertEqual(vu["kw"]["effort"], "high")
        self.assertIn("résultats le 27/01", bot.carnet("2 Value").read_text())
        bot.faire_reveil("2 Value", ["x"], cfg, False, faux_claude)
        self.assertIn("Ton carnet", vu["prompt"])  # relu au réveil suivant

    def test_introduction_en_bourse(self):
        """Une société hors de la liste passe seulement si le réglage le permet, dossier ouvert, et si Yahoo confirme qu'elle est grande et neuve."""
        jour, neuve = MAINTENANT.date(), {"quoteType": "EQUITY", "currency": "EUR", "exchange": "PAR", "marketCap": 20e9,
                                          "firstTradeDateMilliseconds": (MAINTENANT - timedelta(days=30)).timestamp() * 1000}
        self.assertTrue(bot.introduction_recente("NEUF.PA", jour, 10, neuve))
        for non in ({"marketCap": 5e9}, {"quoteType": "ETF"}, {"exchange": "PNK"}, {"currency": "GBp"}, {"marketCap": None},
                    {"firstTradeDateMilliseconds": (MAINTENANT - timedelta(days=400)).timestamp() * 1000}):
            self.assertFalse(bot.introduction_recente("NEUF.PA", jour, 10, neuve | non), non)
        self.assertFalse(bot.introduction_recente("NEUF.L", jour, 10, neuve))
        self.assertFalse(bot.introduction_recente("NEUF.PA", jour, 10, {}))

        vu = {}

        def faux(prompt, types, modele, **kw):
            if kw["systeme"] == reveil.SYSTEME_CRITIQUE:
                return {"structured_output": {"objections": [], "non_verifie": ""}, "enquete": ["PASLU"]}
            vu["prompt"] = prompt
            return {"structured_output": {"decision": "ordres", "ordres": [ordre_rep(ticker="NEUF.PA"), ordre_rep(ticker="PASLU")]}, "enquete": ["NEUF.PA"]}

        liste = {"titres": {"2 Value": ["AAPL"]}, "depuis": "2026-01-01"}
        (self.tmp / "univers_direct.json").write_text(json.dumps(liste))
        for reglage, acceptes in ((0, 0), (10, 1)):
            cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="", introductions_min_md=reglage)
            with mock.patch.object(bot, "DONNEES", self.tmp), mock.patch.object(bot, "introduction_recente", return_value=True) as yahoo:
                ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, faux)
            self.assertEqual((ligne["ordres_acceptes"], "Entrées en Bourse" in vu["prompt"]), (acceptes, bool(reglage)))
            self.assertEqual([c.args[0] for c in yahoo.call_args_list], ["NEUF.PA"] * acceptes)  # PASLU : dossier pas ouvert par l'agent

    def test_etf_monde_permis_a_chaque_agent(self):
        """Il n'est dans aucune écurie d'agent : sans cette règle, le PEA de Small caps n'aurait rien à acheter."""
        vu = {}

        def faux(prompt, types, modele, **kw):
            if kw["systeme"] == reveil.SYSTEME_CRITIQUE:
                return {"structured_output": {"objections": [], "non_verifie": ""}}
            vu["prompt"] = prompt
            return {"structured_output": {"decision": "ordres", "ordres": [ordre_rep(ticker="DCAM.PA", type="ACHAT_MARCHE", seuil_eur=None, montant_eur=99,
                                                                                    enveloppe="PEA")]}, "enquete": []}
        (self.tmp / "data" / "prix.csv").write_text("ticker,cours_eur\nDCAM.PA,6\n")
        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="", pea_depuis="2026-12-01", part_pea_pct={"2 Value": 25},
                   plafond_ligne_pct={"2 Value": 15})
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, faux)
        self.assertEqual((ligne["ordres_acceptes"], ligne["ordres_refuses"]), (1, ""))  # 25 % du compte : le plafond par ligne ne le vise pas
        self.assertIn("L'ETF monde (DCAM.PA)", vu["prompt"])

    def test_rendez_vous_fixe_puis_montre(self):
        vu, jour = {}, date.today()
        quand = (jour + timedelta(days=24)).isoformat()
        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_econome_semaine="")

        def reveiller(rdv):
            def faux(prompt, types, modele, **kw):
                vu["prompt"] = prompt
                return {"structured_output": {"decision": "rien", "ordres": [], "rendez_vous": rdv}}
            bot.faire_reveil("2 Value", ["x"], cfg, False, faux)
        reveiller({"date": quand, "raison": "résultats de Microsoft"})
        self.assertIn("Ton rendez-vous : aucun", vu["prompt"])
        for rdv in ({"date": None, "raison": ""}, {"date": jour.isoformat(), "raison": "trop tôt"}):  # ni l'un ni l'autre ne l'efface
            reveiller(rdv)
            self.assertIn(f"Ton rendez-vous : le {quand}, résultats de Microsoft", vu["prompt"])
        self.assertEqual(bot.lire_etat()["rendez_vous"]["2 Value"]["date"], quand)
        self.assertEqual(json.loads(bot.REFLEXIONS.read_text().splitlines()[0])["rendez_vous"]["date"], quand)

    def test_rendez_vous_garde_apres_la_correction(self):
        """Il est fixé à la première réponse ; la correction ne parle que des ordres."""
        quand = (date.today() + timedelta(days=24)).isoformat()
        rep = {"decision": "ordres", "ordres": [ordre_rep()], "rendez_vous": {"date": quand, "raison": "résultats"}}
        objection = {"ticker": "AAPL", "sujet": "fait", "gravite": "bloquante", "objection": "chiffre faux", "preuve": "x"}
        appels = mock.Mock(side_effect=[{"structured_output": rep, "enquete": ["AAPL"]}, {"structured_output": {"objections": [objection], "non_verifie": ""}},
                                        {"structured_output": {"decision": "rien", "ordres": [], "rendez_vous": {"date": None, "raison": ""}}}])
        _, etat = self.rater(["x"], appels)
        self.assertEqual(etat["rendez_vous"], {"2 Value": {"date": quand, "raison": "résultats"}})

    def test_plafond_lu_dans_la_configuration(self):
        def faux(prompt, types, modele, **kw):
            if kw["systeme"] == reveil.SYSTEME_CRITIQUE:
                return {"structured_output": {"objections": [], "non_verifie": ""}}
            return {"structured_output": {"decision": "ordres", "ordres": [ordre_rep()]}, "enquete": ["AAPL"]}

        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], plafond_ligne_pct={"2 Value": 15})
        ligne = bot.faire_reveil("2 Value", ["Alerte : AAPL en baisse"], cfg, False, faux)  # 100 € sur 400 €
        self.assertEqual(ligne["ordres_acceptes"], 0)
        self.assertIn("plafond de 15 %", ligne["ordres_refuses"])

    def test_budget_depasse_degrade_puis_arrete(self):
        vu = {}

        def faux(prompt, types, modele, **kw):
            vu["modele"], vu["kw"] = modele, kw
            return {"structured_output": {"decision": "rien", "explication": "", "lecon": "", "carnet": "",
                                          "ordres": []}, "total_cost_usd": 2.0}

        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_budget_jour_usd=3.0,
                   reveils_econome_semaine="")
        bot.faire_reveil("2 Value", ["x"], cfg, False, faux)  # 0 $ dépensé : complet
        bot.faire_reveil("2 Value", ["x"], cfg, False, faux)  # 2 $ : encore complet
        self.assertIn("outils", vu["kw"])
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, faux)  # 4 $ ≥ 3 : économe, sans outils
        self.assertEqual((ligne["mode"], vu["modele"], "outils" in vu["kw"]), ("econome", "claude-haiku-5-5", False))
        self.assertEqual((vu["kw"]["effort"], ligne["effort"]), ("low", "low"))
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, faux)  # 6 $ ≥ 2 × 3 : arrêt, pas d'appel
        self.assertEqual((ligne["mode"], ligne["decision"]), ("arret", "erreur"))

    def test_equipe_puis_relais_a_60_pct(self):
        vus = []

        def faux(prompt, types, modele, **kw):
            vus.append((modele, kw["effort"], kw.get("equipe", False), kw["systeme"]))
            if kw["systeme"] == reveil.SYSTEME_CRITIQUE:
                return {"structured_output": {"objections": [], "non_verifie": ""}, "enquete": []}
            return {"structured_output": {"decision": "ordres", "explication": "", "lecon": "", "carnet": "", "ordres": [ordre_rep()]},
                    "enquete": ["AAPL"], "total_cost_usd": 0.95}

        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"], reveils_budget_jour_usd=3.0, reveils_budget_dates={}, reveils_econome_semaine="",
                   reveils_equipe={"modele": "claude-opus-5-6", "effort": "medium", "relais_pct": 60})
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, faux)
        relecteur = (cfg["reveils_modele"], cfg["reveils_effort"], False, reveil.SYSTEME_CRITIQUE)  # le même dans les deux versions
        agent = ("claude-opus-5-6", "medium", True, reveil.SYSTEME_EQUIPE)
        self.assertEqual((vus[:2], set(vus)), ([agent, relecteur], {agent, relecteur}))
        self.assertEqual(ligne["effort"], "medium")
        vus.clear()
        bot.faire_reveil("2 Value", ["x"], cfg, False, faux)  # 1,90 $, plus de 60 % de 3 $ : l'agent seul
        self.assertEqual(vus[0], (cfg["reveils_modele"], cfg["reveils_effort"], False, reveil.SYSTEME_OUTILS))

    def test_textes_equipe(self):
        self.assertNotIn("lecteur", reveil.SYSTEME_EQUIPE + mixte.SYSTEME_EQUIPE)
        for systeme in (reveil.SYSTEME_EQUIPE, mixte.SYSTEME_EQUIPE):
            self.assertIn("`enqueteur`", systeme)
        agents = [json.loads(o[o.index("--agents") + 1]) for o in (reveil.options_outils(bot.RACINE), reveil.options_outils(bot.RACINE, equipe=True))]
        self.assertEqual([list(a) for a in agents], [["lecteur"], ["enqueteur"]])

    def test_erreur_de_claude_journalisee(self):
        def en_panne(*a, **k):
            raise RuntimeError("quota atteint")

        cfg = dict(bot.CONFIG_DEFAUT, profils=["2 Value"])
        ligne = bot.faire_reveil("2 Value", ["x"], cfg, False, en_panne)
        self.assertEqual(ligne["decision"], "erreur")
        self.assertEqual(json.loads(json.dumps(ligne))["ordres_acceptes"], 0)



class TestRelire(unittest.TestCase):
    PROMPT = "fiche\n## Consigne\nréponds"
    OBJECTION = {"ticker": "AAPL", "sujet": "risque", "gravite": "importante", "objection": "trop gros", "preuve": "25 %"}

    def relire(self, critique, finale=None, refus=(), premiere=None):
        self.appels = []

        def demander(prompt, schema=None, systeme=None):
            self.appels.append(prompt)
            r = critique if systeme == reveil.SYSTEME_CRITIQUE else finale
            if isinstance(r, Exception):
                raise r
            return r
        premiere = premiere or {"decision": "ordres", "explication": "mon plaidoyer", "ordres": [ordre_rep(raison="secret")]}
        return reveil.relire(self.PROMPT, premiere, list(refus), list(TYPES), {"AAPL": 190}, demander)

    def test_sans_objection_un_seul_appel_de_plus(self):
        rep, trace, _ = self.relire({"objections": [], "non_verifie": ""})
        self.assertEqual((len(self.appels), rep["ordres"][0]["montant_eur"], trace["objections"]), (1, 100, []))

    def test_le_relecteur_ne_voit_pas_les_raisons(self):
        self.relire({"objections": [], "non_verifie": ""})
        self.assertNotIn("secret", self.appels[0])
        self.assertNotIn("plaidoyer", self.appels[0])
        self.assertNotIn("Consigne", self.appels[0])

    def test_l_agent_reduit_ou_annule(self):
        critique = {"objections": [self.OBJECTION], "non_verifie": ""}
        rep, trace, en_plus = self.relire(critique, {"decision": "ordres", "ordres": [ordre_rep(montant_eur=40)],
                                                     "reponses": [{"ticker": "AAPL", "suite": "reduit", "pourquoi": "x"}]})
        self.assertEqual((rep["ordres"][0]["montant_eur"], en_plus, len(self.appels)), (40, [], 2))
        self.assertIn("trop gros", self.appels[1])
        self.assertEqual((trace["propose"][0]["montant_eur"], trace["reponses"][0]["suite"]), (100, "reduit"))
        self.assertEqual(self.relire(critique, {"decision": "rien", "ordres": []})[0]["ordres"], [])

    def test_la_correction_ne_peut_pas_agrandir(self):
        critique = {"objections": [self.OBJECTION], "non_verifie": ""}
        for o in (ordre_rep(montant_eur=150), ordre_rep(ticker="NVDA"), ordre_rep(montant_eur=None, quantite=9),
                  ordre_rep(type="VENTE_MARCHE", quantite=1)):
            rep, _, en_plus = self.relire(critique, {"decision": "ordres", "ordres": [o]})
            self.assertEqual((rep["ordres"], len(en_plus)), ([], 1), o)
        rep, _, _ = self.relire(critique, {"decision": "ordres", "ordres": [ordre_rep(montant_eur=60)] * 2})
        self.assertEqual(len(rep["ordres"]), 1)  # coupé en deux, le total reste celui qui a été relu

    def test_pannes(self):
        rep, trace, _ = self.relire(RuntimeError("quota"))
        self.assertEqual((len(rep["ordres"]), trace["erreur"]), (1, "relecture : quota"))  # comme avant la relecture
        rep, trace, _ = self.relire({"objections": [self.OBJECTION]}, RuntimeError("quota"))
        self.assertEqual((rep["decision"], rep["ordres"]), ("erreur", []))  # contesté et sans réponse : rien ne passe
        rep, _, _ = self.relire({"objections": []}, RuntimeError("quota"), refus=["NVDA : non autorisé"])
        self.assertEqual(len(rep["ordres"]), 1)

    def test_dates_recalculees_par_le_bot(self):
        jour = date(2026, 10, 1)  # un jeudi
        lire = lambda t: reveil.dates_douteuses({"ordres": [ordre_rep(raison=t)]}, jour)
        for faux in ("Résultats attendus le 29/10, soit 7 jours avant la fin du challenge le 08/10.",  # l'erreur vue ailleurs
                     "Résultats attendus le 24/09.", "Résultats mardi 29/10.", "Résultats le 2026-10-29, dans 7 jours.",
                     "Catalyseur dans 3 semaines (le 5 octobre).", "Dividende le 31/11.", "Accord signé le 1er sept., il y a 5 jours."):
            self.assertEqual(len(lire(faux)), 1, faux)
        for juste in ("Résultats attendus jeudi 29/10, dans 4 semaines.", "Résultats publiés le 24/09, meilleurs qu'attendu.",
                      "Ils étaient attendus le 24/09.", "Prévision de 5 % dans 3 mois, portée par les résultats du 27/01.",
                      "Répartition 50/50, PER de 12,5 ; 2 majeurs clients.", "Résultats le 08/10, dans 5 jours.", "", None):
            self.assertEqual(lire(juste), [], juste)
        self.assertIn("jeudi, dans 28 jours", lire("Résultats le 2026-10-29, dans 7 jours.")[0]["preuve"])

    def test_une_date_fausse_revient_a_l_agent(self):
        appels = []

        def demander(prompt, schema=None, systeme=None):
            appels.append(prompt)
            return {"objections": [], "non_verifie": ""} if systeme == reveil.SYSTEME_CRITIQUE else {"decision": "rien", "ordres": []}
        premiere = {"decision": "ordres", "ordres": [ordre_rep(raison="Résultats attendus le 24/09.")]}
        rep, trace, _ = reveil.relire(self.PROMPT, premiere, [], list(TYPES), {"AAPL": 190}, demander, date(2026, 10, 1))
        self.assertEqual((len(appels), rep["ordres"], trace["objections"][0]["sujet"]), (2, [], "moment"))
        self.assertIn("passé depuis 7 jours", appels[1])


class TestProchainsReveils(unittest.TestCase):
    def test_date_du_rendez_vous_controlee(self):
        lire = lambda d: reveil.rendez_vous({"rendez_vous": {"date": d, "raison": "résultats"}}, date(2027, 1, 4))
        self.assertEqual(lire("2027-01-28"), {"date": "2027-01-28", "raison": "résultats"})
        for non in (None, "", "bientôt", "2027-01-04", "2026-12-01", "2028-01-28", "2027-02-31"):
            self.assertIsNone(lire(non), non)
        self.assertIsNone(reveil.rendez_vous({}, date(2027, 1, 4)))

    def test_reveille_le_jour_dit_et_ne_se_perd_pas(self):
        etat = {"rendez_vous": {"2 Value": {"date": "2027-01-30", "raison": "résultats"}}}
        lire = lambda quand: bot.file_du_jour(etat, datetime.fromisoformat(quand), {}, ["2 Value"])
        self.assertEqual(lire("2027-01-29T12:00:00"), {})
        attendu = {"2 Value": ["Rendez-vous du 2027-01-30, que tu as fixé : résultats"]}
        self.assertEqual(lire("2027-02-01T09:00:00"), attendu)  # fixé un samedi : le jour de Bourse suivant
        self.assertEqual(etat["rendez_vous"], {})
        self.assertEqual(lire("2027-02-02T09:00:00"), attendu)  # quota ou budget atteint : reporté

    def test_l_agent_sait_quand_il_sera_reveille(self):
        v = [{"date": d, "montant_eur": "500"} for d in ("2027-04-01", "2027-05-01", "2027-06-01")]
        lire = lambda jour, candidats=False: reveil.prochains_reveils(v, None, 5.0, candidats, jour)
        t = lire(date(2027, 4, 1))
        self.assertIn("le 2027-05-03, pour placer le versement de 500 € du 2027-05-01", t)  # le 1er mai est un samedi
        self.assertIn("bouge d'au moins 5 %", t)
        self.assertNotIn("petite société", t)
        self.assertIn("petite société", lire(date(2027, 4, 1), True))
        self.assertNotIn("versement", lire(date(2027, 6, 1)))  # plus rien de prévu


class TestReveilSynchrone(unittest.TestCase):
    def test_github_actions_met_en_attente_sans_processus(self):
        journal, file = {}, {"2 Value": ["e"]}
        cfg = dict(bot.CONFIG_DEFAUT)
        with mock.patch.dict("os.environ", {"BOT_REVEIL_SYNCHRONE": "1"}), \
                mock.patch.object(bot, "reveil_en_cours", return_value=False), \
                mock.patch.object(bot.subprocess, "Popen") as popen:
            bot.lancer_reveil(file, journal, MAINTENANT, cfg)
        popen.assert_not_called()
        self.assertEqual(bot.A_REVEILLER.pop(), ("2 Value", ["e"]))
        self.assertEqual(file, {})
        self.assertEqual(len(journal["par_profil"]["2 Value"]), 1)  # compté dans les quotas

class TestPrevisions(unittest.TestCase):
    def test_previsions_des_ordres_acceptes(self):
        rep = {"ordres": [{"ticker": "qqq", "prevision_3m_pct": 4, "bas_pct": 12, "haut_pct": -6},
                          {"ticker": "SOXX", "prevision_3m_pct": 5, "bas_pct": None, "haut_pct": 9},
                          {"ticker": "VTV", "prevision_3m_pct": 1, "bas_pct": -2, "haut_pct": 3}]}
        p = reveil.previsions(rep, [{"ticker": "QQQ"}, {"ticker": "SOXX"}])
        self.assertEqual(p, {"QQQ": {"prevu_3m_pct": 4, "bas_pct": -6, "haut_pct": 12}})

    def test_schema_demande_la_prevision(self):
        o = reveil.schema(["ACHAT_MARCHE"])["properties"]["ordres"]["items"]
        self.assertIn("prevision_3m_pct", o["required"])


if __name__ == "__main__":
    unittest.main()
