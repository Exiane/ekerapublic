# Vérifications CircleCI en attente

Ces procédures nécessitent un projet de test autorisé, un journal de test distinct
et un fournisseur fictif. Ne jamais déposer les traces dans Git. Conserver les
numéros des pipelines et les compteurs hors du rapport public. Contrôler les
crédits réels après chaque série. Un job sauté ou une absence de preuve laisse
le contrôle ouvert.

- **N4**. Interrompre le processus pendant la requête. Vérifier la reprise après
  expiration, le débit initial et le démarrage du groupe suivant.
- **N5**. Utiliser uniquement des clés de cache préfixées par
  `p0-dryrun-claim-`. Vérifier la relecture immédiate dans le job qui écrit.
  Mesurer le changement de workflow à la relance. Répéter avec deux conteneurs
  simultanés puis successifs, un double lancement local, une coupure après
  réception et un arrêt avant règlement. Comparer les compteurs par réservation.
  La simulation locale par lien physique ne prouve pas l'atomicité du cache.
- **N6**. Lancer deux **nouveaux** pipelines sur le même groupe sérialisé.
  Suspendre le premier après lecture du journal, libérer manuellement le groupe,
  attendre la lecture par le second puis débloquer le premier. Un ancien pipeline
  relancé peut être ignoré. Examiner les deux issues Git, les crédits, le solde
  et le compteur de soumissions.
- **N11, non exécuté**. Après réception par le faux fournisseur, conserver le
  journal dans `before.json`, annuler le workflow entier et relever le statut,
  le compteur et l'absence de démarrage de `solder`. Après expiration, lancer
  une nouvelle réservation et conserver le journal dans `after.json`. Si l'appel
  interrompu était asynchrone, vérifier le refus de la même IA (21), puis
  réserver pour l'autre IA. Enregistrer les événements dans `cancellation.json`
  avec les champs lus par le script.
  Exécuter `python3 tests/manual/n11.py DOSSIER`.
- **N12, non exécuté**. Recueillir les quatre décisions de mise à jour des
  références et les trois refus de Context sur une branche de test. Utiliser
  les champs du script pour `pushes.json` et `contexts.json`. Vérifier les
  identités et les SHA avant et après auprès des services. Un échec de transport,
  un push sans changement ou un essai Git à blanc ne démontre aucun refus de
  protection. Exécuter `python3 tests/manual/n12.py DOSSIER`.

Les deux scripts vérifient des traces fournies, sans appeler les services.
Le code 0 indique la cohérence des traces, 1 une divergence et 23 une entrée
inexploitable. Vérifier séparément leur provenance.

## Arrêt de secours

Passer l'interrupteur à STOP. Si la CI est indisponible, révoquer la clé dédiée
dans la console du fournisseur, vérifier les traitements encore actifs et
demander leur annulation. Contrôler ensuite le statut et les dépenses dans la
console. Conserver le débit maximal tant que la facturation reste inconnue.
