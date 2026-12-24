import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import calendrier  # noqa: E402

t = datetime.fromisoformat


class TestCalendrier(unittest.TestCase):
    def test_seances(self):
        for jour, attendu in [("2026-12-23", ["09:00-22:00"]),
                              ("2026-12-24", ["09:00-14:05", "15:30-19:00"]),  # deux demi-séances
                              ("2026-12-25", []), ("2026-12-26", []), ("2027-01-01", []),
                              ("2027-01-18", ["09:00-17:30"]),   # New York fermé
                              ("2027-03-15", ["09:00-21:00"]),   # New York déjà à l'heure d'été
                              ("2027-03-29", ["15:30-22:00"])]:  # lundi de Pâques : Paris fermé
            self.assertEqual([f"{d:%H:%M}-{f:%H:%M}" for d, f in calendrier.seances(date.fromisoformat(jour))], attendu, jour)

    def test_prochain_passage(self):
        for quand, bilan, file, attendu in [
                ("2026-12-28T11:07+01:00", "2026-12-27", False, "2026-12-28T11:07+01:00"),  # Paris ouvert
                ("2026-12-28T22:15+01:00", "2026-12-27", False, "2026-12-28T22:15+01:00"),  # relevé de la clôture
                ("2026-12-28T22:25+01:00", "2026-12-27", False, "2026-12-28T22:30+01:00"),  # bilan du soir
                ("2026-12-28T22:40+01:00", "2026-12-28", True, "2026-12-28T22:40+01:00"),   # un agent attend son réveil
                ("2026-12-28T22:40+01:00", "2026-12-28", False, "2026-12-29T09:00+01:00"),
                ("2026-12-29T00:10+01:00", "2026-12-28", True, "2026-12-29T09:00+01:00"),
                ("2026-12-25T10:00+01:00", "2026-12-24", True, "2026-12-25T22:30+01:00"),   # Noël : les nouvelles seulement
                ("2026-12-26T22:45+01:00", "2026-12-26", True, "2026-12-27T22:30+01:00"),
                ("2027-01-03T22:45+01:00", "2027-01-03", False, "2027-01-04T09:00+01:00")]:  # le vrai départ
            self.assertEqual(calendrier.prochain_passage(t(quand), "22:30", bilan, file), t(attendu), quand)


if __name__ == "__main__":
    unittest.main()
