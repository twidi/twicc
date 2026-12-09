Ein Widget ist eine kleine Seite, die einen Teil eines HTML-Artefakts mit
Lesezeichen zeigt: einen Indikator eines Dashboards, eine Zusammenfassung, ein
Bedienelement. Du und der Agent entscheidet, was es zeigt. Du hast es im
Blick, ohne das ganze Artefakt zu öffnen.

**Bitte einen Agenten darum.** Zum Beispiel: „Mach ein Widget für dieses
Artefakt, das … zeigt und sich alle 5 Minuten aktualisiert“. Der Agent
schreibt das Widget als Datei neben das Artefakt. Ein Artefakt kann mehrere
Widgets haben.

TwiCC aktualisiert ein Widget nie von sich aus: Das Widget aktualisiert sich selbst, also
sag in deiner Anfrage, wie oft. Ein Widget läuft nur, solange seine Seite
angezeigt wird.

**Platziere es.** Widgets gehören zu Artefakten mit Lesezeichen: Speichere das
Artefakt zuerst als Lesezeichen. Dann:

- In der **Artefakte-Ansicht** ist die Seite, die erscheint, wenn kein
  Artefakt ausgewählt ist, dein **Widget-Board**. Nutze **Widget hinzufügen**,
  um eines zu platzieren, und **Widgets bearbeiten**, um weitere hinzuzufügen,
  sie zu verschieben, ihre Größe zu ändern oder sie zu entfernen. Das Board
  zeigt die Widgets der Artefakte, die die Seitenleiste für das aktuelle
  Projekt oder den aktuellen Arbeitsbereich auflistet. Klicke in der
  Seitenleiste erneut auf das geöffnete Artefakt, um zum Board zurückzukehren.
- Auf einer eigenen Startseite wähle **Diese Startseite bearbeiten**, dann
  **Modul hinzufügen** → **Widget**. Eine Startseite zeigt ihre Widgets
  unabhängig vom Geltungsbereich ihres Artefakts.

Jedes Widget hat eine Kopfzeile mit seinem Namen und zwei Schaltflächen: das
Widget neu laden und sein Artefakt öffnen. Fehlt die Datei des Widgets, zeigt
das Widget das an, und der Agent kann sie neu erstellen.

**Dieselben Zugriffe wie sein Artefakt.** Ein Widget teilt die Dateien des
Artefakts, seine gespeicherten Daten (den Ordner `data/`) und seine
Netzwerkberechtigungen. Ein Host, den du für das Artefakt erlaubst oder
ablehnst, ist für alle seine Widgets erlaubt oder abgelehnt, und umgekehrt.
Wenn ein Widget sich mit einem neuen Host verbinden will, nennt der Dialog das
Artefakt und das Widget. Ein Widget bekommt nie mehr Zugriff als sein
Artefakt.
