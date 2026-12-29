import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402
import compta  # noqa: E402

MAINTENANT = datetime(2026, 12, 18, 15, 30)


def ordre(**kw):
    base = {"id": "1", "cree_le": "2026-12-18", "profil": "5 Momentum", "type": "ACHAT_LIMITE",
            "ticker": "BTC-EUR", "quantite": "", "montant_eur": "50", "seuil_eur": "80000",
            "expire_le": "", "statut": "ouvert", "raison": "test"}
    base.update(kw)
    return base


class TestOrdres(unittest.TestCase):
    def run_ordres(self, ordres, prix):
        cours = {"BTC-EUR": {"cours_eur": prix}}
        return bot.traiter_ordres(ordres, cours, 0.5, MAINTENANT)

    def test_achat_limite_declenche(self):
        o = [ordre()]
        ex = self.run_ordres(o, 79000)
        self.assertEqual(len(ex), 1)
        self.assertEqual(o[0]["statut"], "execute")
        self.assertAlmostEqual(ex[0]["montant_eur"], 50, places=1)
        self.assertAlmostEqual(ex[0]["frais_eur"], 0.25, places=2)

    def test_quantite_negative_refusee(self):
        o = [ordre(type="VENTE_MARCHE", quantite="-2", montant_eur="", seuil_eur="")]
        self.assertEqual(self.run_ordres(o, 79000), [])  # sinon une « vente » de -2 crée des titres
        self.assertEqual(o[0]["statut"], "erreur_quantite")

    def test_achat_limite_pas_touche(self):
        o = [ordre()]
        self.assertEqual(self.run_ordres(o, 81000), [])
        self.assertEqual(o[0]["statut"], "ouvert")

    def test_stop_loss(self):
        o = [ordre(type="STOP_LOSS", quantite="0.001", montant_eur="", seuil_eur="75000")]
        ex = self.run_ordres(o, 74000)
        self.assertEqual(ex[0]["operation"], "Vente")
        self.assertEqual(ex[0]["quantite"], 0.001)

    def test_vente_limite_et_achat_stop(self):
        o = [ordre(type="VENTE_LIMITE", quantite="0.001", seuil_eur="90000"),
             ordre(id="2", type="ACHAT_STOP", seuil_eur="90000")]
        self.assertEqual(len(self.run_ordres(o, 91000)), 2)

    def test_au_marche_sans_seuil(self):
        o = [ordre(type="ACHAT_MARCHE", seuil_eur="")]
        self.assertEqual(len(self.run_ordres(o, 123)), 1)

    def test_expire(self):
        o = [ordre(expire_le="2026-12-17")]
        self.assertEqual(self.run_ordres(o, 1), [])
        self.assertEqual(o[0]["statut"], "expire")

    def test_ordre_ferme_ignore(self):
        o = [ordre(statut="execute")]
        self.assertEqual(self.run_ordres(o, 1), [])

    def test_seuil_virgule(self):
        o = [ordre(seuil_eur="80 000,5")]
        self.assertEqual(len(self.run_ordres(o, 80000)), 1)


class TestBourseFermee(unittest.TestCase):
    def ouverte(self, ticker, jour_cours, quand):
        return bot.bourse_ouverte(ticker, jour_cours, datetime.fromisoformat(quand))

    def test_horaires(self):
        for ticker, jour, quand, attendu in [
            ("VTV", "2026-12-18", "2026-12-21T09:35+01:00", False),    # matin à Paris : dernier cours de vendredi
            ("VTV", "2026-12-21", "2026-12-21T15:45+01:00", True),
            ("SOXX", "2026-12-21", "2026-12-21T22:33+01:00", False),   # après la clôture
            ("VTV", "2027-03-15", "2027-03-15T14:45+01:00", True),     # New York passe à l'heure d'été avant Paris
            ("BRK-B", "2026-12-21", "2026-12-21T21:33+01:00", True),
            ("DCAM.PA", "2026-12-21", "2026-12-21T09:35+01:00", True),
            ("DCAM.PA", "2026-12-21", "2026-12-21T17:30+01:00", False),
            ("DCAM.PA", "2026-12-31", "2027-01-01T10:00+01:00", False),  # férié
            ("DCAM.PA", None, "2026-12-21T10:00+01:00", False),
            ("DCAM.PA", "2026-12-24", "2026-12-24T14:10+01:00", False),  # demi-séance
            ("VTV", "2026-12-24", "2026-12-24T19:05+01:00", False),
            ("BTC-EUR", "2026-12-20", "2026-12-20T03:00+01:00", True)]:
            with self.subTest(ticker=ticker, quand=quand):
                self.assertEqual(self.ouverte(ticker, jour, quand), attendu)

    def test_achat_attend_la_vente_qui_le_finance(self):
        comptes = compta.calculer_comptes(["5 Momentum"], [{"date": "2026-12-18", "montant_eur": "100"}], [
            {"date_heure": "2026-12-18T16:00:00", "ordre_id": "0", "profil": "5 Momentum", "operation": "Achat", "ticker": "VTV",
             "quantite": "1", "cours_eur": "99", "montant_eur": "99", "frais_eur": "0.5", "enveloppe": "CTO"}], date(2026, 12, 21))
        ordres = [ordre(id="v", type="VENTE_MARCHE", ticker="VTV", quantite="1", montant_eur="", seuil_eur=""),
                  ordre(id="a", type="ACHAT_MARCHE", ticker="DCAM.PA", montant_eur="50", seuil_eur="", expire_le="2026-12-18")]
        cours = {"VTV": {"cours_eur": 101}, "DCAM.PA": {"cours_eur": 6}}
        self.assertEqual(bot.traiter_ordres(ordres, cours, 0.5, MAINTENANT, comptes, {"VTV"}), [])
        self.assertEqual([o["statut"] for o in ordres], ["ouvert", "ouvert"])
        ex = bot.traiter_ordres(ordres, cours, 0.5, MAINTENANT, comptes)
        self.assertEqual([(e["ticker"], e["cours_eur"]) for e in ex], [("VTV", 101), ("DCAM.PA", 6)])


class TestAlertes(unittest.TestCase):
    def test_alerte_une_fois_par_jour(self):
        cours = {"BTC-EUR": {"cours_eur": 94, "cloture_veille_eur": 100}}
        deja = set()
        self.assertEqual(len(bot.detecter_alertes(cours, 5, deja, MAINTENANT)), 1)
        self.assertEqual(bot.detecter_alertes(cours, 5, deja, MAINTENANT), [])

    def test_pas_de_nouvelle_alerte_apres_minuit_pour_la_meme_seance(self):
        cours = {"MU": {"cours_eur": 94, "cloture_veille_eur": 100, "jour": MAINTENANT.date().isoformat()}}
        deja = set()
        self.assertEqual(len(bot.detecter_alertes(cours, 5, deja, MAINTENANT)), 1)
        self.assertEqual(bot.detecter_alertes(cours, 5, deja, MAINTENANT + timedelta(hours=10)), [])

    def test_pas_d_alerte_sous_le_seuil(self):
        cours = {"BTC-EUR": {"cours_eur": 97, "cloture_veille_eur": 100}}
        self.assertEqual(bot.detecter_alertes(cours, 5, set(), MAINTENANT), [])


if __name__ == "__main__":
    unittest.main()
