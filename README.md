# Bot de portefeuilles fictifs

> **Argent fictif uniquement.** Ce projet est un terrain d'entraînement : aucun ordre réel n'est
> jamais passé, et rien ici n'est un conseil d'investissement.

Un bot qui fait vivre des portefeuilles d'investissement **fictifs**, chacun suivant une doctrine
(passif, value, momentum, prudent…), pour comparer ce qui marche contre un indice de référence.

- **Ce repo (public)** : le moteur.
- **Un repo privé de données** : les comptes, les ordres, les stratégies, les fiches des agents et le labo.
  Le bot le lit dans le dossier donné par `BOT_DONNEES`.

## Un passage

1. Comptes de chaque profil, recalculés depuis `data/versements.csv` et `data/executions.csv`.
2. Cours Yahoo Finance (`yfinance`, sans clé API), convertis en euros.
3. **Bots de profil** (`strategies.json`), une fois par jour ouvré après 9h30 :
   - `cibles` : poids fixes, achats `immediat` ou `hebdo`, `plafonds`, rééquilibrage au-delà de `ecart_max` ;
   - `univers` + `garder` : chaque mois, les N meilleurs sur 6 et 12 mois à poids égal ;
   - `stops` (à chaque passage) : vente à −`perte_pct`, vente de `part_gain` à +`gain_pct`.
4. Exécution des ordres de `data/ordres.csv` (frais : 1 € par ordre en compte-titres, au plus 0,5 % en PEA, 1,49 % pour une cryptomonnaie, 1 % de change au-delà de 1 000 € par mois). Un achat sans liquidité ou une vente
   sans position est refusé.
