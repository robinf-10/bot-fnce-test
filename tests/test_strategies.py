import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402
import strategies  # noqa: E402

LUNDI, MARDI = date(2026, 12, 21), date(2026, 12, 22)
ALT = {"cibles": {"BTC": 0.3, "OR": 0.25, "MONDE": 0.45}, "plafonds": {"BTC": 0.4, "OR": 0.3},
       "rythme": "hebdo", "part_par_achat": 0.25}
COURS = {"BTC": 100.0, "OR": 10.0, "MONDE": 5.0}


def compte(liquidite, **positions):
    return {"liquidite": liquidite, "positions": {t: {"quantite": q, "investi": 0} for t, q in positions.items()}}


class TestStrategies(unittest.TestCase):
    def test_strategies_json_valides(self):
        fichiers = [Path(__file__).resolve().parents[1] / "exemple" / "strategies.json"]
        if bot.STRATEGIES.exists():  # les vraies stratégies, quand le dossier de données est là
            fichiers.append(bot.STRATEGIES)
        for f in fichiers:
            for profil, s in json.loads(f.read_text(encoding="utf-8")).items():
                if not profil.startswith("_"):
                    self.assertIsNone(strategies.valider(s), f"{f.name} : {profil}")

    def test_validation_refuse_l_incoherent(self):
        self.assertIsNotNone(strategies.valider({"cibles": {"A": 0.7, "B": 0.7}, "rythme": "immediat"}))
        self.assertIsNotNone(strategies.valider({"cibles": {"A": 0.5}, "plafonds": {"A": 0.3}, "rythme": "immediat"}))
        self.assertIsNotNone(strategies.valider({"cibles": {"A": 1}, "rythme": "parfois"}))

    def test_immediat_investit_tout_frais_compris(self):
        s = {"cibles": {"MONDE": 0.6, "OR": 0.4}, "rythme": "immediat"}
        o = strategies.ordres_du_jour("1 Passif", s, compte(400), COURS, MARDI, 0.5, 10)
        self.assertEqual([x["ticker"] for x in o], ["MONDE", "OR"])
        cout = sum(x["montant_eur"] * 1.005 for x in o)
        self.assertLessEqual(cout, 400)
        self.assertGreater(cout, 399.9)

    def test_hebdo_seulement_le_lundi_et_par_quart(self):
        self.assertEqual(strategies.ordres_du_jour("10 Alternatif", ALT, compte(400), COURS, MARDI, 0.5, 10), [])
        o = strategies.ordres_du_jour("10 Alternatif", ALT, compte(400), COURS, LUNDI, 0.5, 10)
        self.assertAlmostEqual(sum(x["montant_eur"] for x in o) * 1.005, 100, delta=0.05)

    def test_versement_va_d_abord_a_la_ligne_en_retard(self):
        s = {"cibles": {"MONDE": 0.5, "OR": 0.5}, "rythme": "immediat"}
        o = strategies.ordres_du_jour("1 Passif", s, compte(100, MONDE=20), COURS, MARDI, 0.5, 10)  # MONDE = 100 €
        self.assertEqual([x["ticker"] for x in o], ["OR"])

    def test_plafond_depasse_vente_jusqu_a_la_cible(self):
        # BTC = 500 € sur 1000 € = 50 % > 40 %
        o = strategies.ordres_du_jour("10 Alternatif", ALT, compte(500, BTC=5), COURS, MARDI, 0.5, 10)
        self.assertEqual(o[0]["type"], "VENTE_MARCHE")
        self.assertAlmostEqual(o[0]["quantite"], 2.0)  # revenir à 300 €

    def test_cours_manquant_on_attend(self):
        self.assertEqual(strategies.ordres_du_jour("10 Alternatif", ALT, compte(400), {"BTC": 1}, LUNDI, 0.5, 10), [])

    def test_une_seule_fois_par_jour(self):
        strats = {"1 Passif": {"cibles": {"MONDE": 1.0}, "rythme": "immediat"}}
        comptes, etat = {"1 Passif": compte(400)}, {}
        cours = {"MONDE": {"cours_eur": 5.0}}
        cfg = {"min_ordre_eur": 10}
        self.assertEqual(len(bot.ordres_des_bots(strats, comptes, cours, MARDI, cfg, etat)), 1)
        self.assertEqual(bot.ordres_des_bots(strats, comptes, cours, MARDI, cfg, etat), [])



