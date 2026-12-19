"""Résumé d'un passage pour le journal PUBLIC de GitHub Actions : des comptes, jamais de données.

Usage : python scripts/resume_ci.py <code de sortie du bot> <journal du bot>
"""
import csv
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

code = int(sys.argv[1])
journal = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace") if len(sys.argv) > 2 else ""
prix = Path(os.environ["BOT_DONNEES"]) / "data" / "prix.csv"
frais = 0
if prix.exists():
    limite = datetime.now().astimezone() - timedelta(minutes=10)
    with prix.open(encoding="utf-8") as f:
        frais = sum(1 for l in csv.DictReader(f) if datetime.fromisoformat(l["maj"]) >= limite)
manquants = sum(1 for l in journal.splitlines() if l.startswith("[cours]") and "pas de cours" in l)
print(f"passage : {'ok' if code == 0 else 'ÉCHEC'} ; cours reçus : {frais} ; tickers sans cours : {manquants}")
sys.exit(code)
