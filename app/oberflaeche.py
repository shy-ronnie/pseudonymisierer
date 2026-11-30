#!/usr/bin/env python3
"""Pseudonymisierer – Oberfläche im Browser.

Startet einen kleinen Server, der NUR auf diesem Rechner (127.0.0.1) lauscht, und öffnet die Seite
im Standardbrowser. Es wird nichts ins Internet gesendet. Die eigentliche Arbeit macht
pseudonymisieren.py; diese Datei ist nur die Bedienung davor.

Ergebnisse liegen in ~/Pseudonymisierer-Ergebnisse/ (abweichend: Umgebungsvariable PSEUDO_ERGEBNISSE).
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

BASIS = Path(__file__).resolve().parent
KERN = BASIS / "pseudonymisieren.py"
ERGEBNISSE = Path(os.environ.get("PSEUDO_ERGEBNISSE") or (Path.home() / "Pseudonymisierer-Ergebnisse"))
TOKEN = secrets.token_urlsafe(18)
MAX_BYTES = 60 * 1024 * 1024
ERLAUBT = {".docx", ".xlsx", ".pdf", ".txt", ".md", ".csv", ".rtf"}
LAUF_ID = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
PORT = 0


def nlp_da():
    try:
        return bool(find_spec("spacy") and find_spec("de_core_news_md"))
    except Exception:
        return False


def lauf_ordner(lauf_id):
    if not LAUF_ID.match(lauf_id or ""):
        return None
    p = ERGEBNISSE / lauf_id
    return p if p.is_dir() else None


def liste_laeufe():
    aus = []
    if not ERGEBNISSE.is_dir():
        return aus
    for d in sorted(ERGEBNISSE.iterdir(), reverse=True):
        if not (d.is_dir() and LAUF_ID.match(d.name)):
            continue
        meta = {}
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        if not any(d.glob("*.zuordnung.json")):
            continue
        zeit = datetime.strptime(d.name, "%Y-%m-%d_%H%M%S")
        aus.append({
            "id": d.name,
            "zeit": zeit.strftime("%d.%m. %H:%M"),
            "label": meta.get("label", ""),
            "ersetzt": meta.get("ersetzt", ""),
            "dateien": sorted(f.name for f in d.iterdir()
                              if f.is_file() and not f.name.endswith(".zuordnung.json") and f.name != "meta.json"),
        })
    return aus


def starte_kern(args, timeout=600):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    r = subprocess.run([sys.executable, str(KERN), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=str(BASIS))
    return r.returncode, r.stdout, r.stderr


def hole_hinweise(out):
    """Trennt die maschinenlesbare Zeile vom sichtbaren Bericht."""
    m = re.search(r"^@@HINWEISE@@(.*)$", out or "", re.M)
    h = {}
    if m:
        try:
            h = json.loads(m.group(1))
        except Exception:
            h = {}
    return re.sub(r"^@@HINWEISE@@.*$\n?", "", out or "", flags=re.M), h


def fehlertext(stderr):
    zeilen = [z for z in (stderr or "").strip().splitlines() if z.strip()]
    if not zeilen:
        return "Unbekannter Fehler."
    if zeilen[0].startswith("Traceback") or any(z.startswith("Traceback") for z in zeilen):
        return "Unerwarteter Fehler: " + zeilen[-1]
    return "\n".join(zeilen)


def namen_arg(text):
    teile = []
    for z in (text or "").replace(";", "\n").splitlines():
        z = z.strip().replace(",", " ")
        z = re.sub(r"\s*=\s*", " = ", z)
        z = re.sub(r"\s+", " ", z)
        if z:
            teile.append(z)
    return ",".join(teile)


def optionen_args(opt):
    a = []
    for feld, flag in (("namen", "--namen"), ("ignorieren", "--ignorieren"), ("begriffe", "--begriffe")):
        w = namen_arg(opt.get(feld, ""))
        if w:
            a.append(f"{flag}={w}")
    if opt.get("orte"):
        a.append("--orte")
    if opt.get("orgs"):
        a.append("--orgs")
    return a


def oeffne_ordner(pfad):
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(pfad)])
        elif os.name == "nt":
            os.startfile(str(pfad))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(pfad)])
        return True
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "Pseudonymisierer"

    def log_message(self, *a):
        pass

    # ---- Hilfen ----
    def _host_ok(self):
        return (self.headers.get("Host") or "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _token_ok(self, q):
        return secrets.compare_digest((self.headers.get("X-Token") or (q.get("t") or [""])[0]), TOKEN)

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _abweisen(self, code=403, text="Nicht erlaubt."):
        b = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    # ---- GET ----
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._host_ok():
            return self._abweisen()
        if u.path == "/":
            if not self._token_ok(q):
                return self._abweisen(403, "Bitte die Seite über das Startsymbol öffnen.")
            b = SEITE.replace("__TOKEN__", TOKEN).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)
            return
        if not self._token_ok(q):
            return self._abweisen()
        if u.path == "/api/status":
            return self._json({"nlp": nlp_da(), "ordner": str(ERGEBNISSE)})
        if u.path == "/api/laeufe":
            return self._json({"laeufe": liste_laeufe()})
        if u.path == "/api/datei":
            d = lauf_ordner((q.get("lauf") or [""])[0])
            name = (q.get("name") or [""])[0]
            if not d or "/" in name or "\\" in name or name.endswith(".zuordnung.json") or name == "meta.json":
                return self._abweisen(404, "Nicht gefunden.")
            f = d / name
            if not f.is_file():
                return self._abweisen(404, "Nicht gefunden.")
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
            self.end_headers()
            self.wfile.write(data)
            return
        self._abweisen(404, "Nicht gefunden.")

    # ---- POST ----
    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not (self._host_ok() and self._token_ok(q)):
            return self._abweisen()
        laenge = int(self.headers.get("Content-Length") or 0)
        if laenge > MAX_BYTES:
            return self._json({"ok": False, "fehler": "Die Datei ist zu groß (Grenze 60 MB)."}, 413)
        body = self.rfile.read(laenge) if laenge else b""
        try:
            opt = json.loads(unquote(self.headers.get("X-Optionen") or "{}"))
        except Exception:
            opt = {}
        name = unquote(self.headers.get("X-Dateiname") or "")
        try:
            if u.path == "/api/pruefen":
                return self._json(self.lauf(body, name, opt, nur_pruefen=True))
            if u.path == "/api/bereinigen":
                return self._json(self.lauf(body, name, opt, nur_pruefen=False))
            if u.path == "/api/zurueck":
                return self._json(self.zurueck(body, name, opt))
            if u.path == "/api/oeffnen":
                d = lauf_ordner(opt.get("lauf", "")) if opt.get("lauf") else ERGEBNISSE
                if d is None:
                    return self._json({"ok": False, "fehler": "Ordner nicht gefunden."})
                ERGEBNISSE.mkdir(parents=True, exist_ok=True)
                return self._json({"ok": oeffne_ordner(d), "pfad": str(d)})
            if u.path == "/api/loeschen":
                d = lauf_ordner(opt.get("lauf", ""))
                if d is None:
                    return self._json({"ok": False, "fehler": "Lauf nicht gefunden."})
                shutil.rmtree(d)
                return self._json({"ok": True})
            if u.path == "/api/ende":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
        except subprocess.TimeoutExpired:
            return self._json({"ok": False, "fehler": "Das Dokument braucht ungewöhnlich lange. Abgebrochen."})
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "fehler": f"Unerwarteter Fehler: {e}"})
        self._abweisen(404, "Nicht gefunden.")

    def lauf(self, body, name, opt, nur_pruefen):
        ext = Path(name).suffix.lower()
        if ext not in ERLAUBT:
            return {"ok": False, "fehler": f"Dieses Format wird nicht unterstützt. Möglich: "
                                           f"{' '.join(sorted(ERLAUBT))}"}
        if not body:
            return {"ok": False, "fehler": "Die Datei ist leer."}
        with tempfile.TemporaryDirectory(prefix="pseudo_") as tmp:
            # Neutraler Dateiname: Der Originalname kann selbst einen Namen enthalten.
            quelle = Path(tmp) / f"Dokument{ext}"
            quelle.write_bytes(body)
            if nur_pruefen:
                rc, out, err = starte_kern(["pruefen", str(quelle), *optionen_args(opt), "--hinweise-json"])
                if rc != 0:
                    return {"ok": False, "fehler": fehlertext(err)}
                out, hin = hole_hinweise(out)
                out = out.replace("mit --namen ergänzen und neu laufen lassen",
                                  "unter „Zusätzlich schützen“ eintragen und neu bereinigen")
                return {"ok": True, "bericht": out, "gespeichert": False, "hinweise": hin}
            lauf_id = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            ordner = ERGEBNISSE / lauf_id
            ordner.mkdir(parents=True, exist_ok=True)
            rc, out, err = starte_kern(["hin", str(quelle), *optionen_args(opt), f"--ausgabe={ordner}", "--hinweise-json"])
            if rc != 0:
                shutil.rmtree(ordner, ignore_errors=True)
                return {"ok": False, "fehler": fehlertext(err)}
            out, hin = hole_hinweise(out)
            m = re.search(r"Ersetzt:\s*(.+)", out)
            meta = {"label": name, "ersetzt": m.group(1).strip() if m else "", "endung": ext}
            (ordner / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            bericht = ""
            pb = ordner / "Dokument.pruefbericht.md"
            if pb.exists():
                bericht = pb.read_text(encoding="utf-8")
                bericht = bericht.replace("mit --namen ergänzen und neu laufen lassen",
                                          "unter „Zusätzlich schützen“ eintragen und neu bereinigen")
            hochladen = [f.name for f in ordner.iterdir()
                         if f.name.startswith("Dokument_pseudonym")]
            return {"ok": True, "lauf": lauf_id, "bericht": bericht, "hochladen": hochladen[0] if hochladen else "",
                    "warnung": "WARNUNG" in out, "pruefen": "PRÜFEN" in out, "ordner": str(ordner),
                    "gespeichert": True, "hinweise": hin}

    def zurueck(self, body, name, opt):
        d = lauf_ordner(opt.get("lauf", ""))
        if d is None:
            return {"ok": False, "fehler": "Der gewählte Lauf wurde nicht gefunden."}
        zu = next(iter(d.glob("*.zuordnung.json")), None)
        if zu is None:
            return {"ok": False, "fehler": "In diesem Lauf fehlt die Zuordnung."}
        if opt.get("text"):
            body, ext = opt["text"].encode("utf-8"), ".txt"
        else:
            ext = Path(name).suffix.lower()
            if ext not in ERLAUBT:
                return {"ok": False, "fehler": "Dieses Format wird nicht unterstützt."}
        if not body:
            return {"ok": False, "fehler": "Keine Antwort angegeben."}
        with tempfile.TemporaryDirectory(prefix="pseudo_") as tmp:
            antwort = Path(tmp) / f"Antwort{ext}"
            antwort.write_bytes(body)
            rc, out, err = starte_kern(["zurueck", str(antwort), f"--zuordnung={zu}"])
            if rc != 0:
                return {"ok": False, "fehler": fehlertext(err)}
            ergebnis = next(iter(Path(tmp).glob("Antwort_klartext*")), None)
            if ergebnis is None:
                return {"ok": False, "fehler": "Es ist kein Ergebnis entstanden."}
            n = 1
            while any(d.glob(f"Antwort-{n:02d}_klartext.*")):
                n += 1
            ziel = d / f"Antwort-{n:02d}_klartext{ergebnis.suffix}"
            shutil.copy2(ergebnis, ziel)
        hinweise = [z.strip() for z in out.splitlines()
                    if z.startswith(("Unbekannte Platzhalter", "Noch offene Platzhalter"))]
        text = ""
        if ziel.suffix.lower() in (".txt", ".md", ".csv") and ziel.stat().st_size < 400_000:
            text = ziel.read_text(encoding="utf-8", errors="replace")
        return {"ok": True, "lauf": d.name, "datei": ziel.name, "hinweise": hinweise, "text": text}


def main():
    global PORT
    ERGEBNISSE.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    PORT = srv.server_address[1]
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print("Pseudonymisierer läuft. Diese Seite öffnet sich im Browser:")
    print(f"  {url}")
    print("Dieses Fenster offen lassen, solange du arbeitest. Beenden: Schaltfläche 'Beenden' im Browser "
          "oder dieses Fenster schließen.")
    if not os.environ.get("PSEUDO_KEIN_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    if os.environ.get("PSEUDO_APP"):
        # Die Mac-App hält die Eingabe offen. Endet die App (auch durch einen Absturz), endet der Server.
        def warte_auf_app():
            sys.stdin.buffer.read()
            srv.shutdown()
        threading.Thread(target=warte_auf_app, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


SEITE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pseudonymisierer · Quantensprung</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg%20id%3D%22Ebene_1%22%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20version%3D%221.1%22%20viewBox%3D%220%200%20283.5%20283.5%22%3E%20%3Crect%20fill%3D%22%23114d5c%22%20x%3D%220%22%20width%3D%22283.5%22%20height%3D%22283%22%20rx%3D%2237.4%22%20ry%3D%2237.4%22%2F%3E%20%3Cpath%20fill%3D%22%235dbfbe%22%20fill-opacity%3D%22.2%22%20d%3D%22M0%2C167.4v78.6c0%2C20.6%2C16.8%2C37.5%2C37.3%2C37.5h208.9c20.5%2C0%2C37.3-16.9%2C37.3-37.5V97.5L0%2C167.4Z%22%2F%3E%20%3Cg%3E%20%3Cpath%20fill%3D%22%23fff%22%20d%3D%22M221.2%2C40.5h13v1.7q-1.2.5-2.3.9t-2.2.5l-11.8%2C15.7q1.5%2C2%2C3.4%2C4.4%2C1.9%2C2.4%2C4%2C5%2C2.1%2C2.5%2C4.3%2C5.1%2C2.2%2C2.7%2C4.3%2C5l2.8%2C1.4v1.5h-7.3l-2-1.4q-3.5-4.1-6.9-8.8-3.5-4.7-6.7-9.5h-2.9v16.6q2.7.5%2C4.4%2C1.4v1.7h-14.8v-1.7q2.3-.9%2C4.8-1.4v-35q-2.6-.3-4.8-1.4v-1.7h14.8v1.7q-.9.4-2%2C.8-1.1.3-2.4.6v16.4l3.6-.9%2C10.9-15.5q-1.1-.3-2.2-.6-1.1-.4-2-.8V40.5Z%22%2F%3E%20%3Cpath%20fill%3D%22%23fff%22%20d%3D%22M256.9%2C81.7h-15.1v-1.7q2.3-1.1%2C4.7-1.4v-35q-1.1-.2-2.3-.6t-2.4-.8v-1.7h15.1v1.7q-1.1.4-2.3.8-1.3.4-2.4.6v35q1.2.2%2C2.4.6%2C1.3.3%2C2.3.8V81.7Z%22%2F%3E%20%3C%2Fg%3E%20%3Cg%3E%20%3Cpath%20fill%3D%22%23fff%22%20d%3D%22M29.9%2C116.7q0-19.5%2C5.3-36.2t15.2-28.8%2C24.5-19%2C32.9-6.7%2C32.9%2C6.7%2C24.4%2C19%2C15.2%2C28.8%2C5.3%2C36.2-5.3%2C36.3-15.2%2C28.8-24.4%2C18.9-32.9%2C6.8-32.9-6.8-24.5-18.9-15.2-28.8T29.9%2C116.7ZM56.2%2C116.7q0%2C16.1%2C3.3%2C30.3%2C3.3%2C14.1%2C10%2C24.6%2C6.6%2C10.6%2C16.7%2C16.7%2C10%2C6.2%2C23.8%2C6.2%2C12.5%2C0%2C21.8-6.2%2C9.4-6.1%2C15.4-16.7%2C6-10.5%2C9.1-24.6%2C3-14.2%2C3-30.3%2C0-16-3.2-30.2-3.2-14.1-9.8-24.7-6.6-10.5-16.7-16.7-10-6.1-23.8-6.1-13.5%2C0-22.9%2C6.1-9.5%2C6.2-15.4%2C16.7-5.9%2C10.6-8.6%2C24.7Q56.2%2C100.7%2C56.2%2C116.7Z%22%2F%3E%20%3Cpath%20fill%3D%22%23fff%22%20d%3D%22M201.6%2C236q-9.8%2C9-20.1%2C15.4t-22.1%2C6.2q-10.1%2C0-21.2-3.8-11-3.8-23.5-9-12.5-5.3-26.7-11.1-14.1-5.7-30.5-10l-1-4.7c6.3-.9%2C11.9-1.1%2C18.9-1.1s16.2%2C1%2C24.2%2C3q11.9%2C3.1%2C23.9%2C6.6%2C12%2C3.5%2C24.3%2C6.5%2C12.3%2C3%2C25.1%2C3%2C6.6%2C0%2C13.5-1%2C6.8-1%2C14-3.5L201.6%2C236Z%22%2F%3E%20%3C%2Fg%3E%20%3C%2Fsvg%3E">
<style>
:root{--t:#114D5C;--t2:#0C3B47;--mint:#5DBFBE;--bg:#F3F7F7;--li:#CBD7D9;--gr:#4F6469;--tx:#1B2B2F;--or:#D98A3D;--orx:#8A4A0E;--orb:#FFF8EE;--orl:#E3B27A;
--ok:#1d6b3a;--okb:#e8f4ec;--er:#a12626;--erb:#fbe9e9}
*{box-sizing:border-box}
html,body{margin:0}
body{background:var(--bg);color:var(--tx);font:15px/1.55 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;min-height:100vh;display:flex;flex-direction:column}
.band{position:relative;background:var(--t);padding:14px 22px;display:flex;align-items:center;gap:14px;overflow:hidden}
.band svg.welle{position:absolute;right:0;top:0;height:100%;width:min(420px,60%)}
.band .logo{position:relative;flex:none;width:42px;height:42px}
.band .tt{position:relative;flex:1;min-width:0}
.band h1{margin:0;font-size:20px;font-weight:600;color:#fff;line-height:1.2;white-space:nowrap}
.band .sub{color:#9FD6D5;font-size:12.5px}
.band .chip{position:relative;border:1px solid rgba(159,214,213,.5);border-radius:999px;padding:3px 12px;color:#D6F0EF;font-size:12.5px;white-space:nowrap}
.band .chip .k{display:none}
.band .chip i{font-style:normal;color:var(--mint)}
main{flex:1;width:100%;max-width:820px;margin:0 auto;padding:18px 22px 40px}
.tabs{display:flex;gap:8px;margin:0 0 14px}
.tab{flex:1;display:flex;gap:9px;align-items:flex-start;padding:9px 11px;border:1px solid var(--li);background:#fff;border-radius:9px;cursor:pointer;font:inherit;color:var(--gr);text-align:left}
.tab .n{flex:none;width:22px;height:22px;border-radius:50%;background:#8FA7AC;color:#fff;font-size:12px;font-weight:600;display:flex;align-items:center;justify-content:center;margin-top:1px}
.tab b{display:block;color:var(--tx);font-weight:600}
.tab .sub{display:block;font-size:12.5px;line-height:1.3}
.tab.on{border-color:var(--t);box-shadow:inset 0 0 0 1px var(--t)}
.tab.on .n{background:var(--t)}
.tab.on b{color:var(--t)}
.tab.aus{background:var(--orb);border-color:var(--orl)}
.tab.aus .n{background:var(--or)}
.tab.aus b,.tab.aus .sub{color:var(--orx)}
.tab.aus.on{border-color:var(--or);box-shadow:inset 0 0 0 1px var(--or)}
.karte{background:#fff;border:1px solid var(--li);border-top:3px solid var(--t);border-radius:0 0 10px 10px;padding:16px 18px;margin-bottom:14px}
.karte.or{border-top-color:var(--or)}
.karte h2{margin:0 0 8px;font-size:16px;font-weight:600}
label{display:block;font-weight:600;margin:14px 0 4px}
.hilfe{color:var(--gr);font-size:13px;margin:2px 0 6px}
textarea,select{width:100%;font:inherit;padding:8px 10px;border:1px solid #B5C4C7;border-radius:6px;background:#fff;color:var(--tx)}
textarea{min-height:64px;resize:vertical}
textarea::placeholder{color:#9AACB0}
.drop{border:2px dashed #8FB0B5;border-radius:10px;padding:24px 14px;text-align:center;color:var(--gr);cursor:pointer;background:#FAFCFC}
.drop.ueber{border-color:var(--t);background:#E8F1F2}
.drop.voll{border-style:solid;border-color:var(--t);color:var(--tx)}
.drop small{display:block;margin-top:4px}
button.b{font:inherit;padding:9px 18px;border-radius:8px;border:1px solid var(--t);cursor:pointer}
button.pri{background:var(--t);color:#fff}
button.sek{background:#fff;color:var(--t)}
button.b:disabled{opacity:.45;cursor:default}
button.klein{font:inherit;font-size:13px;padding:5px 12px;border-radius:7px;border:1px solid var(--t);cursor:pointer}
.zeile{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:16px}
.box{border-radius:8px;padding:11px 14px;margin:12px 0;border:1px solid}
.box.ok{background:var(--okb);border-color:#9fcfb0;color:var(--ok)}
.box.wa{background:var(--orb);border-color:var(--orl);color:var(--orx)}
.box.er{background:var(--erb);border-color:#e3a3a3;color:var(--er)}
.box.gr{background:#EEF1F2;border-color:#C3CDD0;color:var(--tx)}
.box b{display:block;margin-bottom:2px}
.bericht{font-size:14px}
.bericht h3{font-size:14px;margin:14px 0 4px}
.bericht ul{margin:2px 0 6px;padding-left:20px}
.bericht p{margin:4px 0}
code.p{font-family:ui-monospace,Menlo,Consolas,monospace;background:#DCEEEE;color:#0C3B47;padding:1px 5px;border-radius:4px;font-size:.88em;white-space:nowrap}
.vor{background:#FAFCFC;border:1px solid var(--li);border-radius:8px;padding:10px 12px;line-height:1.85;white-space:pre-wrap;word-wrap:break-word;max-height:280px;overflow:auto;font-size:14px}
.mk{background:#FFF0DF;color:var(--orx);padding:1px 4px;border-radius:4px;border-bottom:2px solid var(--or)}
.sn{background:#EEF1F2;padding:1px 4px;border-radius:4px;border-bottom:2px solid #8FA0A4}
.kand{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:8px}
.kand span.w{font-weight:600}
.kand .bt{display:flex;gap:8px}
details{margin-top:12px}
summary{cursor:pointer;color:var(--t);font-weight:600}
details.opt{border:1px solid var(--li);border-radius:9px;background:#fff;margin-top:14px;overflow:hidden}
details.opt>summary{padding:10px 12px;background:var(--bg);display:flex;justify-content:space-between;align-items:center;list-style:none}
details.opt>summary::-webkit-details-marker{display:none}
details.opt>summary .o{font-weight:400;color:var(--gr);font-size:13px}
details.opt[open]>summary{background:#E1ECEC;border-bottom:1px solid var(--li)}
details.opt .in{padding:4px 12px 12px}
details.kl{margin-top:10px}
details.kl summary{font-weight:400;text-decoration:underline;font-size:13px}
.cb{display:flex;gap:8px;align-items:flex-start;margin:8px 0;font-weight:400}
.kopie{display:flex;gap:8px;align-items:stretch}
.kopie div{flex:1;background:#E8F1F2;border-radius:6px;padding:9px 12px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:14px}
.warn{font-weight:700;color:var(--er)}
footer.rand{background:#E1ECEC;border-top:1px solid var(--li);padding:9px 22px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;color:#3F5A60;font-size:13px}
footer.rand a{color:var(--t);cursor:pointer;text-decoration:underline}
.spin{display:inline-block;width:14px;height:14px;border:2px solid #cbd3e0;border-top-color:var(--t);border-radius:50%;animation:s .8s linear infinite;vertical-align:-2px;margin-right:6px}
@keyframes s{to{transform:rotate(360deg)}}
.hidden{display:none}
@media(max-width:600px){
 .band{padding:11px 14px}.band h1{font-size:17px}.band .sub{display:none}.band .chip{font-size:11.5px;padding:2px 9px}.band .chip .l{display:none}.band .chip .k{display:inline}
 main{padding:14px 12px 30px}
 .tab{padding:8px 6px;gap:6px;flex-direction:column;align-items:center;text-align:center}.tab .sub{display:none}.tab b{font-size:13px}
 .zeile button,.zeile a{width:100%}.zeile a button{width:100%}
 .kand .bt{width:100%}.kand .bt button{flex:1}
 footer.rand{padding:9px 14px}
}
</style></head><body>
<div class="band">
<svg class="welle" viewBox="0 0 420 70" preserveAspectRatio="none" aria-hidden="true"><path d="M0,70 C110,62 250,10 420,0 L420,70 Z" fill="#5DBFBE" fill-opacity="0.16"/></svg>
<svg class="logo" viewBox="0 0 283.5 283.5" role="img" aria-label="Quantensprung"><rect width="283.5" height="283" rx="37.4" fill="#0C3B47" stroke="#5DBFBE" stroke-opacity="0.55" stroke-width="5"/><path fill="#fff" d="M221.2,40.5h13v1.7q-1.2.5-2.3.9t-2.2.5l-11.8,15.7q1.5,2,3.4,4.4,1.9,2.4,4,5,2.1,2.5,4.3,5.1,2.2,2.7,4.3,5l2.8,1.4v1.5h-7.3l-2-1.4q-3.5-4.1-6.9-8.8-3.5-4.7-6.7-9.5h-2.9v16.6q2.7.5,4.4,1.4v1.7h-14.8v-1.7q2.3-.9,4.8-1.4v-35q-2.6-.3-4.8-1.4v-1.7h14.8v1.7q-.9.4-2,.8-1.1.3-2.4.6v16.4l3.6-.9,10.9-15.5q-1.1-.3-2.2-.6-1.1-.4-2-.8V40.5Z"/><path fill="#fff" d="M256.9,81.7h-15.1v-1.7q2.3-1.1,4.7-1.4v-35q-1.1-.2-2.3-.6t-2.4-.8v-1.7h15.1v1.7q-1.1.4-2.3.8-1.3.4-2.4.6v35q1.2.2,2.4.6,1.3.3,2.3.8V81.7Z"/><path fill="#fff" d="M29.9,116.7q0-19.5,5.3-36.2t15.2-28.8,24.5-19,32.9-6.7,32.9,6.7,24.4,19,15.2,28.8,5.3,36.2-5.3,36.3-15.2,28.8-24.4,18.9-32.9,6.8-32.9-6.8-24.5-18.9-15.2-28.8T29.9,116.7ZM56.2,116.7q0,16.1,3.3,30.3,3.3,14.1,10,24.6,6.6,10.6,16.7,16.7,10,6.2,23.8,6.2,12.5,0,21.8-6.2,9.4-6.1,15.4-16.7,6-10.5,9.1-24.6,3-14.2,3-30.3,0-16-3.2-30.2-3.2-14.1-9.8-24.7-6.6-10.5-16.7-16.7-10-6.1-23.8-6.1-13.5,0-22.9,6.1-9.5,6.2-15.4,16.7-5.9,10.6-8.6,24.7Q56.2,100.7,56.2,116.7Z"/><path fill="#fff" d="M201.6,236q-9.8,9-20.1,15.4t-22.1,6.2q-10.1,0-21.2-3.8-11-3.8-23.5-9-12.5-5.3-26.7-11.1-14.1-5.7-30.5-10l-1-4.7c6.3-.9,11.9-1.1,18.9-1.1s16.2,1,24.2,3q11.9,3.1,23.9,6.6,12,3.5,24.3,6.5,12.3,3,25.1,3,6.6,0,13.5-1,6.8-1,14-3.5L201.6,236Z"/></svg>
<div class="tt"><h1>Pseudonymisierer</h1><div class="sub">Quantensprung · KI-Befähigung und Medienpraxis</div></div>
<div class="chip"><i>●</i> <span class="l">Lokal · nichts verlässt diesen Rechner</span><span class="k">Lokal</span></div>
</div>
<main>
<div id="nlpwarn" class="box wa hidden"><b>Sprachmodell fehlt</b>Ohne das lokale Sprachmodell erkennt das Programm Namen nur über deine Eingaben und über Anreden wie „Frau“ oder „Dr.“. Bitte die Einrichtung noch einmal ausführen.</div>

<div class="tabs">
<button class="tab on" data-t="t1"><span class="n">1</span><span><b>Bereinigen</b><span class="sub">Namen durch Platzhalter ersetzen</span></span></button>
<button class="tab aus" data-t="t2"><span class="n">2</span><span><b>Auswerten lassen</b><span class="sub">Hier verlassen die Daten den Rechner</span></span></button>
<button class="tab" data-t="t3"><span class="n">3</span><span><b>Zurücksetzen</b><span class="sub">Namen wieder einsetzen</span></span></button>
</div>

<section id="t1">
<div class="karte">
<h2>Dokument wählen</h2>
<div class="drop" id="drop1" tabindex="0">Datei hierher ziehen oder tippen<small>Word, Excel, PDF mit Text, Textdatei, RTF</small></div>
<input type="file" id="f1" class="hidden" accept=".docx,.xlsx,.pdf,.txt,.md,.csv,.rtf">
<p class="hilfe" style="margin-top:10px">Automatisch ersetzt werden Namen, E-Mail-Adressen, Telefonnummern, IBAN und Adressen. Gesundheits- oder Familienangaben bleiben im Text.</p>
<details class="opt" id="opt"><summary><span>Zusätzlich schützen</span><span class="o">optional</span></summary>
<div class="in">
<p class="hilfe">Du willst sichergehen, dass bestimmte Namen oder Begriffe nicht durchrutschen? Trage sie hier ein. Leer lassen ist in Ordnung.</p>
<label for="namen">Personen</label>
<textarea id="namen" placeholder="Anna Müller"></textarea>
<label for="begriffe">Orte, Vereine, Begriffe</label>
<textarea id="begriffe" placeholder="Musterverein Beispielstadt"></textarea>
<div class="hilfe">Ein Eintrag pro Zeile.</div>
<details class="kl"><summary>Mehrere Schreibweisen einer Person?</summary>
<p class="hilfe">Verbinde sie mit einem Gleichheitszeichen, zum Beispiel <code class="p">Anna Müller = Anni = Müller</code>. Alle drei werden zu derselben Person. Beim Zurücksetzen erscheint die erste Schreibweise.</p></details>
<details class="kl"><summary>Etwas darf stehen bleiben?</summary>
<p class="hilfe">Wörter, die das Programm fälschlich ersetzen würde. Ein Eintrag pro Zeile.</p>
<textarea id="ignorieren" style="min-height:52px"></textarea></details>
</div></details>
<div class="zeile">
<button class="b pri" id="bHin" disabled>Bereinigen</button>
<button class="b sek" id="bPruefen" disabled>Erst prüfen (nichts wird gespeichert)</button>
</div>
</div>
<div id="res1"></div>
</section>

<section id="t2" class="hidden">
<div class="karte or">
<div class="box wa" style="margin-top:0"><b>Hier verlassen Daten deinen Rechner</b>Die bereinigte Datei geht an ein KI-Werkzeug im Internet.</div>
<h2>Bereinigte Datei in die KI laden</h2>
<p>Lade nur die Datei hoch, die Schritt 1 erzeugt hat, nie die Datei mit der Zuordnung. Gib dazu diese Anweisung mit:</p>
<div class="kopie"><div id="anw">Verwende die Platzhalter wie [PERSON_01] im Text unverändert.</div><button class="b sek" id="bAnw">Kopieren</button></div>
<p class="hilfe" style="margin-top:12px">Ergänze dann deine eigentliche Aufgabe, zum Beispiel „Schreibe einen kurzen Gesprächsvermerk für die Akte“.</p>
<h2 style="margin-top:20px">Antwort sichern</h2>
<p>Speichere die Antwort als Datei (Word, Text, PDF) oder kopiere den Text. Beides geht in Schritt 3.</p>
<p class="hilfe">Prüfe vor dem Hochladen, ob in deinem KI-Werkzeug das Training mit deinen Eingaben ausgeschaltet ist und ob du ein Konto mit Vertrag zur Auftragsverarbeitung nutzt. Bereinigt heißt nicht anonym: Rolle, Ort und Anlass können eine Person weiterhin verraten. Das Programm ersetzt Namen und feste Datenformen, es entfernt keine sensiblen Inhalte.</p>
</div>
</section>

<section id="t3" class="hidden">
<div class="karte">
<h2>Antwort zurücksetzen</h2>
<label for="lauf">Zu welchem Dokument gehört die Antwort?</label>
<select id="lauf"></select>
<div class="hilfe" id="laufhinweis"></div>
<label>Antwort der KI</label>
<div class="drop" id="drop3" tabindex="0">Antwort-Datei hierher ziehen oder tippen<small>oder unten den Text einfügen</small></div>
<input type="file" id="f3" class="hidden" accept=".docx,.xlsx,.pdf,.txt,.md,.csv,.rtf">
<textarea id="antwortText" placeholder="Hier den kopierten Antworttext einfügen" style="margin-top:10px;min-height:92px"></textarea>
<div class="zeile">
<button class="b pri" id="bZurueck" disabled>Namen zurücksetzen</button>
<button class="b sek" id="bLoesch" disabled>Diesen Lauf löschen</button>
</div>
</div>
<div id="res3"></div>
</section>
</main>
<footer class="rand"><span>&#128274; Ergebnisse liegen im Ordner <a id="ordnerLink">Pseudonymisierer-Ergebnisse</a>. Die Zuordnung darin nie hochladen.</span><a id="ende">Beenden</a></footer>
<script>
const TOKEN="__TOKEN__";
const $=s=>document.querySelector(s);
let datei1=null,datei3=null,laeufe=[],letzteAktion="pruefen",letzterLauf=null;
function api(pfad,opt,datei,body){
  const h={"X-Token":TOKEN,"X-Optionen":encodeURIComponent(JSON.stringify(opt||{})),"X-Dateiname":encodeURIComponent(datei?datei.name:"")};
  return fetch(pfad,{method:"POST",headers:h,body:body||datei||""}).then(r=>r.json());
}
function esc(s){return String(s).replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]))}
function rx(s){return s.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")}
function md(t){
  const out=[];let liste=false;
  for(const z of t.split("\n")){
    let m;
    if(m=z.match(/^#{1,3}\s+(.*)/)){if(liste){out.push("</ul>");liste=false}out.push("<h3>"+inl(m[1])+"</h3>")}
    else if(m=z.match(/^-\s+(.*)/)){if(!liste){out.push("<ul>");liste=true}out.push("<li>"+inl(m[1])+"</li>")}
    else if(z.trim()===""){if(liste){out.push("</ul>");liste=false}}
    else{if(liste){out.push("</ul>");liste=false}out.push("<p>"+inl(z)+"</p>")}
  }
  if(liste)out.push("</ul>");return out.join("");
}
function inl(s){return esc(s).replace(/\*\*(.+?)\*\*/g,"<b>$1</b>").replace(/(\[[A-ZÄÖÜ]+_\d+(?:_(?:VOR|NACH))?\])/g,'<code class="p">$1</code>')}
function dl(lauf,name){return "/api/datei?lauf="+encodeURIComponent(lauf)+"&name="+encodeURIComponent(name)+"&t="+TOKEN}
function busy(el,text){el.innerHTML='<div class="box wa"><span class="spin"></span>'+text+'</div>'}
function fehler(el,r){el.innerHTML='<div class="box er"><b>Das hat nicht geklappt</b>'+esc(r.fehler).replace(/\n/g,"<br>")+"</div>"}
function zuTab(id){
  document.querySelectorAll("section").forEach(s=>s.classList.toggle("hidden",s.id!==id));
  document.querySelectorAll(".tab").forEach(b=>b.classList.toggle("on",b.dataset.t===id));
  if(id==="t3")ladeLaeufe();
}
document.querySelectorAll(".tab").forEach(b=>b.onclick=()=>zuTab(b.dataset.t));

function dropzone(zone,input,setzen){
  zone.onclick=()=>input.click();
  zone.onkeydown=e=>{if(e.key==="Enter"||e.key===" ")input.click()};
  input.onchange=()=>{if(input.files[0])setzen(input.files[0])};
  ["dragenter","dragover"].forEach(ev=>zone.addEventListener(ev,e=>{e.preventDefault();zone.classList.add("ueber")}));
  ["dragleave","drop"].forEach(ev=>zone.addEventListener(ev,e=>{e.preventDefault();zone.classList.remove("ueber")}));
  zone.addEventListener("drop",e=>{if(e.dataTransfer.files[0])setzen(e.dataTransfer.files[0])});
}
function zeigeDatei(zone,f){zone.classList.add("voll");zone.innerHTML="<b>"+esc(f.name)+"</b><small>Anderes Dokument: erneut tippen oder ziehen</small>"}
dropzone($("#drop1"),$("#f1"),f=>{datei1=f;zeigeDatei($("#drop1"),f);$("#bPruefen").disabled=false;$("#bHin").disabled=false;$("#res1").innerHTML="";letzterLauf=null});
dropzone($("#drop3"),$("#f3"),f=>{datei3=f;zeigeDatei($("#drop3"),f);$("#antwortText").value="";pruefeZurueck()});
["dragover","drop"].forEach(ev=>window.addEventListener(ev,e=>e.preventDefault()));

function optionen(){return{namen:$("#namen").value,begriffe:$("#begriffe").value,ignorieren:$("#ignorieren").value}}

function vorschauHtml(h){
  const alt=[];
  (h.klartext||[]).forEach(k=>alt.push({t:k.text,c:"mk"}));
  (h.sensibel||[]).forEach(w=>alt.push({t:w,c:"sn"}));
  alt.sort((a,b)=>b.t.length-a.t.length);
  const teile=["\\[[A-ZÄÖÜ]+_\\d+(?:_(?:VOR|NACH))?\\]"].concat(alt.map(a=>rx(a.t)));
  const re=new RegExp(teile.join("|"),"gi");
  let o="",pos=0,m;const t=h.vorschau||"";
  while((m=re.exec(t))){
    o+=esc(t.slice(pos,m.index));
    const hit=m[0];
    if(/^\[[A-ZÄÖÜ]+_\d+/.test(hit))o+='<code class="p">'+esc(hit)+"</code>";
    else{const a=alt.find(x=>x.t.toLowerCase()===hit.toLowerCase());o+='<span class="'+(a?a.c:"mk")+'">'+esc(hit)+"</span>"}
    pos=m.index+hit.length;if(m[0].length===0)re.lastIndex++;
  }
  o+=esc(t.slice(pos));
  return o;
}
function zeigeErgebnis(r){
  const h=r.hinweise||{},ziel=$("#res1");let kopf="";
  const klar=(h.klartext||[]);
  if(!r.gespeichert)kopf='<div class="box gr"><b>Nur geprüft</b>Es wurde nichts gespeichert. So würde bereinigt.</div>';
  else if(r.warnung)kopf='<div class="box er"><b>Nicht hochladen: In der Datei stehen noch Angaben</b>Details im Bericht unten. Ergänze die Angaben unter „Zusätzlich schützen“ und bereinige neu.</div>';
  else if(klar.length)kopf='<div class="box wa"><b>Bitte kurz prüfen, bevor du hochlädst</b>Unten stehen Wörter, die noch im Klartext bleiben.</div>';
  else kopf='<div class="box ok"><b>Bereinigt</b>Das Programm hat nichts Weiteres gefunden. Es erkennt aber nicht jeden Namen. Lies die Vorschau unten kurz durch, bevor du hochlädst.</div>';
  let h2='<div class="karte"><h2>Das erhält die KI</h2><div class="vor">'+vorschauHtml(h)+"</div>"+'<p class="hilfe">Platzhalter in eckigen Klammern setzt Schritt 3 wieder durch die Namen ein.'+(h.gekuerzt?' Gekürzt dargestellt, die Datei enthält den ganzen Text.':"")+"</p>"+"</div>";
  if(klar.length){
    h2+='<div class="box wa" id="klar"><b>Das steht noch im Klartext</b>Diese Wörter könnten auf Personen oder Orte hinweisen.';
    klar.forEach((k,i)=>{h2+='<div class="kand" data-i="'+i+'"><span class="w">'+esc(k.text)+'</span><span class="bt"><button class="klein pri b" data-a="ersetzen">Auch ersetzen</button><button class="klein sek b" data-a="bleibt">Bleibt so</button></span></div>'});
    h2+="</div>";
  }
  if((h.sensibel||[]).length){
    h2+='<div class="box gr"><b>Sensible Angaben im Text</b>'+h.sensibel.map(w=>"„"+esc(w)+"“").join(", ")+(h.sensibel.length>1?' werden':' wird')+' nicht ersetzt. Prüfe, ob die KI das braucht. Sonst streiche es im Dokument.</div>';
  }
  if(r.gespeichert){
    h2+='<div class="karte"><div class="zeile" style="margin-top:0"><a href="'+dl(r.lauf,r.hochladen)+'"><button class="b pri">Bereinigte Datei laden</button></a><button class="b sek" id="oeffne">Ordner zeigen</button></div><p class="hilfe" style="margin-top:10px">Die Zuordnung (Namen und Platzhalter) bleibt im Ordner und wird <span class="warn">nie hochgeladen</span>.</p></div>';
  }
  h2+='<details><summary>Genauer Bericht</summary><div class="karte bericht" style="margin-top:8px">'+md(r.bericht)+"</div></details>";
  ziel.innerHTML=kopf+h2;
  if(r.gespeichert){$("#oeffne").onclick=()=>api("/api/oeffnen",{lauf:r.lauf})}
  document.querySelectorAll(".kand button").forEach(b=>b.onclick=()=>kandidat(b,klar));
}
async function kandidat(b,klar){
  const zeile=b.closest(".kand"),k=klar[+zeile.dataset.i];
  if(b.dataset.a==="bleibt"){
    const f=$("#ignorieren");f.value=(f.value.trim()?f.value.trim()+"\n":"")+k.text;
    zeile.remove();
    if(!document.querySelector(".kand"))$("#klar").remove();
    return;
  }
  const f=k.art==="person"?$("#namen"):$("#begriffe");
  f.value=(f.value.trim()?f.value.trim()+"\n":"")+k.text;
  $("#opt").open=true;
  if(letzteAktion==="hin"&&letzterLauf){await api("/api/loeschen",{lauf:letzterLauf});letzterLauf=null;$("#bHin").click()}
  else $("#bPruefen").click();
}

$("#bPruefen").onclick=async()=>{
  letzteAktion="pruefen";
  busy($("#res1"),"Dokument wird geprüft …");
  const r=await api("/api/pruefen",optionen(),datei1,await datei1.arrayBuffer());
  if(!r.ok)return fehler($("#res1"),r);
  zeigeErgebnis(r);
};
$("#bHin").onclick=async()=>{
  letzteAktion="hin";
  busy($("#res1"),"Dokument wird bereinigt …");
  const r=await api("/api/bereinigen",optionen(),datei1,await datei1.arrayBuffer());
  if(!r.ok)return fehler($("#res1"),r);
  letzterLauf=r.lauf;
  zeigeErgebnis(r);
};

async function ladeLaeufe(){
  const r=await fetch("/api/laeufe?t="+TOKEN).then(x=>x.json());
  laeufe=r.laeufe;const s=$("#lauf");s.innerHTML="";
  if(!laeufe.length){s.innerHTML='<option value="">Noch kein bereinigtes Dokument</option>'}
  laeufe.forEach(l=>{const o=document.createElement("option");o.value=l.id;
    o.textContent=l.zeit+(l.label?"  ·  "+l.label:"");s.appendChild(o)});
  $("#laufhinweis").textContent=laeufe.length?"Nur das Dokument, das du hochgeladen hast, hat die passende Zuordnung.":"Bitte zuerst in Schritt 1 ein Dokument bereinigen.";
  pruefeZurueck();
}
function pruefeZurueck(){
  const hat=laeufe.length>0&&$("#lauf").value;
  $("#bZurueck").disabled=!(hat&&(datei3||$("#antwortText").value.trim()));
  $("#bLoesch").disabled=!hat;
}
$("#lauf").onchange=pruefeZurueck;
$("#antwortText").oninput=()=>{if($("#antwortText").value.trim()){datei3=null;$("#drop3").classList.remove("voll");$("#drop3").innerHTML="Antwort-Datei hierher ziehen oder tippen<small>oder unten den Text einfügen</small>"}pruefeZurueck()};
$("#bZurueck").onclick=async()=>{
  busy($("#res3"),"Namen werden eingesetzt …");
  const opt={lauf:$("#lauf").value};
  const text=$("#antwortText").value.trim();
  if(text)opt.text=$("#antwortText").value;
  const r=await api("/api/zurueck",opt,datei3,datei3&&!text?await datei3.arrayBuffer():"");
  if(!r.ok)return fehler($("#res3"),r);
  let h="";
  if(r.hinweise.length)h+='<div class="box wa"><b>Bitte prüfen</b>'+r.hinweise.map(esc).join("<br>")+"<br>Die KI hat Platzhalter verändert oder erfunden. Betroffene Stellen im Ergebnis von Hand nachsehen.</div>";
  else h+='<div class="box ok"><b>Namen eingesetzt</b>Alle Platzhalter wurden zugeordnet.</div>';
  h+='<div class="karte"><div class="zeile" style="margin-top:0"><a href="'+dl(r.lauf,r.datei)+'"><button class="b pri">Ergebnis laden</button></a>'+(r.text?'<button class="b sek" id="kopTxt">Text kopieren</button>':"")+'<button class="b sek" id="oeffne3">Ordner zeigen</button></div>';
  if(r.text)h+='<textarea readonly id="erg" style="margin-top:12px;min-height:220px">'+esc(r.text)+"</textarea>";
  $("#res3").innerHTML=h+"</div>";
  if(r.text)$("#kopTxt").onclick=()=>navigator.clipboard.writeText(r.text);
  $("#oeffne3").onclick=()=>api("/api/oeffnen",{lauf:r.lauf});
};
$("#bLoesch").onclick=async()=>{
  if(!confirm("Diesen Lauf endgültig löschen? Danach lassen sich Antworten zu diesem Dokument nicht mehr zurücksetzen."))return;
  await api("/api/loeschen",{lauf:$("#lauf").value});$("#res3").innerHTML="";ladeLaeufe();
};
$("#bAnw").onclick=()=>{navigator.clipboard.writeText($("#anw").textContent);$("#bAnw").textContent="Kopiert";setTimeout(()=>$("#bAnw").textContent="Kopieren",1500)};
$("#ordnerLink").onclick=()=>api("/api/oeffnen",{});
$("#ende").onclick=async()=>{await api("/api/ende",{});document.body.innerHTML='<main><div class="karte"><h2>Beendet</h2><p>Das Programm läuft nicht mehr. Du kannst dieses Fenster schließen.</p></div></main>'};
fetch("/api/status?t="+TOKEN).then(r=>r.json()).then(s=>{if(!s.nlp)$("#nlpwarn").classList.remove("hidden");$("#ordnerLink").title=s.ordner});
</script></body></html>
"""

if __name__ == "__main__":
    main()