def exe(op, q, montant, quand="2026-12-18T10:00:00", raison="", profil="6 Small caps news", t="ABC"):
    return {"profil": profil, "ticker": t, "operation": op, "quantite": str(q), "montant_eur": str(montant),
            "frais_eur": "0", "date_heure": quand, "raison": raison}


class TestReequilibrage(unittest.TestCase):
    PRUDENT = {"cibles": {"A": 0.5, "B": 0.5}, "rythme": "immediat", "ecart_max": 0.1}

    def test_sous_l_ecart_rien(self):
        # A = 55 %, B = 45 % : écart de 5 points
        self.assertEqual(strategies.ordres_du_jour("8 Prudent", self.PRUDENT, compte(0, A=55, B=45),
                                                   {"A": 1.0, "B": 1.0}, MARDI, 0.5, 10), [])

    def test_au_dela_vend_et_rachete(self):
        # A = 70 %, B = 30 % : vendre 20 € de A, racheter B avec le produit net
        o = strategies.ordres_du_jour("8 Prudent", self.PRUDENT, compte(0, A=70, B=30), {"A": 1.0, "B": 1.0},
                                      MARDI, 0.5, 10)
        self.assertEqual([(x["type"], x["ticker"]) for x in o], [("VENTE_MARCHE", "A"), ("ACHAT_MARCHE", "B")])
        self.assertAlmostEqual(o[0]["quantite"], 20)
        self.assertLessEqual(o[1]["montant_eur"] * 1.005, 20 * 0.995 + 0.01)


class TestModelesDynamiques(unittest.TestCase):
    N = 300

    def histo(self, _):
        calme = [100 + (i % 2) * 0.5 for i in range(self.N)]  # petite volatilité
        agite = [100 + (i % 2) * 5.0 for i in range(self.N)]  # grande volatilité
        baisse = [200 - i * 0.3 for i in range(self.N)]  # sous sa moyenne mobile
        return {"A": calme, "B": agite, "C": baisse, "R": [10.0] * self.N}

    def test_inverse_volatilite(self):
        st = {"cibles": {"A": 0.5, "B": 0.5}, "rythme": "immediat", "ponderation": "inverse_volatilite"}
        self.assertIsNone(strategies.valider(st))
        s, reeq = strategies.cibles_du_jour(st, compte(0, A=1), date(2027, 2, 10), self.histo)
        self.assertGreater(s["cibles"]["A"], 0.85)  # la ligne calme pèse plus
        self.assertAlmostEqual(sum(s["cibles"].values()), 1.0, places=3)
        self.assertFalse(reeq)  # milieu de mois : argent frais seulement
        self.assertEqual(st["cibles"], {"A": 0.5, "B": 0.5})  # la stratégie d'origine n'est pas modifiée

    def test_filtre_de_tendance_vers_le_refuge(self):
        st = {"cibles": {"A": 0.6, "C": 0.4}, "rythme": "immediat", "filtre_tendance": {"mois": 10, "refuge": "R"}}
        self.assertIsNone(strategies.valider(st))
        s, reeq = strategies.cibles_du_jour(st, compte(0, A=1), date(2027, 3, 1), self.histo)
        self.assertEqual(s["cibles"], {"A": 0.6, "R": 0.4})
        self.assertTrue(reeq)  # 1er jour ouvré du mois : on revend C

    def test_filtre_sans_refuge_garde_des_liquidites(self):
        st = {"cibles": {"A": 0.6, "C": 0.4}, "rythme": "immediat", "filtre_tendance": {"mois": 10}}
        s, _ = strategies.cibles_du_jour(st, compte(0), date(2027, 3, 1), self.histo)
        self.assertEqual(s["cibles"], {"A": 0.6})

    def test_validation_des_modeles(self):
        base = {"cibles": {"A": 1.0}, "rythme": "immediat"}
        self.assertIsNotNone(strategies.valider({**base, "ponderation": "magique"}))
        self.assertIsNotNone(strategies.valider({**base, "filtre_tendance": {"mois": 24}}))
        self.assertIsNotNone(strategies.valider({"univers": ["A"], "garder": 1, "rythme": "immediat",
                                                 "ponderation": "inverse_volatilite"}))


