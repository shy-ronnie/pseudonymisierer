// Pseudonymisierer – Mac-App.
// Eigenes Fenster um die lokale Oberfläche: startet das mitgelieferte Python-Programm,
// zeigt dessen Seite (nur 127.0.0.1) und beendet es zusammen mit der App.
import Cocoa
import WebKit

let startseite = """
<!doctype html><html lang="de"><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
font:16px -apple-system,sans-serif;background:#F4F8F8;color:#0F4C5C}
</style></head><body>Pseudonymisierer startet …</body></html>
"""

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var fenster: NSWindow!
    private var web: WKWebView!
    private var server: Process?
    private let eingabe = Pipe()
    private var puffer = ""
    private var adresse: URL?
    private var wirdBeendet = false
    private var testLaeuft = false
    private var testDatei: URL?
    /// Nur für den Bau: Pfad für ein Bildschirmfoto. Ist er gesetzt, prüft sich die App selbst und endet.
    private let testBild = ProcessInfo.processInfo.environment["PSEUDO_SELBSTTEST"]

    // MARK: Start und Ende

    func applicationDidFinishLaunching(_ notification: Notification) {
        baueMenue()

        let konfiguration = WKWebViewConfiguration()
        konfiguration.websiteDataStore = .nonPersistent()
        web = WKWebView(frame: .zero, configuration: konfiguration)
        web.navigationDelegate = self
        web.uiDelegate = self

        fenster = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 820),
                           styleMask: [.titled, .closable, .miniaturizable, .resizable],
                           backing: .buffered, defer: false)
        fenster.title = "Pseudonymisierer"
        fenster.minSize = NSSize(width: 640, height: 520)
        fenster.isReleasedWhenClosed = false
        fenster.contentView = web
        fenster.center()
        fenster.setFrameAutosaveName("Hauptfenster")
        fenster.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        let pfad = Bundle.main.bundlePath
        let nurLesbar = pfad.hasPrefix("/Volumes/") && !FileManager.default.isWritableFile(atPath: pfad)
        if testBild == nil && (pfad.contains("/AppTranslocation/") || nurLesbar) {
            abbruch("Bitte zieh den Pseudonymisierer zuerst in den Ordner „Programme“ und starte ihn von dort.")
            return
        }

        web.loadHTMLString(startseite, baseURL: nil)
        starteProgramm()

        if testBild != nil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 150) { [weak self] in
                self?.abbruch("Selbsttest: Zeitüberschreitung.")
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        wirdBeendet = true
        try? eingabe.fileHandleForWriting.close()
        if let p = server, p.isRunning { p.terminate() }
    }

    private func abbruch(_ text: String) {
        if testBild != nil {
            FileHandle.standardError.write(Data((text + "\n" + puffer + "\n").utf8))
            if let p = server, p.isRunning { p.terminate() }
            exit(1)
        }
        wirdBeendet = true
        let meldung = NSAlert()
        meldung.messageText = "Pseudonymisierer"
        meldung.informativeText = text
        meldung.runModal()
        NSApp.terminate(nil)
    }

    // MARK: Das mitgelieferte Programm

    private func starteProgramm() {
        guard let basis = Bundle.main.resourceURL else {
            abbruch("Programmdateien fehlen.")
            return
        }
        let python = basis.appendingPathComponent("python/bin/python3")
        entferneSperrmarkierung(basis, pruefdatei: python)

        let p = Process()
        p.executableURL = python
        p.arguments = [basis.appendingPathComponent("app/oberflaeche.py").path]
        p.currentDirectoryURL = basis
        var umgebung = ProcessInfo.processInfo.environment
        umgebung.removeValue(forKey: "PYTHONHOME")
        umgebung.removeValue(forKey: "PYTHONPATH")
        umgebung["PSEUDO_APP"] = "1"
        umgebung["PSEUDO_KEIN_BROWSER"] = "1"
        umgebung["PYTHONUNBUFFERED"] = "1"
        umgebung["PYTHONDONTWRITEBYTECODE"] = "1"   // nichts in die App schreiben
        umgebung["PYTHONNOUSERSITE"] = "1"
        umgebung["PYTHONUTF8"] = "1"
        p.environment = umgebung

        let ausgabe = Pipe()
        p.standardInput = eingabe
        p.standardOutput = ausgabe
        p.standardError = ausgabe
        ausgabe.fileHandleForReading.readabilityHandler = { [weak self] griff in
            let daten = griff.availableData
            if daten.isEmpty {
                griff.readabilityHandler = nil
                return
            }
            let text = String(decoding: daten, as: UTF8.self)
            DispatchQueue.main.async { self?.lies(text) }
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self?.programmEndete() }
        }
        do {
            try p.run()
            server = p
        } catch {
            abbruch("Das Programm ließ sich nicht starten: \(error.localizedDescription)")
        }
    }

    /// Aus dem Netz geladene Dateien tragen eine Sperrmarkierung. Sie wird nach der Freigabe
    /// durch den Nutzer von den mitgelieferten Bausteinen entfernt, damit diese laden.
    private func entferneSperrmarkierung(_ ordner: URL, pruefdatei: URL) {
        let markierung = "com.apple.quarantine"
        let ziel = pruefdatei.resolvingSymlinksInPath().path
        guard getxattr(ziel, markierung, nil, 0, 0, 0) >= 0 else { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xattr")
        p.arguments = ["-dr", markierung, ordner.path]
        p.standardError = FileHandle.nullDevice
        try? p.run()
        p.waitUntilExit()
    }

    private func lies(_ text: String) {
        puffer = String((puffer + text).suffix(4000))
        let muster = #"http://127\.0\.0\.1:\d+/\?t=[A-Za-z0-9_\-]+(?=\s)"#
        guard adresse == nil,
              let bereich = puffer.range(of: muster, options: .regularExpression),
              let url = URL(string: String(puffer[bereich])) else { return }
        adresse = url
        web.load(URLRequest(url: url))
    }

    private func programmEndete() {
        guard !wirdBeendet, let p = server else { return }
        if adresse != nil && p.terminationStatus == 0 {
            NSApp.terminate(nil)          // „Beenden“ auf der Seite
        } else {
            abbruch("Das Programm wurde unerwartet beendet.\n\n" + String(puffer.suffix(600)))
        }
    }

    // MARK: Seite, Dialoge, Dateien

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = navigationAction.request.url else { return .cancel }
        if url.scheme == "about" { return .allow }
        if url.host == "127.0.0.1" && url.port == adresse?.port {
            return navigationAction.shouldPerformDownload ? .download : .allow
        }
        if navigationAction.navigationType == .linkActivated { NSWorkspace.shared.open(url) }
        return .cancel
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        let kopf = (navigationResponse.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition") ?? ""
        if kopf.lowercased().hasPrefix("attachment") || !navigationResponse.canShowMIMEType { return .download }
        return .allow
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String) async -> URL? {
        if testBild != nil {
            let ziel = FileManager.default.temporaryDirectory
                .appendingPathComponent(UUID().uuidString + "-" + suggestedFilename)
            testDatei = ziel
            return ziel
        }
        let dialog = NSSavePanel()
        dialog.nameFieldStringValue = suggestedFilename
        dialog.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        guard await dialog.beginSheetModal(for: fenster) == .OK, let ziel = dialog.url else { return nil }
        try? FileManager.default.removeItem(at: ziel)   // Ersetzen hat der Dialog bereits bestätigt
        return ziel
    }

    func downloadDidFinish(_ download: WKDownload) {
        if testBild != nil { beendeSelbsttest() }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        abbruch("Die Datei ließ sich nicht speichern: \(error.localizedDescription)")
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo) async -> [URL]? {
        let dialog = NSOpenPanel()
        dialog.canChooseDirectories = false
        dialog.allowsMultipleSelection = parameters.allowsMultipleSelection
        guard await dialog.beginSheetModal(for: fenster) == .OK else { return nil }
        return dialog.urls
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo) async -> Bool {
        let meldung = NSAlert()
        meldung.messageText = message
        meldung.addButton(withTitle: "OK")
        meldung.addButton(withTitle: "Abbrechen")
        return await meldung.beginSheetModal(for: fenster) == .alertFirstButtonReturn
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo) async {
        let meldung = NSAlert()
        meldung.messageText = message
        _ = await meldung.beginSheetModal(for: fenster)
    }

    // MARK: Selbsttest beim Bau

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard testBild != nil, !testLaeuft, webView.url?.host == "127.0.0.1" else { return }
        testLaeuft = true
        // Ein erfundenes Dokument bereinigen und das Ergebnis über den Download-Weg speichern.
        let skript = """
        const text = "Heute sprach Frau Anna Muster mit uns, erreichbar unter anna.muster@beispiel.de.";
        const r = await fetch("/api/bereinigen?t=" + TOKEN, {method: "POST",
            headers: {"X-Optionen": encodeURIComponent("{}"), "X-Dateiname": "Probe.txt"}, body: text}).then(x => x.json());
        if (!r.ok || !r.hochladen) throw new Error(JSON.stringify(r));
        const a = document.createElement("a");
        a.href = dl(r.lauf, r.hochladen);
        document.body.appendChild(a);
        a.click();
        return r.hochladen;
        """
        Task { @MainActor in
            do {
                _ = try await webView.callAsyncJavaScript(skript, arguments: [:], in: nil, contentWorld: .page)
            } catch {
                self.abbruch("Selbsttest: Bereinigen fehlgeschlagen: \(error)")
            }
        }
    }

    private func beendeSelbsttest() {
        guard let datei = testDatei, let inhalt = try? String(contentsOf: datei, encoding: .utf8),
              inhalt.contains("["), !inhalt.contains("anna.muster@") else {
            abbruch("Selbsttest: gespeicherte Datei fehlt oder ist nicht bereinigt.")
            return
        }
        Task { @MainActor in
            do {
                let bild = try await web.takeSnapshot(configuration: nil)
                if let tiff = bild.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                   let png = rep.representation(using: .png, properties: [:]), let ziel = testBild {
                    try png.write(to: URL(fileURLWithPath: ziel))
                }
            } catch {
                print("Bildschirmfoto nicht möglich: \(error)")
            }
            print("SELBSTTEST OK: Fenster, Seite, Bereinigen und Speichern funktionieren.")
            NSApp.terminate(nil)
        }
    }

    // MARK: Menü

    private func baueMenue() {
        let leiste = NSMenu()

        func untermenue(_ titel: String) -> NSMenu {
            let eintrag = NSMenuItem()
            let menue = NSMenu(title: titel)
            eintrag.submenu = menue
            leiste.addItem(eintrag)
            return menue
        }

        let programm = untermenue("Pseudonymisierer")
        programm.addItem(withTitle: "Über Pseudonymisierer",
                         action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        programm.addItem(.separator())
        programm.addItem(withTitle: "Pseudonymisierer ausblenden",
                         action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        programm.addItem(.separator())
        programm.addItem(withTitle: "Pseudonymisierer beenden",
                         action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let bearbeiten = untermenue("Bearbeiten")
        bearbeiten.addItem(withTitle: "Widerrufen", action: Selector(("undo:")), keyEquivalent: "z")
        bearbeiten.addItem(withTitle: "Wiederholen", action: Selector(("redo:")), keyEquivalent: "Z")
        bearbeiten.addItem(.separator())
        bearbeiten.addItem(withTitle: "Ausschneiden", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        bearbeiten.addItem(withTitle: "Kopieren", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        bearbeiten.addItem(withTitle: "Einsetzen", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        bearbeiten.addItem(withTitle: "Alles auswählen", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let darstellung = untermenue("Darstellung")
        darstellung.addItem(withTitle: "Vergrößern", action: #selector(groesser), keyEquivalent: "+")
        darstellung.addItem(withTitle: "Verkleinern", action: #selector(kleiner), keyEquivalent: "-")
        darstellung.addItem(withTitle: "Originalgröße", action: #selector(original), keyEquivalent: "0")

        let fensterMenue = untermenue("Fenster")
        fensterMenue.addItem(withTitle: "Im Dock ablegen",
                             action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        fensterMenue.addItem(withTitle: "Zoomen", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        fensterMenue.addItem(withTitle: "Schließen", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")

        NSApp.mainMenu = leiste
        NSApp.windowsMenu = fensterMenue
    }

    @objc private func groesser() { web.pageZoom = min(web.pageZoom + 0.1, 2.0) }
    @objc private func kleiner() { web.pageZoom = max(web.pageZoom - 0.1, 0.6) }
    @objc private func original() { web.pageZoom = 1.0 }
}

// Der Programmstart läuft auf dem Haupt-Thread; das wird dem Übersetzer hier ausdrücklich gesagt.
MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate                    // nur ein schwacher Verweis …
    app.setActivationPolicy(.regular)
    withExtendedLifetime(delegate) { app.run() }   // … deshalb bis zum Ende festhalten
}
