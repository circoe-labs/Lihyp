# Véhicules partagés, véhicules temporaires et sessions publiques

## Règles d'accès

- Les véhicules enregistrés par l'administrateur via `POST /vehicles` sont visibles par **tous** dans `GET /vehicles` et disponibles dans les comparaisons, sous réserve d'un tarif national et des facteurs d'émission applicables.
- Les neuf modèles de la bibliothèque sont des références consultables. Un visiteur peut en ajouter une copie **temporaire** à sa simulation sans compte administrateur. Les hypothèses techniques de la copie restent indiquées dans sa fiche.
- Depuis l'écran **Simulations**, un visiteur peut créer un véhicule avec sa propre consommation, sa capacité, sa réserve et ses coûts. L'enregistrement utilise `POST /public/vehicles`, limité à **12 véhicules par session**.
- Un véhicule public est visible uniquement dans l'espace du visiteur courant ; on ne peut pas lire, comparer ou modifier le véhicule temporaire d'un autre visiteur.
- Le référentiel national des énergies reste administré exclusivement par l'administrateur. **Sans énergie nationale correspondante, un véhicule reste visible mais la comparaison ne peut pas démarrer** : aucun prix ni facteur CO₂ n'est inventé.

## Conservation des données

Le délai de 20 minutes est désormais un **délai d'inactivité glissant**. Un chargement, une comparaison, un calcul ou un signal lié à une action du navigateur peut le renouveler. Un onglet laissé ouvert sans activité ne renouvelle pas la session.

Dès la fin du délai, les routes, versions de véhicules privés, scénarios, simulations, comparaisons et jetons du visiteur sont retirés de la base lors du prochain nettoyage (périodicité 30 secondes). Les simulations et les véhicules administrateur restent enregistrés.

La durée de 20 minutes ne correspond donc plus à la durée totale maximale de la session : une personne active peut continuer au-delà de 20 minutes.

## Contrôles de sécurité

Les requêtes API croisées entre visiteurs doivent retourner `404`. Les visiteurs ne peuvent pas utiliser `POST /vehicles` ni modifier des données partagées. Les résultats passés ne deviennent pas permanents lors d'une connexion ultérieure en administrateur.

Les tests automatisés couvrent : catalogue partagé, création temporaire, séparation des visiteurs, comparaison mêlant véhicule administrateur et privé, limite de 12 véhicules et expiration par inactivité.
