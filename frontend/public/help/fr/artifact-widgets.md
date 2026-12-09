Un widget est une petite page qui montre une partie d'un artefact HTML en
favori : un indicateur d'un tableau de bord, un résumé, un contrôle. Vous et
l'agent décidez de ce qu'il montre. Vous le gardez sous les yeux sans ouvrir
l'artefact complet.

**Demandez-en un à un agent.** Par exemple : « fais un widget pour cet
artefact qui montre … et qui se rafraîchit toutes les 5 minutes ». L'agent écrit le
widget sous forme de fichier à côté de l'artefact. Un artefact peut avoir
plusieurs widgets.

TwiCC ne rafraîchit jamais un widget de lui-même : c'est le widget qui se rafraîchit, donc
précisez la fréquence dans votre demande. Un widget ne tourne que lorsque sa
page est affichée.

**Placez-le.** Les widgets appartiennent aux artefacts en favori : mettez
d'abord l'artefact en favori. Ensuite :

- Dans la **vue Artefacts**, la page affichée quand aucun artefact n'est
  sélectionné est votre **tableau de widgets**. Utilisez **Ajouter un widget**
  pour en placer un, et **Modifier les widgets** pour en ajouter d'autres, les
  déplacer, les redimensionner ou les retirer. Le tableau montre les widgets
  des artefacts que la barre latérale liste pour le projet ou l'espace de
  travail courant. Cliquez à nouveau sur l'artefact ouvert dans la barre
  latérale pour revenir au tableau.
- Sur un accueil personnalisé, choisissez **Modifier cet accueil**, puis
  **Ajouter un module** → **Widget**. Un accueil montre ses widgets quelle que
  soit la portée de leur artefact.

Chaque widget a un en-tête avec son nom et deux boutons : recharger le widget,
et ouvrir son artefact. Si le fichier du widget a disparu, le widget l'indique,
et l'agent peut le créer à nouveau.

**Les mêmes accès que son artefact.** Un widget partage les fichiers de
l'artefact, ses données enregistrées (le dossier `data/`) et ses autorisations
réseau. Un hôte que vous autorisez ou refusez pour l'artefact est autorisé ou
refusé pour tous ses widgets, et inversement. Quand un widget demande à se
connecter à un nouvel hôte, la boîte de dialogue nomme l'artefact et le
widget. Un widget n'obtient jamais plus d'accès que son artefact.
