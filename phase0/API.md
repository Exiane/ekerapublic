# Phase 0 · file Messages à blanc

Extension de la PR 1 du 16 décembre. Reprend les tarifs historiques, le modèle, le générateur et décodeur Claude et le fournisseur fictif. Aucun transport réel, aucune lecture de clé. Le marqueur constant du simulateur ne constitue pas un identifiant. Aucune relève automatique ni écriture Git par le programme.

## Rejouer sous Linux, Python 3.11+

Depuis la racine du code, avec une copie de travail de recherche de confiance, stable et sans modification concurrente, et un unique dossier d’état privé hors Git conservé entre passages. Le dossier phase0-api appartient à l’opérateur, sans écriture de groupe ou tiers. L’exemple ci-dessous part d’un dossier d’état neuf, à créer une seule fois.

    mkdir -m 700 ../etat-p0
    printf 'SIMULATE\n' > ../etat-p0/CONTROL
    python -m phase0.api_queue ../ekera-recherche ../etat-p0 p0-demo
    python -m unittest tests.test_api_queue

La demande phase0-api/p0-demo.req contient exactement 01 suivi de LF. Les numéros 01 à 20 correspondent aux lignes de api_tasks.txt, par priorité décroissante. Priorité aux erreurs qui invalideraient le diagnostic, puis aux arbitrages et à la restitution. Seul le texte public prédéfini entre dans le message. Une commande traite les fichiers explicitement choisis dans l’ordre indiqué. Utiliser un identifiant neuf par demande, de 1 à 48 lettres minuscules ASCII, chiffres ou tirets. Une réponse déjà présente bloque le rejeu, même dans une copie contenant le résultat de démonstration. Pour rejouer cette copie, dupliquer la demande sous un nom neuf et donner ce nom sans extension.

Pour un lot, passer les noms sans extension après le dossier d’état, par exemple `python -m phase0.api_queue ../ekera-recherche ../etat-p0 cas-01 cas-02`. Au premier échec le lot s’arrête et conserve les sorties déjà publiées. Après vérification du registre, ne reprendre que les demandes non traitées.

Chaque résultat *.simulation.json contient une réponse prédéfinie sous example_only.analyse. La sonde fixe historique reste un contrôle interne. Le simulateur sélectionne un des vingt exemples fictifs selon le message préparé. La file vérifie le schéma et la correspondance avec le numéro de la demande. Les compteurs de 200 et 40 jetons sont fictifs et constants. Ces essais ne mesurent ni qualité du modèle ni coût prévisible en production.

## Arrêt et coûts

Retirer CONTROL ou y écrire STOP avant la prochaine demande. Seul SIMULATE suivi de LF permet la simulation. Les verrous historiques de production restent inchangés. Chaque simulation réserve 100 000 microdollars US avant envoi fictif. Plafonds proposés de 0,10 USD par appel, 6 USD par jour de Paris et 180 USD sur 31 jours glissants, couvrant chaque mois civil. Les tarifs du 16 décembre donnent 800 microdollars simulés pour 200 jetons entrants et 40 sortants. Facturation réelle nulle.

Lire simulation.db avec SELECT job,day,amount,cost FROM ledger. Une valeur NULL bloque toute la file. Conserver le registre et rapprocher manuellement les preuves avant toute reprise. Ne jamais effacer une réservation pour réessayer. Ce registre local de simulation ne couvre ni les autres machines ni les autres utilisateurs.

## Relecture et limites

Google Gemini a examiné les deux modules, les tests et le complément de corrections avec le catalogue le 29 décembre. Avis favorable limité aux simulations hors ligne. Arrondi supérieur, attente SQLite bornée et contrôle du dossier appliqués.

Avant tout réel, vérifier le crédit effectivement disponible et son cycle, interdire les dépassements payants côté fournisseur, consolider les dépenses concurrentes, actualiser modèle et tarifs, borner les jetons avant envoi, gérer les délais, les réponses incertaines, les secrets et la validation du schéma, puis faire relire et autoriser séparément le transport. Aucune activation calendaire.
