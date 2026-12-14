# ElectionCenter

Application Django/sqlite d'analyse des sondages de la présidentielle française 2027 et de projection neuronale avec PyTorch.

## Fonctionnalités

- Import à la demande depuis l'API tabulaire data.gouv.fr.
- Consolidation de l'historique brut référencé sur data.gouv.fr.
- Méthodologies : moyenne récente, pondération par échantillon, pondération temporelle, pondération combinée.
- Graphiques en HTML/CSS/JavaScript pur, sans framework JavaScript.
- Deux réseaux PyTorch : projection du premier tour puis évaluation des duels de second tour (embeddings candidats neutralisés pour limiter la sur-extrapolation des duels rares).
- Simulations Monte Carlo fondées sur les erreurs résiduelles réelles du modèle de premier tour.
- Stockage local dans sqlite, sans gestion d'utilisateurs applicatifs.

## Installation déjà réalisée dans ce dossier

L'environnement `.venv` contient Django 6.1.4, PyTorch 2.15.0+cu132 et numpy. CUDA est détecté sur la machine avec une NVIDIA GeForce GTX 1650.

## Lancer l'application

```bash
./.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8000
```

Puis ouvrir `http://127.0.0.1:8000/`.

## Mettre à jour les données en ligne de commande

```bash
./.venv/Scripts/python.exe manage.py update_data
```

Le bouton « Mettre à jour depuis data.gouv » de l'interface effectue exactement le même traitement : import, calcul des métriques, entraînement PyTorch et simulations.

## Réinstaller depuis zéro

```bash
py -3.14 -m venv .venv
./.venv/Scripts/python.exe -m pip install --upgrade pip
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./.venv/Scripts/python.exe -m pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cu132 --force-reinstall
./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py update_data
```

## Limites méthodologiques

Les sondages testent des hypothèses de candidature différentes. Les moyennes et les scores bruts projetés ne sont donc pas additionnables à 100 %. Les classements de méthodologie exigent au moins trois observations et deux instituts distincts sur la fenêtre récente.

L'élection n'ayant pas encore eu lieu, les cibles d'entraînement sont des intentions de vote publiées et non des résultats réels. La projection est une estimation probabiliste datée, pas une certitude. Les simulations Monte Carlo réévaluent les duels à partir des scores simulés et les calibrent avec les duels récents publiés par l’API lorsque ceux-ci existent, mais rééchantillonnent indépendamment les erreurs résiduelles de premier tour entre candidats ; elles ne capturent ni les corrélations internes à un même sondage ni les retraits/entrées en campagne futurs.

Données : data.gouv.fr ; historique brut « Data: Contexte », licence ODbL.
