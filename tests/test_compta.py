import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402
import compta  # noqa: E402

VERSEMENTS = [{"date": "2026-12-18", "montant_eur": "400"}, {"date": "2027-01-01", "montant_eur": "100"}]


def ex(profil="1 Passif", op="Achat", ticker="CW8.PA", q="0.5", cours="600", montant="300",
       frais="1.5", quand="2026-12-18T15:00:00+01:00"):
    return {"date_heure": quand, "ordre_id": "x", "profil": profil, "operation": op, "ticker": ticker,
            "quantite": q, "cours_eur": cours, "montant_eur": montant, "frais_eur": frais}


class TestComptes(unittest.TestCase):
    def test_versements_et_achat_vente(self):
        execs = [ex(), ex(op="Vente", q="0.25", cours="700", montant="175", frais="0.88")]
        c = compta.calculer_comptes(["1 Passif", "2 Value"], VERSEMENTS, execs, date(2026, 12, 31))
        # 400 − (300 + 1,5) + (175 − 0,88) ; 31,4 % × (174,12 − 150,75) d'impôt dû, payé le 15/09/2027
        self.assertAlmostEqual(c["1 Passif"]["liquidite"], 272.62)
        self.assertAlmostEqual(c["1 Passif"]["impots"], 7.34)
        for jour, liquidite in ((date(2027, 9, 14), 372.62), (date(2027, 9, 15), 365.28)):  # + versement de janvier
            self.assertAlmostEqual(compta.calculer_comptes(["1 Passif"], VERSEMENTS, execs, jour)
                                   ["1 Passif"]["liquidite"], liquidite)
        self.assertAlmostEqual(c["1 Passif"]["positions"]["CW8.PA"]["quantite"], 0.25)
        self.assertEqual(c["2 Value"]["liquidite"], 400)  # versement de janvier pas encore arrivé

    def test_resume_au_cours_du_moment(self):
        c = compta.calculer_comptes(["1 Passif"], VERSEMENTS, [ex()], date(2027, 1, 2))
        resume, positions = compta.lignes_comptes(c, {"CW8.PA": 620})
        self.assertEqual(resume[0]["total_eur"], 198.5 + 310)
        self.assertEqual(positions[0]["plus_value_eur"], 310 - 301.5)


class TestPocheEtImpots(unittest.TestCase):
    V = [{"date": "2026-12-18", "montant_eur": "400"}, {"date": "2027-01-01", "montant_eur": "500"}]

    def test_part_pea_des_versements_apres_le_depart(self):
        c = compta.calculer_comptes(["1 Passif", "1 Passif (jumeau)"], self.V, [], date(2027, 1, 2),
                                    {"1 Passif": 40}, "2027-01-01")
        for p in c.values():
            self.assertAlmostEqual(p["pea"]["liquidite"], 200)
            self.assertAlmostEqual(p["liquidite"], 700)

    def test_vente_en_pea_sans_impot(self):
        a = dict(ex(quand="2027-01-05T10:00:00+01:00"), enveloppe="PEA", ticker="DCAM.PA")
        v = dict(a, operation="Vente", montant_eur="400", frais_eur="2")
        c = compta.calculer_comptes(["1 Passif"], self.V, [a, v], date(2027, 2, 1), {"1 Passif": 100}, "2027-01-01")
        self.assertEqual(c["1 Passif"]["impots"], 0)
        self.assertAlmostEqual(c["1 Passif"]["pea"]["liquidite"], 500 - 301.5 + 398)

    def test_perte_dans_l_annee_rend_l_impot(self):
        a1, a2 = ex(), dict(ex(), ticker="BTC-EUR", ordre_id="y")
        gain = dict(ex(op="Vente", montant="400", frais="0", quand="2027-02-01T10:00:00+01:00"), ordre_id="g")
        perte = dict(ex(op="Vente", ticker="BTC-EUR", montant="201.5", frais="0", quand="2027-03-01T10:00:00+01:00"),
                     ordre_id="p")
        c = compta.calculer_comptes(["1 Passif"], self.V, [a1, a2, gain, perte], date(2027, 4, 1))["1 Passif"]
        self.assertAlmostEqual(c["impots_ordres"]["g"], round(0.314 * 98.5, 2))
        self.assertAlmostEqual(c["impots"], 0)  # 98,5 € de gain moins 100 € de perte : rien à payer
        # perte reportée l'année suivante
        a3 = dict(ex(quand="2028-01-02T10:00:00+01:00"), ordre_id="a3")
        v3 = dict(ex(op="Vente", montant="311.5", frais="0", quand="2028-02-01T10:00:00+01:00"), ordre_id="v3")
        c = compta.calculer_comptes(["1 Passif"], self.V, [a1, a2, gain, perte, a3, v3], date(2028, 3, 1))["1 Passif"]
        self.assertAlmostEqual(c["impots_ordres"]["v3"], round(0.314 * (10 - 1.5), 2))

    def test_pea_refuse_un_titre_non_eligible(self):
        c = compta.calculer_comptes(["1 Passif"], self.V, [], date(2027, 1, 2), {"1 Passif": 50}, "2027-01-01")
        self.assertEqual(compta.verifier_ordre(c, "1 Passif", "Achat", "NVDA", 1, 100, "PEA"), "erreur_pea")
        self.assertIsNone(compta.verifier_ordre(c, "1 Passif", "Achat", "DCAM.PA", 1, 100, "PEA"))
        self.assertEqual(compta.verifier_ordre(c, "1 Passif", "Achat", "DCAM.PA", 1, 300, "PEA"), "erreur_liquidite")

    def test_ordre_pea_du_bot(self):
        c = compta.calculer_comptes(["1 Passif"], self.V, [], date(2027, 1, 4), {"1 Passif": 40}, "2027-01-01")
        o = bot.ordre_pea_du_bot("1 Passif", c["1 Passif"], date(2027, 1, 4), dict(bot.CONFIG_DEFAUT))
        self.assertEqual((o[0]["enveloppe"], o[0]["ticker"], o[0]["montant_eur"]), ("PEA", "DCAM.PA", 199.0))


