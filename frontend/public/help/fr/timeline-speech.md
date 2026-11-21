Utilisez le **bouton haut-parleur à côté de Chronologie** pour lire automatiquement les nouveaux
messages de l'assistant. Une configuration de synthèse vocale disponible est nécessaire. Le bouton
enfoncé signifie que cette chronologie écoute les nouveaux messages.

**Lire seulement les messages de fin de tour** est activé par défaut. Le switch apparaît avant le bouton d’aide
quand la synthèse vocale est disponible et que cette chronologie écoute, y compris pendant une pause. TwiCC conserve ce paramètre après un rechargement
ou une nouvelle activation. TwiCC lit le message final exact après une fin de tour officielle.
Les messages de progression restent visibles et peuvent rester silencieux. La fin de tour doit suivre
strictement le début de l’écoute. Désactivez le switch pour lire aussi les messages intermédiaires.
La lecture manuelle reste disponible dans les deux modes.

Une **compaction manuelle** se termine sans message de l'assistant. À la fin, TwiCC lit
**Compactage terminé.** dans les deux modes, après l'annonce habituelle du projet et de la session.
Les compactions automatiques restent silencieuses : la réponse de leur tour suit.

La **messagerie entre pairs** est lue dans les deux modes : un message, une demande d'appairage ou une reconnexion
qui vous attend, les réponses d'un pair à vos messages et à vos demandes, une relation que le pair a rompue, et les
messages qu'un agent ou un client externe envoie, ou ne parvient pas à envoyer, en votre nom. Vos propres actions ne
sont pas lues. Une ligne sans session commence par **Messagerie entre pairs.** Un message reçu est lu même quand sa
session est masquée ou en sourdine ; une session masquée n'est pas nommée. Seuls les noms locaux de vos pairs et les
titres de vos propres messages sont lus.

Une session qui **vous attend** est annoncée dans les deux modes : une question, un formulaire, un plan ou une
approbation (une commande shell, une modification de fichiers, un accès au web, un outil MCP…). L'attente n'est lue
que tant qu'elle est ouverte, et jamais quand TwiCC refusera la demande de lui-même après son délai. Les sessions
masquées ne sont jamais lues ; les sessions en sourdine seulement quand vous les incluez.

Une session qui **s'arrête sur une erreur** est annoncée dans les deux modes. Quand la cause est connue, la phrase
la donne : vous devez vous connecter à nouveau, une limite d'utilisation est atteinte, le fournisseur est
indisponible pour le moment, la conversation est trop longue, ou le fournisseur a rejeté la requête. L'arrêt n'est
pas lu quand la session a déjà démarré un nouveau tour, par exemple après **Réessayer**. Un arrêt ou un redémarrage
de TwiCC n'est jamais annoncé comme une erreur. Les sessions masquées ne sont jamais lues ; les sessions en
sourdine seulement quand vous les incluez.

- L'écoute utilise la portée de la chronologie : tous les projets, un espace de travail, un projet
  ou un worktree. Les sessions en sourdine sont masquées et ignorées par défaut. Sélectionnez
  **Filtres → Afficher les sessions en sourdine** pour les afficher et les lire dans cette chronologie.
  Les autres filtres d'affichage, y compris la vue sélectionnée et le filtre de session, n'ont
  pas d'effet sur l'écoute.
- Désactiver **Afficher les sessions en sourdine** retire leurs messages en file d'attente. La lecture
  déjà sélectionnée peut se terminer. Le réactiver ne relit pas les messages
  ignorés pendant qu'il était désactivé. La lecture manuelle reste disponible dans les sessions en sourdine.
- L'écoute continue quand vous naviguez vers une autre page, basculez d'onglet de l'application
  ou ouvrez une session. Une seule chronologie écoute par onglet de navigateur.
- Le bouton de la chronologie dans le rail affiche un petit haut-parleur tant que l'écoute est
  activée. Son libellé identifie la chronologie qui écoute. Cliquez dessus pour ouvrir
  cette chronologie sans modifier l'écoute.
- Avec le switch désactivé, les messages doivent avoir une date de message native **strictement postérieure au clic
  d'activation**. L'historique existant n'est pas lu quand vous activez l'écoute.
- Avec le switch désactivé, les messages arrivés en retard restent éligibles jusqu'à **cinq secondes** derrière le dernier
  message dont la lecture démarre. Exactement cinq secondes reste éligible.
  Les messages acceptés restent en file d'attente jusqu'à leur tour.
- La lecture manuelle est prioritaire. La lecture automatique attend pendant qu'une requête
  ou une lecture manuelle est en cours. Le haut-parleur de la chronologie dans le rail reste visible pendant cette attente
  et entre les messages.
- Cliquez sur le haut-parleur enfoncé de la chronologie pour désactiver l'écoute et vider sa file d'attente.
  Cela arrête sa lecture automatique et laisse se poursuivre toute lecture manuelle sans rapport.
  Activer une autre chronologie vide la file d'attente de la précédente.
- Le bouton **Arrêter la lecture à voix haute** du rail et le bouton **Arrêter
  la lecture** du message arrêtent la lecture en cours. Pendant une lecture automatique, ils
  désactivent aussi l'écoute et vident sa file d'attente.
- L'écoute et sa file d'attente restent en mémoire. Un rechargement de la page les efface.

La lecture automatique utilise la configuration de synthèse vocale active. Dans **Paramètres →
Résumés**, **Lire les résumés dans la lecture de la chronologie** contrôle les résumés automatiques.
Cette option est activée par défaut. Les messages éligibles contiennent au moins **1 000 caractères
de contenu**. Les messages plus courts utilisent le paramètre d'adaptation du texte existant.
Les annonces de projet et de session gardent leur formulation habituelle.

TwiCC prépare jusqu'à deux résumés de texte en file d'attente pendant qu'une autre lecture est en cours.
Il ne génère l'audio que lorsqu'un message arrive à son tour. Une lecture sélectionnée
conserve ses paramètres jusqu'à sa fin. Désactiver l'option libère la préparation inutile
et fait lire les messages en attente dans leur version originale. Un résumé en échec
affiche une erreur et ignore ce message. L'écoute continue avec le message suivant.

## Où la lecture continue

Ce qui se passe quand vous quittez la page dépend de l'endroit où vous utilisez TwiCC.

- **Application Android** : l'écoute continue écran éteint et quand vous passez à une
  autre application. Une notification indique l'état et propose **Passer** et **Tout
  arrêter**. Ouvrez TwiCC avant d'activer l'écoute. À l'activation, Android peut
  vous demander d'autoriser les notifications, dont les boutons de la notification ont besoin,
  et afficher un conseil sur la batterie. L'utilisation illimitée de la batterie est facultative.
  Elle rend l'écoute en arrière-plan plus fiable. Modifiez les deux plus tard dans
  Paramètres Android → Applications → TwiCC.
- **Web sur téléphone ou tablette** : gardez TwiCC au premier plan, écran allumé.
  Le navigateur peut geler la page quand vous changez d'application ou verrouillez l'écran.
  L'audio s'arrête alors.
- **Web sur ordinateur** : gardez l'onglet ouvert. Il peut rester en arrière-plan,
  derrière d'autres onglets ou fenêtres. Le navigateur peut ralentir un onglet masqué,
  mais l'écoute continue normalement.

Pour configurer la voix, voir [Synthèse vocale](help/text-to-speech).
