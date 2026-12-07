Eine Sitzung ohne Projekt startet, **ohne dass du ein Projekt auswählst**. Nutze sie für eine kurze
Frage, einen Test oder eine einmalige Aufgabe. TwiCC gruppiert alle diese Sitzungen unter
**Sitzungen ohne Projekt**, in der Projektauswahl oben in der Seitenleiste und auf der Startseite.

### Eine Sitzung starten

Öffne das Menü **Neue Sitzung** und wähle **Sitzung ohne Projekt**. Jede Auswahl startet eine neue,
eigenständige Sitzung. In der Befehlspalette macht **Neue Sitzung ohne Projekt** dasselbe.

### Ihre Dateien

Jede Sitzung ohne Projekt hat ihren eigenen Arbeitsordner, der am Anfang leer ist. Zwei Sitzungen
ohne Projekt teilen diesen Ordner nicht: Die eine sieht die Dateien der anderen nicht. Eine
Ausnahme: Eine Sitzung, die ein Agent aus einer Sitzung ohne Projekt erstellt, arbeitet im selben
Ordner wie diese Sitzung.

Eine flüchtige Sitzung ohne Projekt arbeitet ebenfalls in einem neuen Ordner. TwiCC löscht diesen
Ordner und seine Dateien, wenn der Lauf endet, es sei denn, eine andere Sitzung nutzt ihn. Gib das
Ergebnis, das du brauchst, in die endgültige Antwort.

### Vertrauen

Wenn du einer Sitzung vertraust, laden Claude Code und Codex die Konfiguration aus ihren Dateien
(Einstellungen, Hooks, MCP-Server…), und alle Berechtigungsmodi sind erlaubt. Wenn nicht, wird diese
Konfiguration ignoriert und die Modi ohne Schutzmechanismen (**Berechtigungen umgehen**, **YOLO**) werden
blockiert.

- **Einstellungen → Sitzungen ohne Projekt → Neuen Sitzungen ohne Projekt vertrauen** legt das Vertrauen
  jeder neuen Sitzung ohne Projekt fest. Eine Änderung gilt für neue Sitzungen und auch für eine
  laufende flüchtige Sitzung ohne Projekt, die in einem neuen Ordner arbeitet.
- Für eine bestehende Sitzung öffne ihr Menü und wähle **Vertrauen…**.
- Eine Sitzung, die ein Agent aus einer Sitzung ohne Projekt erstellt, teilt das Vertrauen dieser
  Sitzung.

### Eine Sitzung in ein Projekt verschieben

Wenn die Arbeit ein Projekt verdient, öffne das Sitzungsmenü und wähle **In ein anderes Projekt
verschieben…** (dort kannst du auch ein neues Projekt erstellen). Wenn die Sitzung Dateien erstellt
hat (Code, Notizen, Ergebnisse…), aktiviere **Dateien in das Projekt kopieren**, um sie mitzunehmen.
Du wählst die Dateien, ihren Platz im Projekt und die bestehenden Dateien, die überschrieben werden.

### Der Filter „Alle Projekte“

Standardmäßig enthält die Liste der Seitenleiste im Filter **Alle Projekte** die Sitzungen ohne
Projekt. Um sie auszublenden, deaktiviere **Sitzungen ohne Projekt in „Alle Projekte“ einbeziehen**
unter **Einstellungen → Sitzungen ohne Projekt**. Diese Option gilt pro Gerät. Die Suche, die
Zeitachse und der Eintrag **Sitzungen ohne Projekt** zeigen sie immer an.
