#!/usr/bin/env python3
import json, os, sys, re, traceback, logging
from pathlib import Path
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
import fitz
import requests
from dotenv import load_dotenv
from constants import DAYS_DE

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

load_dotenv()
try:
    USERNAME = os.environ["ISERV_USER"]
    PASSWORD = os.environ["ISERV_PASS"]
except KeyError as e:
    print(f"FEHLER: Umgebungsvariable {e} fehlt – bitte .env prüfen.")
    sys.exit(1)
BASE_URL  = "https://gym-leibniz-ge.de"
ISERV_URL = BASE_URL + "/iserv/plan/show/raw/Vertretung%20Sch%C3%BCler/{date}-S.pdf"
TARGET_CLASS = "07c"

KNOWN_TEACHERS = re.compile(r'^[A-ZÄÖÜ]{2,6}$')
KNOWN_ROOMS    = re.compile(r'^[A-Z0-9][A-Z0-9\.\-]{1,7}$', re.IGNORECASE)

def class_matches(s, my_class):
    s = s.lower().strip()
    mc = my_class.lower().strip()
    if s == mc:
        return True
    jg  = re.search(r'(\d+)', mc)
    bst = re.search(r'([a-z]+)$', mc)
    if jg and bst:
        vjg   = re.search(r'(\d+)', s)
        vrest = re.sub(r'\d+', '', s)
        # Jahrgang numerisch vergleichen: schreibt die Schule "7c" statt "07c",
        # wuerde ein reiner Textvergleich stillschweigend nichts mehr finden.
        if vjg and int(vjg.group(1)) == int(jg.group(1)) and bst.group(1) in vrest:
            return True
    return False

def is_next_class(s):
    # Erkennt Klassen wie "07c", "07ab", "EF", "Q1", "(07c)", "(06d)" (Gruppenvertretungen)
    # Klammern entfernen: verhindert dass "(06d) 5 HIL" in den Text des Vorgaengers laeuft.
    # Kein generisches [A-Z]{2,3} wg. Fachkuerzel-Kollision (GE, BI, MU, SP ...).
    core = s.strip().strip("()")
    return bool(re.match(r'^(0?\d[a-z]{1,5}|EF|Q[12]|if[oö][A-Z])$', core))

def get_authenticated_session():
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    r1 = session.get(BASE_URL + "/iserv/login", timeout=30, allow_redirects=True)
    r2 = session.post(r1.url, data={"_username": USERNAME, "_password": PASSWORD,
                                    "_remember_me": "on"}, allow_redirects=True, timeout=30)
    r2.raise_for_status()
    # iServ nutzt einen HTML meta-refresh fuer den OIDC-Abschluss – manuell folgen
    meta = re.search(r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\']0;url=([^"\']+)["\']', r2.text, re.I)
    if meta:
        redirect_url = meta.group(1).replace("&amp;", "&")
        r2 = session.get(redirect_url, timeout=30, allow_redirects=True)
        r2.raise_for_status()
    if "/iserv/auth/login" in r2.url:
        raise ValueError("iServ-Login fehlgeschlagen – Zugangsdaten pruefen.")
    return session

def fetch_pdf(session, url):
    r = session.get(url, timeout=30)
    if r.status_code == 404:
        # Kein Plan veroeffentlicht (Ferien, Wochenende, noch nicht hochgeladen)
        # -> erwarteter Fall, kein kritischer Fehler.
        print("KEIN PDF (404 – kein Plan veroeffentlicht)")
        return None
    r.raise_for_status()
    if b"%PDF" not in r.content[:10]:
        print("KEIN PDF")
        return None
    print("PDF geladen: " + str(len(r.content)) + " bytes")
    return r.content

def parse_entry(lines, start):
    """Liest einen Vertretungseintrag ab Position start.
    Format: klasse, stunde, lehrer, [vertreter [raum]], [fach], [text...]
    Stoppt wenn naechste Klasse erkannt oder max 6 Felder gelesen."""
    klasse  = lines[start]
    stunde  = lines[start+1] if start+1 < len(lines) else ""
    lehrer  = lines[start+2] if start+2 < len(lines) else ""

    # PyMuPDF merged manchmal Lehrer- und Vertreter-Spalte in eine Zeile
    # ("MOR GRU" statt zwei getrennter Felder) – zweiten Token voranstellen
    extra_vertreter = None
    if " " in lehrer:
        parts = lehrer.split(None, 1)
        lehrer, extra_vertreter = parts[0], parts[1]

    # Felder nach Lehrer dynamisch einlesen bis naechste Klasse
    rest = [extra_vertreter] if extra_vertreter else []
    j = start + 3
    while j < len(lines) and len(rest) < 6:
        val = lines[j].strip()
        if val == "---":
            rest.append("")
            j += 1
            continue
        if is_next_class(val) and len(rest) >= 1:
            break
        rest.append(val)
        j += 1

    # rest[0] = vertreter oder "vertreter raum" zusammen
    # rest[1] = raum oder fach
    # rest[2] = fach oder text
    # rest[3+] = text
    vertreter = ""
    raum      = ""
    fach      = ""
    text      = ""

    if len(rest) >= 1:
        v = rest[0]
        if " " in v:
            parts = v.split(None, 1)
            vertreter = parts[0]
            raum      = parts[1]
        elif any(ch.isdigit() for ch in v):
            # Raum ohne Vertretungslehrer (z.B. Klassenleitungstag: "603").
            # Vertreterkuerzel bestehen nur aus Buchstaben; ein Token mit Ziffer
            # ist ein Raum, kein Vertreter.
            raum = v
        else:
            vertreter = v

    if len(rest) >= 2 and not raum:
        r1 = rest[1]
        # PyMuPDF merged manchmal Raum- und Fach-Spalte ("A1.17 GE")
        if " " in r1:
            parts = r1.split(None, 1)
            raum, fach = parts[0], parts[1]
        else:
            raum = r1
    elif len(rest) >= 2 and raum:
        fach = rest[1]

    if len(rest) >= 3:
        text = " ".join(rest[2:])

    if lehrer == "---":
        lehrer = ""
    if vertreter == "---":
        vertreter = ""
    if raum == "---":
        raum = ""
    if fach == "---":
        fach = ""

    return {
        "klasse": klasse, "stunde": stunde,
        "lehrer": lehrer, "vertreter": vertreter,
        "raum": raum, "fach": fach, "text": text
    }, j

