# Pseudonymisierer – Installation und erster Start

## Was Sie bekommen
**Windows:** eine ZIP-Datei mit einem Ordner „Pseudonymisierer“. Darin steckt alles, was das Programm braucht. Sie installieren nichts und brauchen keine Administratorrechte. Der Ordner ist etwa 450 MB groß.

**Mac:** ein Installationspaket (.pkg). Es legt die App „Pseudonymisierer“ in den Ordner „Programme“. Dafür fragt der Mac nach dem Kennwort eines Administrators. Voraussetzung ist macOS 14 oder neuer.

## Schritt 1: Herunterladen
Laden Sie die Datei für Ihren Rechner herunter. Beim Mac gibt es zwei Fassungen: „AppleSilicon“ für Macs mit Apple-Chip (M1 oder neuer) und „Intel“ für ältere Macs. Welche Sie brauchen, steht im Apfel-Menü unter „Über diesen Mac“.

**Windows:** Rechtsklick auf die ZIP-Datei, dann „Eigenschaften“. Unten steht, falls vorhanden, „Zulassen“. Haken setzen, „OK“. Danach erst entpacken („Alle extrahieren“), an einen Ort, an dem Sie schreiben dürfen, zum Beispiel in „Dokumente“. Ohne diesen Schritt meldet Windows bei jeder einzelnen Datei eine Warnung.

## Schritt 2: Installieren und starten
**Windows:** Im Ordner auf „Pseudonymisierer-Start.bat“ doppelklicken. Erscheint „Der Computer wurde geschützt“, klicken Sie auf „Weitere Informationen“, dann auf „Trotzdem ausführen“. Das Fenster mit dem schwarzen Hintergrund bleibt offen, solange das Programm läuft. Nach wenigen Sekunden öffnet sich Ihr Browser mit der Seite des Pseudonymisierers.

**Mac:**
1. Die .pkg-Datei doppelklicken. Der Mac meldet, dass er sie nicht öffnet. Klicken Sie auf „Fertig“.
2. Systemeinstellungen → Datenschutz & Sicherheit öffnen, nach unten scrollen und bei der Meldung zum Pseudonymisierer auf „Dennoch öffnen“ klicken.
3. Den Schritten der Installation folgen und das Kennwort eingeben.
4. Den Pseudonymisierer im Ordner „Programme“ doppelklicken. Er öffnet ein eigenes Fenster. Für den schnellen Zugriff ziehen Sie das Symbol ins Dock.

Die Schritte 1 bis 3 sind nur bei der Installation nötig, danach startet die App direkt.

Alles läuft auf Ihrem Rechner. Es werden keine Daten ins Internet gesendet.

## Schritt 3: Benutzen
1. Datei auswählen (Word, Excel, PDF, Text).
2. Namen eintragen, die im Dokument vorkommen. Das Programm findet vieles selbst, aber nicht alles. Ihre Liste ist der wichtigste Teil.
3. „Prüfen“ zeigt, was ersetzt würde. Nichts wird gespeichert.
4. „Bereinigen“ erzeugt die Datei mit Platzhaltern wie [PERSON_01]. Diese Datei laden Sie in Ihre KI hoch.
5. Die Antwort der KI laden Sie wieder in den Pseudonymisierer. „Zurücksetzen“ setzt die echten Namen wieder ein.

Die Zuordnung zwischen Platzhaltern und Namen bleibt auf Ihrem Rechner im Ordner „Pseudonymisierer-Ergebnisse“ (in Ihrem Benutzerordner). Geben Sie diese Datei nie weiter. Über die Seite können Sie einen Lauf samt Zuordnung löschen.

## Beenden
**Windows:** Auf der Seite „Beenden“ klicken oder das schwarze Fenster schließen.

**Mac:** Das Fenster schließen oder Cmd+Q drücken.

## Wichtig zur Einordnung
Das Werkzeug ist ein Hilfsmittel und keine Garantie. Es findet nicht jeden Namen. Lesen Sie das bereinigte Dokument vor dem Hochladen immer durch. Pseudonymisierte Daten bleiben personenbezogene Daten im Sinne der DSGVO. Ob und wie Sie ein Dokument an eine KI geben dürfen, entscheiden Sie als Verantwortliche. Das ist keine Rechtsberatung.

Nicht erfasst werden derzeit Textfelder, Fußnoten und Kommentare in Word sowie Blattnamen, Kommentare und Kopfzeilen in Excel. Prüfen Sie diese Stellen von Hand.

## Wenn etwas nicht klappt
- Es passiert nichts: Warten Sie 20 Sekunden. Beim ersten Start dauert das Laden länger.
- Windows, der Browser öffnet sich nicht: Im schwarzen Fenster steht eine Adresse, die mit http://127.0.0.1 beginnt. Kopieren Sie sie in den Browser.
- Mac, die App verlangt den Ordner „Programme“: Ziehen Sie sie dorthin und starten Sie sie von dort.
- Ihre IT sperrt das Programm: Fragen Sie dort nach einer Freigabe für den Pseudonymisierer.