class TestSelection(unittest.TestCase):
    N = 300
    BASE = {"univers": ["A", "B", "C"], "garder": 2, "socle": {"ETF": 0.2}, "plafond_ligne": 0.15,
            "rythme": "immediat"}

    def histo(self, _):
        n = self.N
        return {"A": [100.0] * (n - 1) + [70.0],  # −30 % sous son plus haut, calme ensuite
                "B": [100 + (i % 2) * 8.0 for i in range(n)],  # agité, à son plus haut
                "C": [100 + i * 0.1 for i in range(n)], "ETF": [50.0] * n}  # monte doucement

    def test_socle_plafond_et_decote(self):
        st = dict(self.BASE, score="decote")
        self.assertIsNone(strategies.valider(st))
        s, reeq = strategies.cibles_du_jour(st, compte(1000), date(2027, 3, 1), self.histo)
        self.assertEqual(s["cibles"]["ETF"], 0.2)
        self.assertEqual(s["cibles"]["A"], 0.15)  # 80 % / 2 = 40 %, ramené au plafond de 15 %
        self.assertEqual(s["classement"][0][0], "A")  # la plus loin de son plus haut
        self.assertTrue(reeq)

    def test_faible_volatilite(self):
        top = strategies.scorer(dict(self.BASE, score="faible_volatilite", garder=1), self.histo(None))
        self.assertNotEqual(top[0][0], "B")

    def test_rendement_dividende_dans_la_fourchette(self):
        st = dict(self.BASE, score="rendement_dividende", rendement_min=0.03, rendement_max=0.06)
        top = strategies.scorer(st, self.histo(None), {"A": 0.08, "B": 0.05, "C": 0.035})
        self.assertEqual([t for t, _ in top], ["B", "C"])  # A, à 8 %, est hors fourchette

    def test_validation_socle(self):
        self.assertIsNotNone(strategies.valider(dict(self.BASE, socle={"A": 0.2})))  # dans l'univers
        self.assertIsNotNone(strategies.valider(dict(self.BASE, socle={"ETF": 1.0})))
        self.assertIsNotNone(strategies.valider(dict(self.BASE, score="astrologie")))

    def test_entre_deux_classements_garde_les_lignes_et_le_socle(self):
        s, reeq = strategies.cibles_du_jour(dict(self.BASE, score="decote"), compte(100, A=1, ETF=1),
                                            date(2027, 3, 10), lambda _: self.fail())
        self.assertEqual(s["cibles"], {"ETF": 0.2, "A": 0.15})
        self.assertFalse(reeq)


class TestFiltreDeMarche(unittest.TestCase):
    def histo(self, _):
        n = 300
        return {"A": [100.0] * n, "B": [100.0] * n, "R": [10.0] * n,
                "IDX": [200 - i * 0.3 for i in range(n)]}  # indice sous sa moyenne mobile

    def test_bascule_partielle_vers_le_refuge(self):
        st = {"cibles": {"A": 0.6, "B": 0.4}, "rythme": "immediat",
              "filtre_marche": {"indice": "IDX", "mois": 10, "part": 0.5, "refuge": "R"}}
        self.assertIsNone(strategies.valider(st))
        s, reeq = strategies.cibles_du_jour(st, compte(0, A=1), date(2027, 3, 1), self.histo)
        self.assertEqual(s["cibles"], {"A": 0.3, "B": 0.2, "R": 0.5})
        self.assertTrue(s["marche_risque"])
        self.assertTrue(reeq)

    def test_marche_sain_rien_ne_change(self):
        st = {"cibles": {"A": 0.6, "B": 0.4}, "rythme": "immediat",
              "filtre_marche": {"indice": "A", "mois": 10, "part": 0.5}}
        s, _ = strategies.cibles_du_jour(st, compte(0, A=1), date(2027, 3, 10), self.histo)
        self.assertEqual(s["cibles"], {"A": 0.6, "B": 0.4})
        self.assertFalse(s["marche_risque"])

    def test_validation(self):
        base = {"cibles": {"A": 1.0}, "rythme": "immediat"}
        self.assertIsNotNone(strategies.valider({**base, "filtre_marche": {"indice": "X", "mois": 10, "part": 0}}))
        self.assertIsNotNone(strategies.valider({**base, "filtre_marche": {"mois": 10, "part": 0.5}}))


