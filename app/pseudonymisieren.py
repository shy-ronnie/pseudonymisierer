#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pseudonymisierer (lokal) – Prototyp Quantensprung

Ersetzt personenbezogene Angaben in Dokumenten durch Platzhalter, bevor ein
Dokument in ein Cloud-Werkzeug (Claude, ChatGPT, Copilot ...) geladen wird,
und setzt sie in der Auswertung wieder ein.

Alles läuft auf dem eigenen Rechner. Es werden keine Daten versendet.

Aufruf:
    python3 pseudonymisieren.py hin     DATEI [--namen "Anna Muster, Max Test"] [--orte] [--orgs]
    python3 pseudonymisieren.py zurueck DATEI --zuordnung DATEI.zuordnung.json
    python3 pseudonymisieren.py pruefen DATEI            (nur Trockenlauf, schreibt nichts)

Formate: .txt .md .docx .xlsx .rtf .pdf (RTF und PDF: Ergebnis als .txt)
"""
import argparse
import html
import json
import re
import sys
import zipfile
from collections import OrderedDict
from pathlib import Path
from urllib.parse import unquote

# --------------------------------------------------------------------------
# Muster für feste Datenformen
# --------------------------------------------------------------------------
W = r"[\wäöüÄÖÜß]"
CAP = r"[A-ZÄÖÜ][\wäöüß-]+"

PATTERNS = [
    # (Kategorie, Regex, Gruppe)  -> Gruppe 0 = ganzer Treffer
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), 0),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,4})?\b"), 0),
    ("TELEFON", re.compile(r"(?<![\w/.])\(?(?:\+\d{1,3}|00\d{1,3}|0)(?:[ \t()/.-]*\d){7,}"), 0),
    ("GEBURTSDATUM", re.compile(
        r"(?:geb\.?|geboren(?:\s+am)?|Geburtsdatum:?|Geb\.-Datum:?)\s*(\d{1,2}\.\d{1,2}\.\d{2,4})"), 1),
    ("ADRESSE", re.compile(
        rf"\b{CAP}?(?:straße|strasse|str\.|weg|gasse|platz|allee|ring|ufer|damm|pfad)\s*\d{{1,3}}\s?[a-zA-Z]?\b"), 0),
    ("ADRESSE", re.compile(rf"\b\d{{5}}\s+{CAP}(?:\s+{CAP})?"), 0),
]
# Wörter, die nach einer fünfstelligen Zahl keinen Ort bedeuten
PLZ_AUSNAHMEN = {"Euro", "Teilnehmer", "Teilnehmende", "Personen", "Mitglieder", "Besucher",
                 "Spender", "Spenden", "Zeichen", "Wörter", "Seiten", "Kilometer", "Stunden"}

ANREDE = re.compile(
    rf"\b(?:(?:Herr|Herrn|Frau)[ \t]+(?:(?:Prof|Dr)\.[ \t]*)*|(?:Prof|Dr)\.[ \t]*(?:(?:Prof|Dr)\.[ \t]*)*)({CAP}(?:[ \t]+{CAP})?)")

# Wörter, die vom Sprachmodell gern fälschlich als Namen erkannt werden
_INST = (r"(?:Kita|Kindergarten|Kindertagesstätte|Grundschule|Realschule|Gymnasium|Schule|Hochschule|Volkshochschule|"
         r"[A-ZÄÖÜ]?[\wäöüß]*[Vv]erein|Praxis|Klinik|Krankenhaus|Kanzlei|Firma|Stiftung|Kirchengemeinde|Gemeinde|Pfarrei|"
         r"Jugendamt|Landratsamt|Amtsgericht|Autohaus|Bäckerei|Café|Restaurant|Gasthaus|Hotel|Pflegedienst|Altenheim|Seniorenheim|Wohnheim)")
_NAMENSTEIL = r"(?!(?:Die|Der|Das|Und|Im|In|Am|An|Auf|Für|Mit|Von|Zum|Zur|Hat|Ist|Wurde|Wird|Frau|Herr|Herrn|Dr|Prof|Dipl|med)\b)" + CAP
INSTITUTION = re.compile(rf"(?<!{W})(?:{_INST})[ \t]+{_NAMENSTEIL}(?:[ \t]+(?:{_NAMENSTEIL}|GmbH|AG|e\.V\.))?(?!{W})")
_EN_ENDUNG = r"(?:Hospital|University|Institute|Clinic|College|Foundation|Association|Ltd|Inc|LLC|Limited|Corp|Group|Partners|Consulting|Council)"
_EN_NAME = r"(?!(?:The|Our|Your|This|That|Please|Dear|Hi|Best|Kind|Thanks|And|For|With|From|Die|Der|Das|Und|Mit|Von)\b)" + CAP
INSTITUTION_EN = re.compile(rf"(?<!{W}){_EN_NAME}(?:[ \t]+{_EN_NAME})?[ \t]+{_EN_ENDUNG}\b(?!{W})")
# Gruß- und Schlussformeln, die das Sprachmodell gern als Namen erkennt
GRUSS_START = {"Hi", "Hello", "Hey", "Dear", "Hallo", "Liebe", "Lieber", "Guten", "Moin"}
GRUSS_FORMEL = {"Best", "Kind", "Warm", "Many", "Thanks", "Thank", "Regards", "Sincerely", "Cheers", "Beste",
                "Viele", "Freundliche", "Herzliche", "Mit", "Liebe", "Lieber", "Sehr", "Vielen", "Danke",
                "Dank", "Gruß", "Grüße", "Grüßen", "You"}
# Nach einer Anrede steht ein Nachname, auch wenn er wie eine Grußformel aussieht (Frau Best)
ANREDE_DAVOR = re.compile(r"\b(?:Herrn?|Frau|Dr\.|Prof\.|Mr\.?|Mrs\.?|Ms\.?)\s*$")


def ohne_gruss(s, davor):
    """Schneidet Grußwörter vorn und kleingeschriebene Wörter hinten ab. Übrig bleibt der Name oder nichts."""
    w = list(re.finditer(r"\S+", s))
    if not ANREDE_DAVOR.search(davor):
        while w and (w[0].group() in GRUSS_START | GRUSS_FORMEL or w[0].group()[:1].islower()):
            w.pop(0)
    while w and w[-1].group()[:1].islower():
        w.pop()
    return s[w[0].start():w[-1].end()] if w else ""
STOPP = {"Sohn", "Tochter", "Mann", "Frau", "Herr", "Herrn", "Kind", "Kinder", "Mutter", "Vater", "Eltern",
         "Kita", "Schule", "Verein", "Stiftung", "Team", "Chef", "Chefin", "Kollege", "Kollegin", "Dr", "Prof",
         "Geschäftsführer", "Geschäftsführerin", "Erzieherin", "Erzieher", "Lehrer", "Lehrerin", "Kunde",
         "Kundin", "Patient", "Patientin", "Klient", "Klientin", "Bewerber", "Bewerberin", "Mitarbeiter",
         "Mitarbeiterin", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"}

# Hinweis auf sensible Inhalte (Gesundheit, Familie, Finanzen, Recht). Wird nur gemeldet, nie ersetzt.
SENSIBEL = re.compile(
    r"(?<![\wäöüÄÖÜß])(?:operation\w*|diagnos\w*|krebs\w*|chemotherap\w*|depress\w*|therapie\w*|therapeut\w*"
    r"|krankheit\w*|erkrank\w*|krankenhaus\w*|klinik\w*|medikament\w*|schwanger\w*|behinderung\w*"
    r"|pflegegrad\w*|reha\w*|psychisch\w*|burnout|abhängigkeit\w*|alleinerziehend\w*|schulden\w*|insolvenz\w*"
    r"|kündigung\w*|scheidung\w*|sorgerecht\w*|jugendamt\w*|strafverfahren\w*|asyl\w*|aufenthaltstitel\w*"
    r"|abmahnung\w*)", re.IGNORECASE)

KATEGORIEN_PLATZHALTER = {
    "PERSON": "PERSON", "EMAIL": "EMAIL", "IBAN": "IBAN", "TELEFON": "TELEFON",
    "GEBURTSDATUM": "GEBURTSDATUM", "ADRESSE": "ADRESSE", "ORT": "ORT", "ORGANISATION": "ORG",
}


# Platzhalter, auch in abgewandelter Schreibweise der KI: \[PERSON_01\], [PERSON 01], PERSON_01
_KAT = "PERSON|EMAIL|IBAN|TELEFON|GEBURTSDATUM|ADRESSE|ORT|ORG"
PLATZHALTER_TOLERANT = re.compile(
    rf"\\?\[\s*({_KAT})[_\s]+(\d+)(?:[_\s]+(VOR|NACH))?\s*\\?\]"
    rf"|(?<![\w\[])({_KAT})_(\d+)(?:_(VOR|NACH))?(?![\w\]])")

# --------------------------------------------------------------------------
# Lesen und Schreiben der Formate
# --------------------------------------------------------------------------
def lese_einheiten(pfad: Path):
    """Gibt eine Liste von Textstücken zurück (Absätze, Zellen, Zeilen)."""
    if not pfad.exists():
        sys.exit(f"Datei nicht gefunden: {pfad.name}")
    ext = pfad.suffix.lower()
    if not ext:
        sys.exit("Dateiendung fehlt. Möglich: .docx .xlsx .txt .md .csv .rtf .pdf")
    if ext in (".txt", ".md", ".csv"):
        return pfad.read_text(encoding="utf-8").split("\n")
    if ext == ".rtf":
        return rtf_text(pfad).split("\n")
    if ext == ".docx":
        import docx
        d = docx.Document(str(pfad))
        return [absatz_text(p) for p in alle_absaetze(d)]
    if ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(str(pfad))
        return [str(c.value) for ws in wb for row in ws.iter_rows() for c in row
                if isinstance(c.value, str)]
    if ext == ".pdf":
        from pypdf import PdfReader
        r = PdfReader(str(pfad))
        text = "\n\n".join((s.extract_text() or "") for s in r.pages)
        if len(text.strip()) < 20:
            sys.exit("Diese PDF-Datei besteht nur aus Bildern (vermutlich ein Scan) und enthält keinen Text. "
                     "Sie lässt sich so nicht bereinigen. Möglich: zuerst mit Texterkennung (OCR) in Text umwandeln.")
        return text.split("\n")
    sys.exit(f"Format {ext} wird nicht unterstützt. Möglich: .docx .xlsx .txt .md .csv .rtf .pdf")


def rtf_text(pfad):
    try:
        from striprtf.striprtf import rtf_to_text
    except ImportError:
        sys.exit("Für RTF fehlt ein Baustein. Bitte einmal ausführen: pip install striprtf")
    return rtf_to_text(pfad.read_text(encoding="utf-8", errors="ignore"))


def alle_absaetze(d):
    for p in d.paragraphs:
        yield p
    for t in d.tables:
        for row in t.rows:
            for cell in row.cells:
                yield from _zellen_absaetze(cell)
    for s in d.sections:
        for teil in (s.header, s.footer, s.first_page_header, s.first_page_footer):
            for p in teil.paragraphs:
                yield p
            for t in teil.tables:
                for row in t.rows:
                    for cell in row.cells:
                        yield from _zellen_absaetze(cell)


def _zellen_absaetze(cell):
    for p in cell.paragraphs:
        yield p
    for t in cell.tables:
        for row in t.rows:
            for c in row.cells:
                yield from _zellen_absaetze(c)


# Ersatzziel für Links in der bereinigten Datei
LINK_ENTFERNT = "about:blank"


def _textstuecke(p):
    """Alle Textelemente eines Absatzes in Lesereihenfolge, auch in Links und Feldern.
    Gibt Paare (Element, Text) zurück. Textfelder (eigene Absätze) bleiben außen vor."""
    from docx.oxml.ns import qn
    fest = {qn("w:tab"): "\t", qn("w:br"): "\n", qn("w:cr"): "\n", qn("w:noBreakHyphen"): "-"}
    aus = []
    for r in p._p.iter(qn("w:r")):
        if next(r.iterancestors(qn("w:p")), None) is not p._p:
            continue
        for k in r:
            if k.tag == qn("w:t"):
                aus.append((k, k.text or ""))
            elif k.tag in fest:
                aus.append((k, fest[k.tag]))
    return aus


def absatz_text(p):
    return "".join(t for _, t in _textstuecke(p))


def ersetze_im_absatz(p, f):
    """Ersetzt jeden Treffer genau dort, wo er steht. Formatierung und Links bleiben erhalten.
    Reicht ein Treffer über mehrere Stücke, kommt der Platzhalter in das erste."""
    from docx.oxml.ns import qn
    stuecke = _textstuecke(p)
    gesamt = "".join(t for _, t in stuecke)
    if f.muster is None:
        return
    treffer = [(m.start(), m.end(), f.ersatz(m)) for m in f.muster.finditer(gesamt)]
    if not treffer:
        return
    grenzen, pos = [], 0
    for el, t in stuecke:
        grenzen.append((pos, pos + len(t), el, t))
        pos += len(t)
    for von, bis, neu_text in reversed(treffer):
        for i, (a, e, el, t) in enumerate(grenzen):
            if e <= von or a >= bis:
                continue
            links, rechts = max(von - a, 0), min(bis, e) - a
            einsatz = neu_text if a <= von else ""
            if el.tag == qn("w:t"):
                aktuell = el.text or ""
                el.text = aktuell[:links] + einsatz + aktuell[rechts:]
                el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            else:  # Tabulator oder Umbruch innerhalb eines Treffers
                if einsatz:
                    neu = el.makeelement(qn("w:t"), {})
                    neu.text = einsatz
                    el.addprevious(neu)
                el.getparent().remove(el)


def entferne_linkziele_docx(d):
    """Linkziele können Namen und Adressen enthalten, ohne dass sie im Text stehen.
    In der bereinigten Datei werden deshalb alle externen Links, Feld-Links und Link-Hinweistexte geleert."""
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    for teil in list(d.part.package.iter_parts()):
        for rel in teil.rels.values():
            if rel.is_external and rel.reltype == RT.HYPERLINK:
                rel._target = LINK_ENTFERNT
        wurzel = getattr(teil, "_element", None)
        if wurzel is None:
            continue
        neutral = f' HYPERLINK "{LINK_ENTFERNT}" '
        for h in wurzel.iter(qn("w:hyperlink")):
            h.attrib.pop(qn("w:tooltip"), None)
        for feld in wurzel.iter(qn("w:fldSimple")):
            if (feld.get(qn("w:instr")) or "").strip().upper().startswith("HYPERLINK"):
                feld.set(qn("w:instr"), neutral)
        # Zusammengesetzte Felder: die Anweisung kann auf mehrere Elemente verteilt sein
        offen = []
        for el in wurzel.iter(qn("w:fldChar"), qn("w:instrText")):
            if el.tag == qn("w:instrText"):
                if offen:
                    offen[-1].append(el)
                continue
            art = el.get(qn("w:fldCharType"))
            if art == "begin":
                offen.append([])
                continue
            if offen:
                teile = offen[-1]
                if teile and "".join(t.text or "" for t in teile).strip().upper().startswith("HYPERLINK"):
                    teile[0].text = neutral
                    for t in teile[1:]:
                        t.text = ""
                teile.clear()
                if art == "end":
                    offen.pop()


def schreibe_transformiert(quelle: Path, ziel: Path, f, links_entfernen=False):
    """Wendet f(text)->text auf alle Textstücke an und schreibt nach ziel."""
    ext = quelle.suffix.lower()
    if ext in (".txt", ".md", ".csv"):
        ziel.write_text("\n".join(f(z) for z in quelle.read_text(encoding="utf-8").split("\n")),
                        encoding="utf-8")
    elif ext == ".docx":
        import docx
        d = docx.Document(str(quelle))
        gesehen = set()
        for p in alle_absaetze(d):
            if p._p in gesehen:
                continue
            gesehen.add(p._p)
            ersetze_im_absatz(p, f)
        if links_entfernen:
            entferne_linkziele_docx(d)
        # Dokumenteigenschaften: Autor und Titel enthalten oft Namen
        cp = d.core_properties
        for feld in ("title", "subject", "comments", "keywords", "category"):
            wert = getattr(cp, feld, "") or ""
            if wert:
                setattr(cp, feld, f(wert))
        cp.author = ""
        cp.last_modified_by = ""
        d.save(str(ziel))
    elif ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(str(quelle))
        for ws in wb:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str):
                        c.value = f(c.value)
                    if links_entfernen and c.hyperlink is not None:
                        c.hyperlink = None
        wb.save(str(ziel))
    elif ext in (".pdf", ".rtf"):
        ziel.write_text("\n".join(f(z) for z in lese_einheiten(quelle)), encoding="utf-8")
    else:
        sys.exit(f"Format {ext} wird nicht unterstützt. Möglich: .docx .xlsx .txt .md .csv .rtf .pdf")


def rohtext_fuer_leckpruefung(pfad: Path) -> str:
    """Liest möglichst ALLES, auch Textfelder und Fußnoten, für die Schlusskontrolle."""
    ext = pfad.suffix.lower()
    if ext == ".docx" or ext == ".xlsx":
        teile = []
        with zipfile.ZipFile(pfad) as z:
            for n in z.namelist():
                if n.endswith(".xml") or n.endswith(".rels"):
                    teile.append(z.read(n).decode("utf-8", errors="ignore"))
        roh = "\n".join(teile)
        # Angaben in Attributen gingen beim Entfernen der Tags verloren
        attribute = [unquote(html.unescape(w)) for w in
                     re.findall(r'(?:Target|w:instr|w:tooltip|tooltip|display)="([^"]*)"', roh)]
        return "\n".join([re.sub(r"<[^>]+>", " ", roh)] + attribute + lese_einheiten(pfad))
    return pfad.read_text(encoding="utf-8", errors="ignore")


# --------------------------------------------------------------------------
# Erkennung
# --------------------------------------------------------------------------
_nlp = None


def lade_spacy():
    global _nlp
    if _nlp is not None:
        return _nlp
    try:
        import spacy
        for name in ("de_core_news_lg", "de_core_news_md", "de_core_news_sm"):
            try:
                _nlp = spacy.load(name)
                return _nlp
            except Exception:
                continue
    except Exception:
        pass
    _nlp = False
    return _nlp


def namen_aus_text(text, nlp):
    """Findet Namen mit dem lokalen Sprachmodell (spaCy). Gibt Listen je Kategorie zurück."""
    gefunden = {"PERSON": [], "ORT": [], "ORGANISATION": []}  # Listen mit Wiederholungen
    if not nlp:
        return gefunden
    teile = text if isinstance(text, (list, tuple)) else [text]
    nlp.max_length = max(nlp.max_length, max((len(t) for t in teile), default=0) + 1000)
    ents = [e for doc in nlp.pipe([t for t in teile if t.strip()]) for e in doc.ents]
    for ent in ents:
        s = ent.text.strip()
        if len(s) < 3 or not s[0].isupper() or any(c.isdigit() for c in s) or "\n" in s:
            continue
        if ent.label_ == "PER":
            s = ohne_gruss(s, ent.doc.text[max(0, ent.start_char - 12):ent.start_char])
            if len(s) < 3:
                continue
            gefunden["PERSON"].append(s)
        elif ent.label_ == "LOC":
            gefunden["ORT"].append(s)
        elif ent.label_ == "ORG":
            gefunden["ORGANISATION"].append(s)
    return gefunden


class Zuordnung:
    """Verwaltet Original -> Platzhalter."""

    def __init__(self, ignorieren=()):
        self.ignorieren = set(ignorieren) | STOPP
        self.karte = OrderedDict()     # Original -> Platzhalter
        self.zaehler = {}              # Kategorie -> Anzahl
        self.person_teile = {}         # Teilstring -> Personennummer
        self.unsicher = []
        self.kanon = {}                # Platzhalter -> Schreibweise, die beim Zurücksetzen eingesetzt wird
        self.klartext = []             # Kandidaten, die NICHT ersetzt wurden: {"text", "art"}
        self.sensibel = []             # gefundene sensible Wörter

    def hinzu_varianten(self, eintrag, kat):
        """Ein Eintrag wie „Anna Müller = Anni = Müller“: mehrere Schreibweisen, eine Person."""
        teile = [t.strip() for t in eintrag.split("=") if t.strip()]
        if not teile:
            return
        self.hinzu(teile[0], kat)
        ph = self.karte.get(teile[0])
        if ph is None:
            return
        self.kanon.setdefault(ph, teile[0])
        for v in teile[1:]:
            if v in self.ignorieren:
                continue
            self.karte.setdefault(v, ph)
            if kat == "PERSON" and " " not in v:
                self.person_teile.setdefault(v, int(re.search(r"(\d+)", ph).group(1)))

    def _neu(self, kat):
        pre = KATEGORIEN_PLATZHALTER[kat]
        self.zaehler[kat] = self.zaehler.get(kat, 0) + 1
        return pre, self.zaehler[kat]

    def hinzu(self, original, kat):
        original = original.strip()
        if not original or original in self.karte:
            return
        if kat == "PERSON" and any(t in self.ignorieren for t in original.split()):
            return
        if kat == "PERSON" and original.endswith("s") and original[:-1] in self.karte:
            return  # Genitiv einer bekannten Person (Kellermanns)
        if kat in ("ORT", "ORGANISATION") and any(original in k for k in self.karte):
            return  # Teilstück einer schon erfassten Angabe (Straße, IBAN ...)
        if kat == "PERSON":
            self._person(original)
        else:
            pre, n = self._neu(kat)
            self.karte[original] = f"[{pre}_{n:02d}]"

    def _person(self, name):
        teile = [t for t in re.split(r"\s+", name) if t]
        # Titel abschneiden
        teile = [t for t in teile if not re.match(r"^(Dr\.|Prof\.|Dipl\.-.*|Herr|Herrn|Frau)$", t)]
        if not teile:
            return
        if len(teile) >= 2 and re.fullmatch(r"[A-ZÄÖÜ]\.", teile[0]) and teile[-1] in self.person_teile:
            n = self.person_teile[teile[-1]]  # „K. Aumann-Fehr“ neben „Kerstin Aumann-Fehr“
            self.karte.setdefault(name, f"[PERSON_{n:02d}]")
            return
        # kennen wir schon jemanden, dessen Teil dieser Name ist?
        if len(teile) == 1 and teile[0] in self.person_teile:
            n = self.person_teile[teile[0]]
            self.karte.setdefault(name, f"[PERSON_{n:02d}]")
            return
        n = None
        if len(teile) >= 2:
            m0 = re.fullmatch(r"\[PERSON_(\d+)\]", self.karte.get(teile[-1], ""))
            if m0:  # Nachname stand bisher allein: dieselbe Person, Nachname wird zu _NACH
                n = int(m0.group(1))
                self.karte[teile[-1]] = f"[PERSON_{n:02d}_NACH]"
        if n is None:
            _, n = self._neu("PERSON")
        voll = " ".join(teile)
        self.karte[name] = f"[PERSON_{n:02d}]"
        self.karte.setdefault(voll, f"[PERSON_{n:02d}]")
        if len(teile) >= 2:
            vor, nach = teile[0], teile[-1]
            if len(vor) >= 3 and vor not in self.karte:
                self.karte[vor] = f"[PERSON_{n:02d}_VOR]"
                self.person_teile.setdefault(vor, n)
            if len(nach) >= 3 and nach not in self.karte:
                self.karte[nach] = f"[PERSON_{n:02d}_NACH]"
                self.person_teile.setdefault(nach, n)
        else:
            self.person_teile.setdefault(teile[0], n)

    def ersetzer(self):
        if not self.karte:
            def gleich(t):
                return t
            gleich.muster = None
            return gleich
        schluessel = sorted(self.karte, key=len, reverse=True)
        alt = "|".join(re.escape(s) for s in schluessel)
        muster = re.compile(rf"(?<!{W})({alt})((?:e?s|ns)?)(?!{W})")

        def ersatz(m):
            return self.karte[m.group(1)] + m.group(2)

        def f(text):
            return muster.sub(ersatz, text)
        f.muster, f.ersatz = muster, ersatz
        return f


def erkenne(einheiten, bekannte_namen, mit_orten, mit_orgs, ignorieren=(), begriffe=()):
    z = Zuordnung(ignorieren)
    text = "\n".join(einheiten)

    # 1) bekannte Namen des Falls (Wortliste) – verlässlichste Quelle
    for n in bekannte_namen:
        z.hinzu_varianten(n, "PERSON")

    # 1b) feste Begriffe (Organisationen, Projekt- oder Ortsnamen, die immer ersetzt werden sollen)
    for b in begriffe:
        z.hinzu_varianten(b, "ORGANISATION")

    # 2) feste Formen
    for kat, rx, gruppe in PATTERNS:
        for m in (m_ for u_ in einheiten for m_ in rx.finditer(u_)):
            treffer = m.group(gruppe)
            if kat == "TELEFON":
                treffer = treffer.rstrip(" .-/")
            if kat == "ADRESSE" and re.match(r"^\d{5}\s", treffer):
                if treffer.split(None, 1)[1].split()[0] in PLZ_AUSNAHMEN:
                    continue
            if kat == "TELEFON" and len(re.sub(r"\D", "", treffer)) < 7:
                continue
            if kat == "TELEFON" and any(treffer in k for k in z.karte):
                continue  # Teilstück einer IBAN o. Ä.
            if kat == "TELEFON" and re.fullmatch(r"\(?\d{1,2}\.\d{1,2}\.\d{2,4}", treffer.strip()):
                continue  # Datum, keine Nummer
            z.hinzu(treffer, kat)

    # 3) Sprachmodell: Mehrwort-Namen sofort; einzelne Wörter nur mit Beleg
    nlp = lade_spacy()
    gef = namen_aus_text(einheiten, nlp)
    nach_anrede = {m.group(1).split()[0] for m in ANREDE.finditer(text)}
    z.unsicher = []
    pers = gef["PERSON"]
    mehrfach = [s for s in OrderedDict.fromkeys(pers) if len(s.split()) >= 2]
    mehrfach.sort(key=lambda s: (-len(s.split()), bool(re.match(r"^[A-ZÄÖÜ]\.\s", s))))
    for s_ in mehrfach:
        z.hinzu(s_, "PERSON")
    for s_ in OrderedDict.fromkeys(pers):
        if len(s_.split()) >= 2 or s_ in z.karte:
            continue
        if s_ in STOPP or s_ in z.ignorieren:
            continue
        belegt = pers.count(s_) >= 2 or s_ in nach_anrede or (s_[:-1] in nach_anrede and s_.endswith("s"))
        if belegt:
            z.hinzu(s_, "PERSON")
        else:
            z.unsicher.append(s_)
    for kat in ("ORT", "ORGANISATION"):
        for s_ in OrderedDict.fromkeys(gef[kat]):
            if (kat == "ORT" and mit_orten) or (kat == "ORGANISATION" and mit_orgs):
                z.hinzu(s_, kat)

    # 3b) Wort mit Großbuchstaben direkt vor einem bekannten Nachnamen = Vorname (Anna-Lena Müller-Lindqvist)
    nachnamen = [k for k, v in z.karte.items()
                 if re.fullmatch(r"\[PERSON_\d+(?:_NACH)?\]", v) and " " not in k and len(k) >= 3]
    TITEL = {"Herr", "Herrn", "Frau", "Dr", "Prof", "Dipl", "med", "Ing", "Dr.", "Prof.", "Dipl.-Ing."}
    for nn in nachnamen:
        for m in re.finditer(rf"(?<![\wäöüÄÖÜß-])({CAP})[ \t]+{re.escape(nn)}(?![\wäöüÄÖÜß])", text):
            vor = m.group(1)
            if any(f"{vor} {nn}" in k for k in z.karte):
                continue
            if vor in z.karte or vor in STOPP or vor in z.ignorieren or vor in TITEL or len(vor) < 3:
                continue
            z.hinzu(f"{vor} {nn}", "PERSON")

    # 4) Anreden: nur, was noch nicht erfasst ist
    for m in ANREDE.finditer(text):
        woerter = m.group(1).split()
        if woerter[0] in z.karte:
            continue
        if woerter[0].endswith("s") and woerter[0][:-1] in z.karte:
            continue
        z.hinzu(woerter[0] if nlp else " ".join(woerter), "PERSON")
    z.unsicher = [u for u in z.unsicher if u not in z.karte]

    # 5) Kandidaten, die im Klartext bleiben: einzelne Namen (unsicher) sowie Orte und Organisationen
    def schon_erfasst(t):
        return t in z.karte or any(t in k or k in t for k in z.karte if len(k) >= 4)
    gesehen = set()
    for u in z.unsicher:
        if u not in z.ignorieren and not schon_erfasst(u) and u not in gesehen:
            gesehen.add(u)
            z.klartext.append({"text": u, "art": "person"})
    for kat in ("ORT", "ORGANISATION"):
        for s_ in OrderedDict.fromkeys(gef[kat]):
            if (s_ in z.ignorieren or s_ in gesehen or schon_erfasst(s_) or len(s_.split()) > 4
                    or not re.search(rf"(?<!{W}){re.escape(s_)}(?!{W})", text)):
                continue
            gesehen.add(s_)
            z.klartext.append({"text": s_, "art": "begriff"})
    # 5b) Einrichtungen am Wortmuster erkennen (Kita Sonnenhof, Förderverein Endersbach), falls das Sprachmodell sie übersieht
    for m in [*INSTITUTION.finditer(text), *INSTITUTION_EN.finditer(text)]:
        phrase = m.group(0).strip()
        if phrase in z.ignorieren or phrase in gesehen or phrase in z.karte:
            continue
        enthalten = [k for k in z.klartext if k["art"] == "begriff" and k["text"] in phrase]
        if not enthalten and schon_erfasst(phrase):
            continue
        for k in enthalten:
            z.klartext.remove(k)
        gesehen.add(phrase)
        z.klartext.append({"text": phrase, "art": "begriff"})
    z.klartext = z.klartext[:12]
    # 6) sensible Wörter (nur Hinweis)
    z.sensibel = list(OrderedDict.fromkeys(m.group(0) for m in SENSIBEL.finditer(text)))[:8]
    return z, bool(nlp)


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------
def lies_namen(arg_namen, namen_datei):
    namen = []
    if arg_namen:
        namen += [n.strip() for n in arg_namen.split(",") if n.strip()]
    if namen_datei:
        namen += [z.strip() for z in Path(namen_datei).read_text(encoding="utf-8").splitlines()
                  if z.strip() and not z.startswith("#")]
    return namen


def hinweise_ausgeben(a, z, f, einheiten, hat_nlp, lecks=()):
    """Maschinenlesbare Zusammenfassung für die Oberfläche (nur mit --hinweise-json)."""
    if not getattr(a, "hinweise_json", False):
        return
    vor = "\n".join(f(u) for u in einheiten)
    gekuerzt = len(vor) > 8000
    daten = {"vorschau": vor[:8000], "gekuerzt": gekuerzt, "klartext": z.klartext,
             "sensibel": z.sensibel, "nlp": hat_nlp, "lecks": list(lecks)}
    print("@@HINWEISE@@" + json.dumps(daten, ensure_ascii=False))


def cmd_hin(a, nur_pruefen=False):
    quelle = Path(a.datei).resolve()
    einheiten = lese_einheiten(quelle)
    namen = lies_namen(a.namen, a.namen_datei)
    z, hat_nlp = erkenne(einheiten, namen, a.orte, a.orgs, lies_namen(a.ignorieren, None), lies_namen(a.begriffe, None))
    f = z.ersetzer()
    # Kandidaten, die schon in einem ersetzten Eintrag stecken (Genitiv, Adressfragment), sind nicht unsicher
    z.unsicher = [u for u in z.unsicher
                  if not any(k.startswith(u) or u.startswith(k) for k in z.karte if len(k) >= 4)]

    zeilen = []
    zeilen.append(f"# Prüfbericht Pseudonymisierung – {quelle.name}\n")
    if not hat_nlp:
        zeilen.append("**Achtung:** Das lokale Sprachmodell (spaCy) ist nicht installiert. "
                      "Namen werden nur über Anreden und über die Namensliste erkannt. "
                      "Siehe Anleitung, Abschnitt Installation.\n")
    kat_zahl = {}
    for orig, ph in z.karte.items():
        k = re.match(r"\[([A-Z]+)_", ph).group(1)
        kat_zahl[k] = kat_zahl.get(k, 0) + 1
    zeilen.append("## Ersetzt\n")
    for k, n in sorted(kat_zahl.items()):
        zeilen.append(f"- {k}: {n} Schreibweisen")
    zeilen.append("")

    if nur_pruefen:
        zeilen.append("## Trefferliste (nur Trockenlauf)\n")
        for orig, ph in z.karte.items():
            zeilen.append(f"- {ph}  ←  {orig}")
        if z.unsicher:
            zeilen.append("\n## Unsichere Kandidaten – NICHT ersetzt, bitte prüfen\n")
            zeilen += [f"- {u}" for u in z.unsicher]
        print("\n".join(zeilen))
        hinweise_ausgeben(a, z, f, einheiten, hat_nlp)
        return

    ordner = Path(a.ausgabe).resolve() if a.ausgabe else quelle.parent / "pseudonymisiert"
    ordner.mkdir(parents=True, exist_ok=True)
    endung = ".txt" if quelle.suffix.lower() in (".pdf", ".rtf") else quelle.suffix
    ziel = ordner / f"{quelle.stem}_pseudonym{endung}"
    schreibe_transformiert(quelle, ziel, f, links_entfernen=True)

    # Zuordnung: bleibt lokal, NIE hochladen
    zu = ordner / f"{quelle.stem}.zuordnung.json"
    zu.write_text(json.dumps({"quelle": quelle.name, "karte": z.karte, "kanon": z.kanon}, ensure_ascii=False, indent=1),
                  encoding="utf-8")

    # Schlusskontrolle: steht noch ein Original im Ergebnis?
    ergebnis_text = rohtext_fuer_leckpruefung(ziel)
    lecks = [o for o in z.karte if len(o) >= 4 and re.search(rf"(?<!{W}){re.escape(o)}", ergebnis_text)]
    # Zweitprüfung: feste Formen dürfen im Ergebnis nicht mehr vorkommen
    for kat, rx, gruppe in PATTERNS:
        if kat in ("TELEFON", "EMAIL", "IBAN"):
            for m in rx.finditer(ergebnis_text):
                lecks.append(f"{kat}: {m.group(0)}")

    if quelle.suffix.lower() in (".docx", ".xlsx"):
        zeilen.append("## Links\n")
        zeilen.append("Linkziele sind in der bereinigten Datei entfernt, der sichtbare Text bleibt.\n")
    zeilen.append("## Schlusskontrolle\n")
    if lecks:
        zeilen.append("**Es stehen noch Angaben im Ergebnis. Datei NICHT hochladen, bevor das geklärt ist:**\n")
        for l in lecks:
            zeilen.append(f"- {l}")
        zeilen.append("\nHäufigste Ursache: Text in Textfeldern, Fußnoten, Bildern oder Kommentaren.")
    else:
        zeilen.append("Keine bekannte Angabe mehr im Ergebnis gefunden (auch nicht in Textfeldern, "
                      "Kopf- und Fußzeilen, Kommentaren).")
    zeilen.append("")
    if z.unsicher:
        zeilen.append("## Unsichere Kandidaten – NICHT ersetzt, bitte prüfen\n")
        zeilen.append("Das Sprachmodell hält diese Wörter für Namen, nennt sie aber nur einmal. "
                      "Falls es Namen sind: mit --namen ergänzen und neu laufen lassen.\n")
        for u in z.unsicher:
            zeilen.append(f"- {u}")
        zeilen.append("")
    if z.klartext:
        zeilen.append("## Noch im Klartext\n")
        zeilen.append("Diese Wörter könnten auf Personen oder Orte hinweisen und sind nicht ersetzt:\n")
        zeilen += [f"- {k['text']}" for k in z.klartext]
        zeilen.append("")
    if z.sensibel:
        zeilen.append("## Sensible Angaben im Text\n")
        zeilen.append("Diese Wörter deuten auf Gesundheits-, Familien- oder Rechtsangaben hin. "
                      "Sie werden nicht ersetzt: " + ", ".join(f"„{w}“" for w in z.sensibel) + "\n")
    zeilen.append("## Das Werkzeug kann nicht sehen\n")
    zeilen.append("- Namen, die weder in der Namensliste stehen noch vom Sprachmodell erkannt wurden "
                  "(seltene oder fremdsprachige Namen, Tippfehler, Spitznamen)")
    zeilen.append("- Personen, die sich aus dem Zusammenhang erkennen lassen, ohne genannt zu werden "
                  "(„die Geschäftsführerin der Stiftung in Stuttgart“)")
    zeilen.append("- Inhalt in Bildern, Scans und Grafiken")
    zeilen.append("- besondere Kategorien (Gesundheit, Religion u. a.): die bleiben auch ohne Namen heikel")
    zeilen.append("\nDeshalb: Ergebnis kurz überfliegen, bevor es hochgeladen wird.")
    pb = ordner / f"{quelle.stem}.pruefbericht.md"
    pb.write_text("\n".join(zeilen), encoding="utf-8")

    print(f"\nFertig.\n  Zum Hochladen : {ziel}\n  Zuordnung (LOKAL BEHALTEN): {zu}\n  Prüfbericht   : {pb}")
    print(f"  Ersetzt: " + ", ".join(f"{k} {n}" for k, n in sorted(kat_zahl.items())))
    if z.unsicher:
        print("\n  PRÜFEN (nicht ersetzt): " + ", ".join(z.unsicher))
    if lecks:
        print("\n  WARNUNG: Es stehen noch Angaben im Ergebnis. Siehe Prüfbericht.")
    if not hat_nlp:
        print("\n  HINWEIS: Sprachmodell fehlt, Namen nur über Anrede und Namensliste erkannt.")
    hinweise_ausgeben(a, z, f, einheiten, hat_nlp, lecks)


def cmd_zurueck(a):
    quelle = Path(a.datei).resolve()
    daten = json.loads(Path(a.zuordnung).read_text(encoding="utf-8"))
    karte = daten["karte"]
    # Rückrichtung: Platzhalter -> Original; bei mehreren Originalen je Platzhalter das längste
    rueck = {}
    for orig, ph in karte.items():
        if ph not in rueck or len(orig) > len(rueck[ph]):
            rueck[ph] = orig
    rueck.update({ph: o for ph, o in (daten.get("kanon") or {}).items() if ph in rueck})
    unbekannt = set()

    def r(m):
        kat = m.group(1) or m.group(4)
        nr = int(m.group(2) or m.group(5))
        teil = m.group(3) or m.group(6)
        key = f"[{kat}_{nr:02d}" + (f"_{teil}" if teil else "") + "]"
        if key in rueck:
            return rueck[key]
        unbekannt.add(key)
        return m.group(0)

    def f(text):
        return PLATZHALTER_TOLERANT.sub(r, text)
    f.muster, f.ersatz = PLATZHALTER_TOLERANT, r

    endung = ".txt" if quelle.suffix.lower() in (".pdf", ".rtf") else quelle.suffix
    ziel = quelle.with_name(f"{quelle.stem}_klartext{endung}")
    schreibe_transformiert(quelle, ziel, f)
    print(f"Fertig: {ziel}")
    if unbekannt:
        print("Unbekannte Platzhalter (vom Werkzeug erfunden oder verändert):", ", ".join(sorted(unbekannt)))
    # Platzhalter in Einzelteile zerlegt oder abgewandelt?
    rest = re.findall(r"\[(?:PERSON|EMAIL|IBAN|TELEFON|GEBURTSDATUM|ADRESSE|ORT|ORG)[^\]]*\]", rohtext_fuer_leckpruefung(ziel))
    if rest:
        print("Noch offene Platzhalter im Ergebnis:", ", ".join(sorted(set(rest))))


def main():
    p = argparse.ArgumentParser(description="Lokaler Pseudonymisierer")
    sp = p.add_subparsers(dest="cmd", required=True)
    for name in ("hin", "pruefen"):
        s = sp.add_parser(name)
        s.add_argument("datei")
        s.add_argument("--namen", help='Bekannte Namen, durch Komma getrennt: "Anna Muster, Max Test". Schreibweisen einer Person mit = verbinden: "Anna Muster = Anni = Muster"')
        s.add_argument("--namen-datei", help="Textdatei mit einem Namen pro Zeile")
        s.add_argument("--ignorieren", help='Wörter, die NICHT ersetzt werden sollen: "Sonnenhof, Kita"')
        s.add_argument("--begriffe", help='Immer ersetzen, z. B. Organisationen: "Kita Sonnenhof, Projekt Falke"')
        s.add_argument("--orte", action="store_true", help="Orte ebenfalls ersetzen")
        s.add_argument("--orgs", action="store_true", help="Organisationen ebenfalls ersetzen")
        s.add_argument("--ausgabe", help="Ausgabeordner (Standard: Unterordner 'pseudonymisiert')")
        s.add_argument("--hinweise-json", action="store_true", help="Zusatzzeile mit Vorschau und Hinweisen für die Oberfläche")
    s = sp.add_parser("zurueck")
    s.add_argument("datei")
    s.add_argument("--zuordnung", required=True)
    a = p.parse_args()
    if a.cmd == "hin":
        cmd_hin(a)
    elif a.cmd == "pruefen":
        cmd_hin(a, nur_pruefen=True)
    else:
        cmd_zurueck(a)


if __name__ == "__main__":
    main()