def check_pdf_header(pdf_bytes, target_date):
    """Öffnet das PDF einmal und gibt (datum_stimmt, pdf_stand_iso) zurück."""
    d = date.fromisoformat(target_date)
    pattern = f"{d.day}.{d.month}."
    day_name = DAYS_DE[d.weekday()]
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
    date_ok = (pattern in text and day_name in text)
    if not date_ok:
        # Diagnose fuers Lauf-Log: welche Daten und Wochentage stehen im PDF?
        daten = sorted(set(re.findall(r"\b\d{1,2}\.\d{1,2}\.(?:\d{2,4})?", text)))
        tage = [t for t in DAYS_DE.values() if t in text]
        print(f"Datumspruefung: gesucht '{pattern}' + '{day_name}', "
              f"gefunden Daten {daten[:10]}, Wochentage {tage}")
    m = re.search(r'(\d{1,2}\.\d{1,2}\.\d{4})\s+(\d{1,2}:\d{2})', text)
    pdf_stand = None
    if m:
        try:
            dt = datetime.strptime(m.group(1) + " " + m.group(2), "%d.%m.%Y %H:%M")
            pdf_stand = dt.replace(tzinfo=ZoneInfo("Europe/Berlin")).isoformat()
        except ValueError as e:
            print(f"Warnung: pdf_stand konnte nicht geparst werden: {e}")
    return date_ok, pdf_stand

def klassen_im_pdf(pdf_bytes):
    """Alle klassenartigen Kuerzel im PDF mit Haeufigkeit.

    Dient der Diagnose: damit laesst sich im Lauf-Log unterscheiden, ob es
    fuer die Klasse wirklich keine Vertretung gibt oder ob die Klasse nur
    nicht erkannt wurde (z.B. geaenderte Schreibweise).
    """
    zaehler = {}
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            for block in page.get_text("blocks"):
                for ln in block[4].split("\n"):
                    ln = ln.strip()
                    if ln and is_next_class(ln):
                        kern = ln.strip("()")
                        zaehler[kern] = zaehler.get(kern, 0) + 1
    return zaehler

def parse_class_data(pdf_bytes, target_class):
    data = []
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            for block in page.get_text("blocks"):
                lines = [ln.strip() for ln in block[4].split("\n") if ln.strip()]
                i = 0
                while i < len(lines):
                    if class_matches(lines[i], target_class):
                        entry, next_i = parse_entry(lines, i)
                        logging.debug("TREFFER: %s", entry)
                        data.append(entry)
                        i = next_i
                    else:
                        i += 1

    gefunden = klassen_im_pdf(pdf_bytes)
    if gefunden:
        print("Klassen im PDF: " + ", ".join(f"{k}({n})" for k, n in sorted(gefunden.items())))
    else:
        print("Klassen im PDF: KEINE erkannt – Layout womoeglich geaendert.")
    if not data:
        passend = [k for k in gefunden if class_matches(k, target_class)]
        if passend:
            print(f"Hinweis: {target_class} steht im PDF ({', '.join(passend)}), "
                  "aber es wurde kein Eintrag gelesen – bitte pruefen.")
        else:
            print(f"Keine Vertretung fuer {target_class} in diesem PDF.")
    print("Gesamt: " + str(len(data)) + " Eintraege")
    return data

if __name__ == "__main__":
    target_date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    url = ISERV_URL.format(date=target_date)
    try:
        session = get_authenticated_session()
        pdf_bytes = fetch_pdf(session, url)
        if not pdf_bytes:
            sys.exit(1)   # kein PDF – erwartet (exit 1)
        date_ok, pdf_stand = check_pdf_header(pdf_bytes, target_date)
        if not date_ok:
            print("PDF enthält nicht das Zieldatum – kein Plan verfügbar.")
            sys.exit(1)   # falsches Datum – erwartet (exit 1)
        print("PDF-Stand: " + str(pdf_stand))
        class_data = parse_class_data(pdf_bytes, TARGET_CLASS)
        output = {"date": target_date, "class": TARGET_CLASS, "substitutions": class_data, "pdf_stand": pdf_stand}
        out_file = sys.argv[2] if len(sys.argv) > 2 else "latest_7c.json"
        data_path = Path(__file__).resolve().parents[1] / "data" / out_file
        data_path.parent.mkdir(exist_ok=True)
        with open(data_path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print("Fertig!")
    except (ValueError, requests.RequestException) as e:
        print("FEHLER: " + str(e), file=sys.stderr)
        sys.exit(2)   # echter Fehler (Login, Netzwerk) – exit 2
    except Exception:
        traceback.print_exc()
        sys.exit(2)   # unerwartete Exception – exit 2