class TestMomentum(unittest.TestCase):
    MOM = {"univers": ["A", "B", "C"], "garder": 2, "rythme": "immediat"}

    @staticmethod
    def histo(_):
        n = 12 * strategies.JOURS_PAR_MOIS + 1
        return {"A": [100.0] * n + [130.0], "B": [100.0] * n + [90.0], "C": [100.0] * n + [110.0]}

    def test_premier_jour_ouvre(self):
        self.assertTrue(strategies.premier_jour_ouvre(date(2027, 2, 1)))   # lundi 1er
        self.assertTrue(strategies.premier_jour_ouvre(date(2027, 5, 3)))   # le 1er mai 2027 est un samedi
        self.assertFalse(strategies.premier_jour_ouvre(date(2027, 2, 2)))
        self.assertFalse(strategies.premier_jour_ouvre(date(2027, 1, 1)))  # vendredi férié
        self.assertTrue(strategies.premier_jour_ouvre(date(2027, 1, 4)))

    def test_classement_garde_les_meilleurs(self):
        top = strategies.classer(["A", "B", "C"], self.histo(None), 2)
        self.assertEqual([t for t, _ in top], ["A", "C"])
        self.assertEqual(strategies.classer(["A"], {"A": [1.0] * 10}, 1), [])  # historique trop court

    def test_mois_suivant_on_sort_le_perdant(self):
        s, reeq = strategies.cibles_du_jour(self.MOM, compte(0, B=1, C=1), date(2027, 2, 1), self.histo)
        self.assertTrue(reeq)
        o = strategies.ordres_du_jour("5 Momentum", s, compte(0, B=1, C=1), {"A": 50.0, "B": 50.0, "C": 50.0},
                                      date(2027, 2, 1), 0.5, 10, reeq)
        self.assertIn(("VENTE_MARCHE", "B"), [(x["type"], x["ticker"]) for x in o])
        self.assertIn(("ACHAT_MARCHE", "A"), [(x["type"], x["ticker"]) for x in o])

    def test_classement_trimestriel(self):
        trim = dict(self.MOM, mois_entre_classements=3)
        s, reeq = strategies.cibles_du_jour(trim, compte(0, B=1), date(2027, 2, 1), lambda _: self.fail())
        self.assertFalse(reeq)  # février : pas un mois de classement
        s, reeq = strategies.cibles_du_jour(trim, compte(0, B=1), date(2027, 4, 1), self.histo)
        self.assertTrue(reeq)

    def test_en_milieu_de_mois_pas_de_classement(self):
        s, reeq = strategies.cibles_du_jour(self.MOM, compte(0, B=1), date(2027, 2, 10), lambda _: self.fail())
        self.assertEqual((s["cibles"], reeq), ({"B": 0.5}, False))


class TestStops(unittest.TestCase):
    STOPS = {"perte_pct": 0.2, "gain_pct": 0.3, "part_gain": 0.5}

    def test_stop_de_perte(self):
        o = strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=10), [exe("Achat", 10, 100)], [],
                                    {"ABC": 7.9}, MARDI)
        self.assertEqual((o[0]["type"], o[0]["quantite"]), ("VENTE_MARCHE", 10))

    def test_prise_de_benefice_une_seule_fois(self):
        achats = [exe("Achat", 10, 100)]
        o = strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=10), achats, [], {"ABC": 13.5}, MARDI)
        self.assertEqual(o[0]["quantite"], 5)
        deja = achats + [exe("Vente", 5, 67, "2026-12-20T10:00:00", "bot : prise de bénéfice à +30 %")]
        self.assertEqual(strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=5), deja, [],
                                                 {"ABC": 14}, MARDI), [])

    def test_prise_de_benefice_suivante_au_dessus_de_la_precedente(self):
        # vendu la moitié à 13,4 € : la suivante attend 13,4 × 1,3 = 17,42 €, même après un rachat
        hist = [exe("Achat", 10, 100), exe("Vente", 5, 67, "2026-12-20T10:00:00", "bot : prise de bénéfice à +30 %"),
                exe("Achat", 5, 70, "2026-12-21T10:00:00")]
        self.assertEqual(strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=10), hist, [],
                                                 {"ABC": 17}, MARDI), [])
        o = strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=10), hist, [], {"ABC": 17.5}, MARDI)
        self.assertEqual(o[0]["quantite"], 5)

    def test_pas_de_rachat_apres_un_stop_avant_le_classement(self):
        ventes = [exe("Vente", 5, 67, "2027-03-02T10:00:00", "bot : prise de bénéfice à +30 %", t="A")]
        bloques = strategies.bloques_par_stops(ventes, "6 Small caps news", strategies.debut_periode(date(2027, 3, 9)))
        self.assertEqual(bloques, {"A"})
        self.assertEqual(strategies.bloques_par_stops(ventes, "6 Small caps news", date(2027, 4, 1)), set())
        st = {"cibles": {"A": 0.5, "B": 0.5}, "rythme": "immediat"}
        o = strategies.ordres_du_jour("6 Small caps news", st, compte(100, A=25), {"A": 1.0, "B": 1.0}, MARDI,
                                      0.5, 10, bloques={"A"})
        self.assertEqual({x["ticker"] for x in o}, {"B"})

    def test_rien_si_une_vente_est_deja_posee(self):
        posee = [{"profil": "6 Small caps news", "ticker": "ABC", "statut": "ouvert", "type": "STOP_LOSS"}]
        self.assertEqual(strategies.ordres_stops("6 Small caps news", self.STOPS, compte(0, ABC=10),
                                                 [exe("Achat", 10, 100)], posee, {"ABC": 5}, MARDI), [])


