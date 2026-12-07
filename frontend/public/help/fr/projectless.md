Une session hors projet démarre **sans choisir de projet**. Utile pour une question rapide, un
essai ou une tâche ponctuelle. TwiCC regroupe toutes ces sessions sous **Sessions hors projet**,
dans le sélecteur de projet en haut de la barre latérale et sur la page d'accueil.

### En démarrer une

Ouvrez le menu **Nouvelle session** et choisissez **Session hors projet**. Chaque choix démarre une
nouvelle session, indépendante des autres. Dans la palette de commandes, **Nouvelle session hors
projet** fait de même.

### Ses fichiers

Chaque session hors projet a son propre dossier de travail, vide au départ. Deux sessions hors
projet ne partagent pas ce dossier : l'une ne voit pas les fichiers de l'autre. Une exception : une
session qu'un agent crée depuis une session hors projet travaille dans le même dossier que celle-ci.

Une session éphémère hors projet travaille aussi dans un nouveau dossier. TwiCC supprime ce dossier
et ses fichiers à la fin de l'exécution, sauf si une autre session l'utilise. Mettez le résultat dont
vous avez besoin dans la réponse finale.

### Confiance

Quand vous faites confiance à une session, Claude Code et Codex chargent la configuration présente
dans ses fichiers (paramètres, hooks, serveurs MCP…) et tous les modes d'autorisation sont permis.
Sinon, cette configuration est ignorée et les modes sans garde-fou (**Contourner les autorisations**,
**YOLO**) sont bloqués.

- **Paramètres → Sessions hors projet → Faire confiance aux nouvelles sessions hors projet** donne
  la confiance de chaque nouvelle session hors projet. Un changement s'applique aux nouvelles sessions,
  et aussi à une session éphémère hors projet en cours qui travaille dans un nouveau dossier.
- Pour une session existante, ouvrez son menu et choisissez **Confiance…**.
- Une session qu'un agent crée depuis une session hors projet partage la confiance de cette session.

### Déplacer une session dans un projet

Quand le travail mérite un projet, ouvrez le menu de la session et choisissez **Déplacer dans un
autre projet…** (vous pourrez aussi y créer un nouveau projet). Si la session a créé des fichiers
(du code, des notes, des résultats…), cochez **Copier les fichiers dans le projet** pour les
emporter. Vous choisissez les fichiers à copier, leur emplacement dans le projet et les fichiers
existants à écraser.

### Le filtre « Tous les projets »

Par défaut, la liste de la barre latérale du filtre **Tous les projets** inclut les sessions hors
projet. Pour les en retirer, désactivez **Inclure les sessions hors projet dans « Tous les projets
»** dans **Paramètres → Sessions hors projet**. Cette option se règle par appareil. La recherche, la
chronologie et l'entrée **Sessions hors projet** les affichent toujours.
