import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import veille  # noqa: E402

MAINTENANT = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
RSS = b"""<rss><channel>
<item><title>Fed holds rates</title><link>https://ex.com/a</link><pubDate>Fri, 18 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title>Vieux titre</title><link>https://ex.com/b</link><pubDate>Mon, 01 Dec 2026 14:00:00 GMT</pubDate></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Post Reddit</title>
<link href="https://old.reddit.com/x"/><updated>2026-12-18T10:00:00+00:00</updated></entry></feed>"""


class TestVeille(unittest.TestCase):
    def test_flux_rss_et_atom(self):
        rss = veille.lire_flux(RSS, MAINTENANT)
        self.assertEqual(len(rss), 1)
        self.assertIn("Fed holds rates", rss[0])
        self.assertIn("old.reddit.com", veille.lire_flux(ATOM, MAINTENANT)[0])
        self.assertEqual(veille.lire_flux(b"pas du xml", MAINTENANT), [])
        self.assertEqual(veille.lire_flux(None, MAINTENANT), [])

    def test_depots_sec_recents_et_filtres(self):
        sub = {"filings": {"recent": {
            "form": ["4", "8-K", "10-Q", "8-K"],
            "filingDate": ["2026-12-17", "2026-12-16", "2026-11-30", "2026-10-01"],
            "primaryDocDescription": ["", "Résultats", "Trimestriel", "Ancien"],
            "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3", "0001-26-4"],
            "primaryDocument": ["a.xml", "b.htm", "c.htm", "d.htm"]}}}
        l = veille.depots_recents(sub, 320193, MAINTENANT)
        self.assertEqual(len(l), 1)  # le formulaire 4 est ignoré, le 10-Q a plus de 14 jours
        self.assertIn("edgar/data/320193/0001262/b.htm", l[0])

    def test_candidats_avec_annonce_officielle(self):
        def sub_sec(items, jour="2026-12-17"):
            return json.dumps({"filings": {"recent": {"form": ["4", "8-K"], "filingDate": [jour, jour], "items": ["", items],
                                                     "accessionNumber": ["1-1", "1-2"], "primaryDocument": ["a", "b.htm"]}}}).encode()
        pages = {1: sub_sec("1.01,9.01"), 2: sub_sec("5.02"), 3: sub_sec("2.02", "2026-11-01"), 4: b"pas du json"}
        cotes = [{"symbol": t, "regularMarketVolume": v, "averageDailyVolume3Month": 100, "marketCap": 9e8}
                 for t, v in (("A", 300), ("B", 300), ("C", 300), ("D", 300), ("E", 100), ("F", 300))]
        with mock.patch("veille.time.sleep"):
            r = veille.candidats(cotes, {"A": 1, "B": 2, "C": 3, "D": 4, "E": 1}, MAINTENANT,
                                 lire=lambda url: pages[int(url[-6])])
        # B : départ d'un dirigeant ; C : trop vieux ; D : illisible ; E : volume normal ; F : inconnu de la SEC
        self.assertEqual([(c["ticker"], c["sujet"]) for c in r], [("A", "accord important")])

    def test_action_us(self):
        self.assertTrue(veille.est_action_us("MSFT"))
        self.assertTrue(veille.est_action_us("BRK-B"))
        self.assertFalse(veille.est_action_us("DCAM.PA"))
        self.assertFalse(veille.est_action_us("BTC-EUR"))


if __name__ == "__main__":
    unittest.main()
