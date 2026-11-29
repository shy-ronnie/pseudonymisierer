"""Macht aus dem gebauten Ordner (python/, app/, VERSION.txt) eine Mac-App in einem DMG.

Läuft nur auf macOS (swiftc, sips, iconutil, codesign, hdiutil sind dort vorhanden).
Signiert wird ohne Entwicklerzertifikat („ad hoc"): macOS fragt beim ersten Start einmal nach der Freigabe.
"""
import os
import plistlib
import shutil
import subprocess
import tempfile
import time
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
    return os.environ.get("PSEUDO_VERSION", "1.1")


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
        "CFBundleVersion": v,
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


def baue_dmg(app, ziel):
    """DMG mit der App und einer Verknüpfung auf „Programme" zum Hineinziehen."""
    with tempfile.TemporaryDirectory() as t:
        buehne = Path(t)
        lauf("ditto", app, buehne / app.name)
        os.symlink("/Applications", buehne / "Applications")
        for versuch in range(1, 4):   # hdiutil meldet auf Bau-Rechnern gelegentlich „Resource busy"
            try:
                lauf("hdiutil", "create", "-volname", NAME, "-srcfolder", buehne, "-fs", "HFS+",
                     "-format", "UDZO", "-ov", ziel)
                return
            except subprocess.CalledProcessError:
                if versuch == 3:
                    raise
                time.sleep(10)