5. Alertes sur les mouvements de plus de 5 % dans la journée.
6. **Réveil sur exception** : quand un ordre ou une alerte concerne un profil piloté par un agent,
   `claude -p` est appelé pour ce seul profil. Il reçoit sa fiche, sa situation et son carnet
   (`data/carnets/`, ses notes des réveils précédents), et répond en JSON. Chaque ordre proposé est vérifié
   avant d'être ajouté (liquidité, position, titres de sa doctrine, pas de rachat d'un titre vendu depuis
   moins de 7 jours). Quotas : 2 par profil et par jour, 12 au total ; 8 ordres au plus par réveil.
   **Prochains réveils** : l'agent lit ce qui le réveillera ensuite (versement, seuil d'alerte, ordre à seuil) et peut se fixer un seul rendez-vous,
   dans les 100 jours (`rendez_vous` dans l'état). Comme le versement, il est reporté tant que l'agent ne l'a pas eu.
   **ETF de la Référence** : permis à chaque agent dans sa poche PEA seulement, sans enquête ni plafond, car les bots jumeaux y mettent tout leur PEA.
   **Essaie, vérifie, corrige** : si l'agent propose des ordres, un relecteur neuf, qui ne voit que les ordres et le
   dossier (pas les raisons), cherche à les démolir. L'agent répond une seule fois : il garde, réduit ou annule, sans
   pouvoir ajouter un titre ni un montant. Tout est gardé dans la colonne `relecture` de `data/reveils.csv`.
   **Enquête obligatoire** : un achat est refusé si l'agent n'a pas ouvert le dossier du titre avec l'outil `societe`
   (le serveur note chaque dossier ouvert). Sans outils, donc en mode `econome`, il ne peut pas acheter.
   **Journal de réflexion** (`data/reflexions.jsonl`) : ce qui a déclenché la décision, les faits et leur source, l'option
   écartée, ce qui ferait changer d'avis. C'est l'explication de l'agent, à comparer plus tard au résultat.
   `etapes` y garde qui a travaillé, à quelle heure, et la fiche de chaque enquêteur (agents et mixtes) ; rien ne s'en sert pour décider.
   **Modes** (`reveils_mode`, ou `python bot.py --mode complet|econome|arret`) :
   - `complet` : l'agent enquête en lecture seule : recherche web, pages d'une liste de sites financiers,
     et `outils_mcp.py` (`societe` : dossier d'un titre, écrit par `dossiers.py` : valorisation, cours
     passés, fréquence de réussite, comptes annuels de la SEC avec leur date de dépôt ; `filtre` : titres du projet selon des critères ;
     `actualites` : un mot ou une société dans les titres du soir de tout le marché).
     Ni terminal, ni écriture de fichier.
   - `econome` : sans outils, petit modèle (`reveils_modele_econome`) ; `arret` : aucun réveil.
   - Garde-fou : au-delà de `reveils_budget_jour_usd` dépensés dans la journée, passage en `econome` ;
     au double, `arret` jusqu'au lendemain. Chaque réveil est plafonné à `reveils_budget_reveil_usd`.
   - Limite de l'abonnement Claude atteinte : le réveil revient en file, même pour le jour de Bourse suivant, son quota est rendu et
     aucun réveil ne part pendant une heure. Pour un mixte, les ordres de l'algo passent sans avis.
   - `reveils_econome_semaine` ("08:00-19:00") : en semaine sur cette plage, `complet` devient `econome`.
   **Garde-fous sans IA** :
   - `arret_general` (`true`) : plus aucun ordre ni réveil, algos compris, dès le passage suivant ; cours, comptes et bilan continuent.
   - `plafond_ligne_pct` (`{"2 Value": 15}`) : un achat d'agent qui ferait dépasser cette part du compte à une ligne est refusé
     (les deux poches et les achats en attente comptent ; les ETF des écuries sont exceptés).
   - un cours multiplié ou divisé par plus de 4 depuis la veille est écarté : ni ordre, ni alerte. La ligne garde son dernier cours connu.
   - un titre dont Yahoo ne donne pas la devise n'a pas de cours : il attend, au lieu d'être compté en euros.
   - une division d'actions est notée dans `data/divisions.csv` (`date, ticker, ratio`) : les exécutions, cours et dividendes d'avant sont
     convertis à la lecture, sans toucher aux fichiers ; les ordres ouverts sont convertis une fois. Cours divisés sans annonce : le titre attend.
   - si les ventes d'un algo rapportent moins que prévu, son dernier achat est réduit à ce qui reste, au lieu d'être refusé.
7. Le soir (22h30) : relevé des cours, note de chaque décision contre la Référence à 1, 7, 30, 90, 180 et 365 jours,
   `data/bilan.md`, actualités Yahoo par ticker. Si `profil_candidats` est réglé, le bot cherche les petites valeurs
   américaines en forte hausse qu'un dépôt SEC récent explique (`data/candidats.json`) et réveille ce profil.
8. `git push` des données vers le repo privé.

**Bots jumeaux** : chaque profil piloté par un agent a un témoin, « <profil> (jumeau) », qui joue sans IA
la stratégie de base de son écurie (`ecuries.json`) avec les mêmes versements, depuis `mesure_depuis`. Ce
jour-là, à `heure_demarrage`, chaque agent est réveillé une fois pour investir sa liquidité.

**Liste large** (`univers_direct.json` dans les données, dès sa date `depuis`) : les actions achetables par l'agent, son jumeau et son
mixte, la même pour les trois. L'agent la trie avec l'outil `filtre` ; ses cours sont relevés à part, une fois par heure (`prix_marche.csv`).

**Mixte** (`mixte.py`, à partir de `mixte_depuis`) : « <profil> (mixte) » part d'une copie du compte du jumeau et joue la même
stratégie, mais un agent examine chaque ordre avant son départ. Il confirme, réduit, reporte ou bloque ; un frein doit
citer un fait daté et sa source. L'argent d'un achat freiné reste réservé à ce titre, que l'algo repropose à la fin du
frein. Un ordre réduit paie toujours 1 € de frais : l'agent en est prévenu, et sous 10 € l'ordre est retenu en entier. Sans avis au bout de 3 heures,
l'ordre passe tel quel. Les stops ne sont pas freinables.
Chaque avis est gardé dans `data/mixte.csv` pour être noté.

## Ce que ce repo ne contient pas

Les outils de recherche (rejeux depuis 2008, tournoi de variantes, itérations du labo, métriques, rejeu à
l'aveugle, rapport fiscal, document d'étude en PDF, site privé) vivent dans le repo privé de données, avec les
résultats. Ce repo ne garde que ce qui fait tourner le bot.

## Types d'ordres

| type | opération | se déclenche quand |
|---|---|---|
| `ACHAT_LIMITE` | Achat | cours ≤ seuil |
| `ACHAT_STOP` | Achat | cours ≥ seuil |
| `VENTE_LIMITE` | Vente | cours ≥ seuil |
| `STOP_LOSS` | Vente | cours ≤ seuil |
| `ACHAT_MARCHE` / `VENTE_MARCHE` | Achat / Vente | au passage suivant où la Bourse du titre est ouverte |

Colonnes de `data/ordres.csv` :
`id, cree_le, profil, type, ticker, quantite, montant_eur, seuil_eur, expire_le, statut, raison, enveloppe`.

**Deux poches par profil** : `enveloppe` = `CTO` (vide = CTO) ou `PEA`. `part_pea_pct` (config, par profil) dit quelle
part des versements datés d'après `pea_depuis` va au PEA ; le PEA n'accepte que les titres éligibles (`erreur_pea`).
Une vente gagnante en CTO retire l'impôt (flat tax, cumul de l'année, pertes reportées 10 ans) de la liquidité ;
`comptes.csv` donne `pea_eur`, `liquidite_pea_eur` et `impots_eur`. Les bots et jumeaux mettent leur PEA dans l'ETF de la Référence.

Le format des stratégies et des fiches d'agent est illustré dans `exemple/`.

## Lancer

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
BOT_DONNEES=~/mes-donnees .venv/bin/python bot.py --sans-git   # un passage, sans git
.venv/bin/python -m unittest discover -s tests                 # tests (sans données privées)
```

- **Sur un Mac** : `BOT_DONNEES=~/mes-donnees ./scripts/installer_mac.sh` (launchd, chaque minute).
- **Sur GitHub Actions** (`.github/workflows/bot.yml`, un passage toutes les 15 minutes quand une Bourse est ouverte ; sinon un seul, le soir, pour les nouvelles) :
  - variable de dépôt `REPO_DONNEES` = `propriétaire/repo-prive` ;
  - secret `DONNEES_SSH_KEY` = clé de déploiement du repo privé.

  - secret `DONNEES_SSH_KEY` en **écriture**, et secret `CLAUDE_CODE_OAUTH_TOKEN` (`claude setup-token`)
    pour les réveils ; sans ce jeton, le bot tourne sans réveiller d'agent.

  Le journal d'Actions d'un repo public est visible de tous : le bot écrit son journal dans
  `journal/` du repo privé, et seul un résumé chiffré est affiché. Le workflow `entretien` fait un
  commit vide par mois, car GitHub suspend les tâches planifiées après 60 jours sans activité.

Aucune clé API dans le code. Les réveils utilisent la connexion Claude Code de la machine ou un
jeton rangé en secret (`CLAUDE_CODE_OAUTH_TOKEN`).
