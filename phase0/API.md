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

## Transport Messages et crédits inclus · préparation désactivée

Le module api_transport.py reste séparé de la commande de simulation pour que celle-ci ne puisse jamais ouvrir le réseau. Aucun démarrage le 4 janvier 2027 ou à une date ultérieure. send, la construction du canal TLS, les en-têtes d’authentification et la répétition avant envoi sont verrouillés dans le code. Aucune lecture de clé. Les tests remplacent le canal par un objet en mémoire.

Le protocole préparé limite les messages au catalogue public contrôlé, avec POST /v1/messages, hôte api.anthropic.com, port 443, vérification TLS standard, délai de socket de 15 secondes, sans redirection ni relance. Réponse JSON limitée à 64 Kio. Les compteurs inconnus, le cache, les réponses tronquées ou hors schéma empêchent le règlement. L’analyse éventuelle reste une donnée non fiable à relire. Le test retourne cette analyse en mémoire et ne publie aucune réponse externe.

### Relevé du cycle

[Facturation Console](https://platform.claude.com/spending/billing) · [Règles du crédit mensuel](https://support.claude.com/fr/articles/17154008-credits-api-mensuels-pour-les-plans-max-ultra-et-team)

Statement représente un relevé de confiance futur. Seules des données inventées sont utilisées. Champs temporels en secondes Unix, montants en microdollars US entiers. Comparer l’organisation à une référence indépendante. Vérifier le cycle et le reliquat des seuls crédits inclus, jamais déduire le solde d’un rapport de coûts. Aucune collecte de relevé ni vérification du compte n’est installée.

Le calcul retient le plus faible des deux montants suivants, avec un minimum de zéro.

- Reliquat inclus vérifié diminué de 20 USD.
- 180 USD diminués du coût local depuis le début du cycle, en incluant par prudence toute la première journée à Paris.

Le registre impose aussi 6 USD par jour et 180 USD sur 31 jours glissants. Il faut pouvoir réserver 0,10 USD. Un relevé de plus de cinq minutes, une expiration dans les deux minutes, une autre source de paiement, une recharge automatique ou un usage non exclusif bloquent le traitement. Un nouveau mois civil n’accorde aucun crédit. Un refus après réservation laisse le coût NULL et bloque la file jusqu’au rapprochement manuel.

### Limites avant tout réel

Il faudra une source indépendante et vérifiée des relevés et de la configuration de facturation, un registre persistant unique distinct des simulations, une autorisation séparée, un arrêt opérateur raccordé au transport, l’authentification sécurisée, des tarifs à jour, la vérification des jetons avant envoi et un délai total. Vérifier aussi les champs réels du fournisseur avant toute publication de réponse. Les tests ne prouvent ni le solde, ni la compatibilité effective du compte, ni une garantie de coût réel.

Rejouer les tests ciblés avec `python -m unittest tests.test_api_transport`.

## Lecture du solde · préparation sur données fictives

api_billing.read_snapshot analyse en mémoire des champs normalisés, au format interne décrit par tests/test_api_billing.py. Ce format ne prétend pas reproduire une réponse Anthropic. Aucun accès navigateur ou réseau dans le lecteur. Aucun relevé personnel dans Git. La collecte automatique dans la Console reste à raccorder et à vérifier.

La source attendue est la section Crédits promotionnels de la page Facturation. Distinguer une attribution Ultra mensuelle du solde acheté, des autres promotions et du plafond mensuel civil. Utiliser uniquement un relevé dont la provenance, la fraîcheur, le cycle, les montants et l'organisation sont vérifiés indépendamment. Le champ page ne prouve pas cette provenance. Un montant initial sans reliquat explicite ne suffit pas. Ne jamais reconstituer 200 USD au premier du mois. Refuser toute incertitude sur un relais payant.

Les sorties sont en microdollars. included est le reliquat déclaré, conservative conserve la marge de 20 USD, projection_only indique le minimum entre le reliquat et 200 USD diminués des coûts locaux du cycle. Cette projection ne commande aucun envoi. Le résultat enabled reste toujours faux. La simulation existante conserve ses plafonds de 6 USD par jour et 180 USD sur 31 jours. Utiliser intégralement 200 USD nécessiterait de les revoir tous les deux et de garantir le blocage fournisseur. Ne pas déclencher des appels pour épuiser le crédit.

Google Gemini a relu le lecteur et ses tests synthétiques. Avis favorable à blanc uniquement, sous réserve de vérifier l'origine et l'intégrité de la collecte avant usage réel.

## Raccordement Ultra · répétition sans envoi

La fonction collectUltra(tab) lit la table française visible et retourne une chaîne JSON horodatée. Transmettre son encodage UTF-8 en mémoire comme argument reading de api_transport.rehearse_ultra, avec un Statement indépendant, vérifié pour la même organisation et le même cycle. Le lecteur ne peut pas attester à lui seul l’identité, l’exclusivité, le début exact du cycle ou l’absence de relais payant. Une modification de la table peut imposer une nouvelle validation du lecteur. Aucun programme de collecte périodique ni d’envoi n’est installé.

Pour tester le passage du lecteur au contrôle sur un tableau entièrement fictif, lancer depuis la racine du dépôt sous Bash avec pipefail activé.

    node tests/read_ultra.mjs --fixture | python -m phase0.api_cycle
    python -m unittest tests.test_api_cycle

La commande Python est réservée au témoin synthétique fourni. Elle vérifie la lecture et ne crée aucune réservation. Le test du transport utilise une base temporaire et s’arrête au verrou. Les dates, le solde de démonstration et la mention enabled=false ne sont jamais une autorisation.

La voie Ultra impose un registre unique dédié, une lecture datant de 60 secondes au plus et un rapprochement avec le relevé indépendant. Elle exige au moins 120 secondes avant expiration. Plafonds de simulation de 200 USD par cycle confirmé, 8 USD par jour de Paris et 0,10 USD par appel. Le minimum entre le disponible local et le montant lu diminué d’un centime évite de réutiliser un solde d’affichage inchangé. Le dernier reliquat peut être inutilisable. Un cycle chevauchant le précédent, un doublon ou une réservation non soldée bloquent la file. Les anciens plafonds 180/6 restent ceux des simulations historiques séparées. Ne jamais mélanger les registres ni les recréer pour débloquer une répétition.

Les 20 numéros du catalogue servent aux essais. Aucune mission de production n’est inscrite. Réserver les crédits aux travaux nécessitant spécifiquement Claude, avec preuve du besoin et contrôle des doublons. Ne pas transférer un travail ordinaire sur simple présomption de qualité. Les tests ne garantissent pas un plafond chez le fournisseur. Les conditions de passage au réel décrites plus haut restent ouvertes.