class TestAppliquer(unittest.TestCase):
    def test_vente_totale_retire_la_ligne(self):
        c = compta.calculer_comptes(["1 Passif"], VERSEMENTS, [ex()], date(2026, 12, 31))
        compta.appliquer(c, ex(op="Vente", q="0.5", montant="300", frais="1.5"))
        self.assertNotIn("CW8.PA", c["1 Passif"]["positions"])


class TestOrdresAvecComptes(unittest.TestCase):
    def ordre(self, **kw):
        o = {"id": "1", "profil": "1 Passif", "type": "ACHAT_LIMITE", "ticker": "CW8.PA", "quantite": "",
             "montant_eur": "300", "seuil_eur": "700", "expire_le": "", "statut": "ouvert", "raison": ""}
        o.update(kw)
        return o

    def run_ordres(self, ordres, execs=()):
        c = compta.calculer_comptes(["1 Passif"], VERSEMENTS, list(execs), date(2026, 12, 18))
        return bot.traiter_ordres(ordres, {"CW8.PA": {"cours_eur": 600}}, 0.5, datetime(2026, 12, 18, 15), c)

    def test_deux_achats_le_second_manque_de_liquidite(self):
        o = [self.ordre(), self.ordre(id="2")]
        self.assertEqual(len(self.run_ordres(o)), 1)
        self.assertEqual([x["statut"] for x in o], ["execute", "erreur_liquidite"])

    def test_vente_sans_position_refusee(self):
        o = [self.ordre(type="STOP_LOSS", quantite="1", montant_eur="")]
        self.assertEqual(self.run_ordres(o), [])
        self.assertEqual(o[0]["statut"], "erreur_position")

    def test_vente_de_ce_qu_on_detient(self):
        o = [self.ordre(type="STOP_LOSS", quantite="0.5", montant_eur="")]
        self.assertEqual(len(self.run_ordres(o, [ex()])), 1)

    def test_profil_inconnu(self):
        o = [self.ordre(profil="Inconnu")]
        self.run_ordres(o)
        self.assertEqual(o[0]["statut"], "erreur_profil")


class TestNotes(unittest.TestCase):
    HISTO = [
        {"date": "2026-12-18", "ticker": "CW8.PA", "cours_eur": "600"},
        {"date": "2026-12-18", "ticker": "BTC-EUR", "cours_eur": "100"},
        {"date": "2026-12-19", "ticker": "CW8.PA", "cours_eur": "606"},   # Référence +1 %
        {"date": "2026-12-19", "ticker": "BTC-EUR", "cours_eur": "110"},  # BTC +10 %
    ]

    def test_achat_note_contre_reference(self):
        n = compta.noter([ex(ticker="BTC-EUR", cours="100")], self.HISTO, "CW8.PA")[0]
        self.assertAlmostEqual(n["note_1j"], 9.0)
        self.assertEqual(n["note_7j"], "")  # pas encore connue

    def test_vente_bonne_si_le_titre_baisse(self):
        histo = self.HISTO[:3] + [{"date": "2026-12-19", "ticker": "BTC-EUR", "cours_eur": "90"}]
        n = compta.noter([ex(op="Vente", ticker="BTC-EUR", cours="100")], histo, "CW8.PA")[0]
        self.assertAlmostEqual(n["note_1j"], 11.0 - 0.5)  # moins les frais de la vente (0,5 %)

    def test_bilan_cite_le_meilleur_coup(self):
        c = compta.calculer_comptes(["10 Alternatif", "Référence MSCI World"], VERSEMENTS, [], date(2026, 12, 19))
        resume, _ = compta.lignes_comptes(c, {})
        notes = compta.noter([ex(profil="10 Alternatif", ticker="BTC-EUR", cours="100")], self.HISTO, "CW8.PA")
        md = compta.bilan_markdown(date(2026, 12, 19), resume, notes)
        self.assertIn("Achat BTC-EUR du 2026-12-18 (+9.00)", md)


if __name__ == "__main__":
    unittest.main()
