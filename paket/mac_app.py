"""Macht aus dem gebauten Ordner (python/, app/, VERSION.txt) eine Mac-App in einem Installationspaket.

Läuft nur auf macOS (swiftc, sips, iconutil, codesign, pkgbuild, productbuild sind dort vorhanden).
Signiert wird ohne Entwicklerzertifikat („ad hoc"). Ab macOS 26 bleibt eine so signierte, aus dem Netz geladene
App beim Start stehen. Deshalb ein Installationspaket: Die Dateien, die das Installationsprogramm ablegt, tragen
keine Sperrmarkierung. macOS fragt einmal beim Öffnen des Pakets nach der Freigabe.
"""
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

NAME = "Pseudonymisierer"
BUNDLE_ID = "eu.quantensprung.pseudonymisierer"
MIN_MACOS = "14.0"
MACH_O = {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
          b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}


def lauf(*cmd, **kw):
    print(" ".join(str(c) for c in cmd))
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def version():
    """Aus dem Versions-Tag (v1.1 -> 1.1), sonst PSEUDO_VERSION oder die Vorgabe."""
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/v"):
        return ref[len("refs/tags/v"):]
    return os.environ.get("PSEUDO_VERSION", "1.1.1")


def baue_symbol(png, ziel_icns, arbeit):
    satz = arbeit / "AppIcon.iconset"
    satz.mkdir()
    for kante in (16, 32, 128, 256, 512):
        for faktor, zusatz in ((1, ""), (2, "@2x")):
            px = kante * faktor
            lauf("sips", "-z", px, px, png, "--out", satz / f"icon_{kante}x{kante}{zusatz}.png",
                 stdout=subprocess.DEVNULL)
    lauf("iconutil", "-c", "icns", satz, "-o", ziel_icns)


