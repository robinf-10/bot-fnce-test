import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402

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


class TestAlertes(unittest.TestCase):
    def test_alerte_une_fois_par_jour(self):
        cours = {"BTC-EUR": {"cours_eur": 94, "cloture_veille_eur": 100}}
        deja = set()
        self.assertEqual(len(bot.detecter_alertes(cours, 5, deja, MAINTENANT)), 1)
        self.assertEqual(bot.detecter_alertes(cours, 5, deja, MAINTENANT), [])

    def test_pas_d_alerte_sous_le_seuil(self):
        cours = {"BTC-EUR": {"cours_eur": 97, "cloture_veille_eur": 100}}
        self.assertEqual(bot.detecter_alertes(cours, 5, set(), MAINTENANT), [])


if __name__ == "__main__":
    unittest.main()