class TestFraisFixes(unittest.TestCase):
    T = strategies.fiscalite.TARIF
    S = {"cibles": {t: 1 / 7 for t in "ABCDEFG"}, "rythme": "immediat"}
    PRIX = dict.fromkeys("ABCDEFG", 1.0)

    def montants(self, c, **k):
        return {o["ticker"]: o["montant_eur"] for o in strategies.ordres_du_jour("2 Value", self.S, c, self.PRIX, MARDI, self.T, 100, **k)}

    def test_un_petit_versement_va_aux_lignes_les_plus_en_retard(self):
        # 375 € pour 7 lignes : 53 € chacune, donc rien ; regroupés, ils font 3 ordres
        m = self.montants(compte(375, A=300, B=300, C=300, D=300, E=100, F=80, G=60))
        self.assertEqual(set(m), set("EFG"))
        self.assertTrue(all(x >= 100 for x in m.values()))
        self.assertLessEqual(sum(m.values()) + 3, 375)
        self.assertGreater(sum(m.values()) + 3, 374.9)

    def test_sous_le_minimum_on_attend(self):
        lignes = dict.fromkeys("ABCDEFG", 100)
        self.assertEqual(self.montants(compte(100, **lignes)), {})  # 99 € une fois l'euro payé
        self.assertEqual(list(self.montants(compte(101.5, **lignes)).values()), [100.5])

    def test_le_premier_achat_ouvre_toutes_les_lignes(self):
        # 96 € par ligne : une ligne écartée serait oubliée jusqu'au prochain classement, et sa part dormirait
        m = self.montants(compte(675))
        self.assertEqual(len(m), 7)
        self.assertGreater(sum(m.values()) + 7, 674.9)

    def test_l_argent_d_un_stop_reste_liquide_et_le_plafond_tient(self):
        self.assertLess(sum(self.montants(compte(700), bloques={"A", "B"}).values()), 500)
        s = {"cibles": {"A": 0.3, "B": 0.7}, "plafonds": {"A": 0.4}, "rythme": "immediat"}
        o = strategies.ordres_du_jour("10 Alternatif", s, compte(210, A=60, B=330), self.PRIX, MARDI, self.T, 100)
        self.assertEqual([(x["ticker"], x["montant_eur"]) for x in o], [("A", 179.0)])  # 40 % de 600 €, pas plus

    def test_une_cible_calculee_au_dessus_du_plafond(self):
        s = {"cibles": {"A": 0.5, "B": 0.5}, "plafonds": {"A": 0.3}, "rythme": "immediat"}
        o = strategies.ordres_du_jour("10 Alternatif", s, compte(0, A=400, B=600), self.PRIX, MARDI, self.T, 100)
        self.assertEqual([(x["type"], x["ticker"], x["quantite"]) for x in o], [("VENTE_MARCHE", "A", 100)])  # vers 30 %, jamais -100
        self.assertEqual(strategies.ordres_du_jour("10 Alternatif", s, compte(0, A=310, B=690), self.PRIX, MARDI, self.T, 100)[0]["quantite"], 10)

    def test_en_pea_un_petit_ordre_paie_un_demi_pourcent(self):
        o = strategies.ordres_du_jour("1 Passif", {"cibles": {"A": 1}, "rythme": "immediat"}, compte(50), self.PRIX, MARDI, self.T, 10, enveloppe="PEA")
        self.assertEqual(o[0]["montant_eur"], 49.75)


if __name__ == "__main__":
    unittest.main()
