"""Quand les Bourses cotent : Paris et New York, jours fériés et demi-séances compris.

Dates officielles lues le 24/12/2026 : https://www.nyse.com/trade/hours-calendars et
https://live.euronext.com/en/resources/trading-hours-holidays (heures d'une demi-séance : annexe de fin d'année d'Euronext).
shortcut: Paris n'est connu que jusqu'à fin 2027 et New York jusqu'à fin 2028. Au-delà, tout jour de semaine compte comme ouvert
(le bot passe pour rien, il ne rate rien) : ajouter l'année suivante chaque décembre.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

PARIS, NEW_YORK = "Europe/Paris", "America/New_York"
HEURES = {PARIS: (time(9), time(17, 30), time(14, 5)), NEW_YORK: (time(9, 30), time(16), time(13))}  # ouverture, clôture, clôture d'une demi-séance
FERMES = {
    PARIS: {"2026-12-25", "2027-01-01", "2027-03-26", "2027-03-29"},
    NEW_YORK: {"2026-12-25",
               "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
               "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04", "2028-09-04", "2028-11-23", "2028-12-25"},
}
DEMI = {PARIS: {"2026-12-24", "2026-12-31", "2027-12-24", "2027-12-31"},
        NEW_YORK: {"2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"}}
APRES_CLOTURE = timedelta(minutes=20)  # Yahoo a un quart d'heure de retard : un dernier passage relève la clôture


def seance(bourse: str, jour: date) -> tuple[datetime, datetime] | None:
    """(ouverture, clôture) de cette Bourse ce jour-là, ou None si elle est fermée."""
    if jour.weekday() > 4 or jour.isoformat() in FERMES[bourse]:
        return None
    debut, fin, demi = HEURES[bourse]
    fuseau = ZoneInfo(bourse)
    return datetime.combine(jour, debut, fuseau), datetime.combine(jour, demi if jour.isoformat() in DEMI[bourse] else fin, fuseau)


def seances(jour: date) -> list[tuple[datetime, datetime]]:
    """Les moments de ce jour où au moins une des deux Bourses cote, à l'heure de Paris, dans l'ordre et sans chevauchement."""
    out = []
    for debut, fin in sorted(tuple(h.astimezone(ZoneInfo(PARIS)) for h in s) for b in HEURES if (s := seance(b, jour))):
        if out and debut <= out[-1][1]:
            out[-1] = (out[-1][0], max(fin, out[-1][1]))
        else:
            out.append((debut, fin))
    return out


def prochain_passage(maintenant: datetime, heure_bilan: str, dernier_bilan: str, reveil_en_file: bool = False) -> datetime:
    """Le prochain moment où un passage sert : une Bourse cote, le bilan et les nouvelles du soir (tous les jours) sont à faire,
    ou un agent attend encore son réveil un soir de Bourse. `maintenant` si c'est le cas tout de suite."""
    ici = maintenant.astimezone(ZoneInfo(PARIS))
    jour = ici.date()
    bilan = lambda j: datetime.combine(j, time.fromisoformat(heure_bilan), ZoneInfo(PARIS))  # noqa: E731
    if (any(d <= ici <= f + APRES_CLOTURE for d, f in seances(jour)) or (ici >= bilan(jour) and dernier_bilan != jour.isoformat())
            or (reveil_en_file and seances(jour) and ici >= seances(jour)[0][0])):
        return maintenant
    jours = [jour + timedelta(days=n) for n in range(3)]
    return min(t for j in jours for t in [bilan(j), *(d for d, _ in seances(j))] if t > ici)