def info_plist():
    v = version()
    return {
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": NAME,
        "CFBundleIconFile": "AppIcon",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": v,
        # Jeder Bau bekommt eine eigene Nummer, damit macOS ihn als neue Fassung behandelt.
        "CFBundleVersion": f"{v}.{os.environ.get('GITHUB_RUN_NUMBER', '0')}",
        "CFBundleDevelopmentRegion": "de",
        "CFBundleLocalizations": ["de"],
        "LSMinimumSystemVersion": MIN_MACOS,
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Quantensprung",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }


def ist_mach_o(pfad):
    if pfad.is_symlink() or not pfad.is_file():
        return False
    with open(pfad, "rb") as f:
        return f.read(4) in MACH_O


def signiere(app):
    # Von innen nach außen: erst alle mitgelieferten Programme und Bibliotheken, dann die App.
    teile = [p for p in sorted((app / "Contents" / "Resources").rglob("*")) if ist_mach_o(p)]
    print(f"Signiere {len(teile)} mitgelieferte Programmdateien …")
    for i in range(0, len(teile), 50):
        subprocess.run(["codesign", "--force", "--sign", "-", *map(str, teile[i:i + 50])], check=True)
    lauf("codesign", "--force", "--sign", "-", app)
    pruefe_signatur(app)


def pruefe_signatur(app):
    lauf("codesign", "--verify", "--deep", "--strict", app)


def baue_app(inhalt, paketordner, arbeit, triple):
    """inhalt: Ordner mit python/, app/, VERSION.txt. Er wandert in die App."""
    app = arbeit / f"{NAME}.app"
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    shutil.move(str(inhalt), str(contents / "Resources"))
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(info_plist(), f)

    arch = "x86_64" if triple.startswith("x86_64") else "arm64"
    lauf("swiftc", "-O", "-swift-version", "5", "-target", f"{arch}-apple-macos{MIN_MACOS}",
         "-o", contents / "MacOS" / NAME, paketordner / "mac" / "main.swift")

    with tempfile.TemporaryDirectory() as t:
        baue_symbol(paketordner / "mac" / "AppIcon.png", contents / "Resources" / "AppIcon.icns", Path(t))
    signiere(app)
    return app


def selbsttest(app, bild):
    """Startet die fertige App: Fenster, Seite, Bereinigen und Speichern. Prüft danach die Signatur erneut."""
    with tempfile.TemporaryDirectory() as t:
        env = dict(os.environ, PSEUDO_SELBSTTEST=str(bild), PSEUDO_ERGEBNISSE=t)
        lauf(app / "Contents" / "MacOS" / NAME, env=env, timeout=240)
    pruefe_signatur(app)   # schlägt fehl, wenn die App beim Lauf in sich selbst geschrieben hat


def verteilung(v, arch):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
    <title>{NAME}</title>
    <options customize="never" require-scripts="false" hostArchitectures="{arch}"/>
    <domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>
    <volume-check><allowed-os-versions><os-version min="{MIN_MACOS}"/></allowed-os-versions></volume-check>
    <choices-outline><line choice="app"/></choices-outline>
    <choice id="app" title="{NAME}"><pkg-ref id="{BUNDLE_ID}"/></choice>
    <pkg-ref id="{BUNDLE_ID}" version="{v}">komponente.pkg</pkg-ref>
</installer-gui-script>
"""


# Entfernt eine ältere Fassung vollständig, damit aus ihr nichts (auch keine Sperrmarkierung) übrig bleibt.
VOR_DER_INSTALLATION = f"""#!/bin/sh
if [ "$3" = "/" ]; then
    rm -rf "/Applications/{NAME}.app"
fi
exit 0
"""


def baue_pkg(app, ziel, triple):
    """Installationspaket, das die App nach „Programme" legt (und nur dorthin)."""
    arch = "x86_64" if triple.startswith("x86_64") else "arm64"
    v = version()
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        wurzel, skripte, teile = t / "wurzel", t / "skripte", t / "teile"
        for ordner in (wurzel, skripte, teile):
            ordner.mkdir()
            ordner.chmod(0o755)
        lauf("ditto", app, wurzel / app.name)
        (skripte / "preinstall").write_text(VOR_DER_INSTALLATION, encoding="utf-8")
        (skripte / "preinstall").chmod(0o755)

        bausteine = t / "bausteine.plist"
        lauf("pkgbuild", "--analyze", "--root", wurzel, bausteine)
        with open(bausteine, "rb") as f:
            eintraege = plistlib.load(f)
        for e in eintraege:
            e["BundleIsRelocatable"] = False      # nie eine Kopie an anderer Stelle „aktualisieren"
            e["BundleIsVersionChecked"] = False
        with open(bausteine, "wb") as f:
            plistlib.dump(eintraege, f)

        lauf("pkgbuild", "--root", wurzel, "--component-plist", bausteine, "--scripts", skripte,
             "--identifier", BUNDLE_ID, "--version", v, "--install-location", "/Applications",
             teile / "komponente.pkg")
        (t / "verteilung.xml").write_text(verteilung(v, arch), encoding="utf-8")
        lauf("productbuild", "--distribution", t / "verteilung.xml", "--package-path", teile, ziel)


def installationstest(pkg, bild):
    """Nur auf dem Bau-Rechner: Paket wie heruntergeladen installieren und die installierte App prüfen."""
    ziel = Path("/Applications") / f"{NAME}.app"
    marke = "com.apple.quarantine"
    wert = "0181;00000000;Firefox;"
    # Alte, gesperrte Fassung vortäuschen und das Paket selbst als „aus dem Netz geladen" markieren.
    lauf("sudo", "mkdir", "-p", ziel / "Contents" / "Resources")
    lauf("sudo", "touch", ziel / "Contents" / "Resources" / "alt.txt")
    lauf("sudo", "xattr", "-w", marke, wert, ziel)
    lauf("xattr", "-w", marke, wert, pkg)
    try:
        lauf("sudo", "installer", "-pkg", pkg, "-target", "/")
    finally:
        lauf("xattr", "-d", marke, pkg)
    if (ziel / "Contents" / "Resources" / "alt.txt").exists():
        raise SystemExit("Installationstest: Die alte Fassung wurde nicht entfernt.")
    attribute = lauf("xattr", "-r", "-l", ziel, capture_output=True, text=True).stdout
    if marke in attribute:
        raise SystemExit("Installationstest: Die installierte App trägt eine Sperrmarkierung.")
    gesperrt = [p for p in [ziel, *ziel.rglob("*")] if not p.is_symlink() and not p.stat().st_mode & 0o004]
    if gesperrt:
        raise SystemExit(f"Installationstest: nicht für alle lesbar: {gesperrt[:5]}")
    pruefe_signatur(ziel)
    selbsttest(ziel, bild)
    print("INSTALLATIONSTEST OK: installiert nach /Applications, ohne Sperrmarkierung, App läuft.")
