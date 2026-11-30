#!/usr/bin/env python3
"""Archiviert jede Version der Vertretungsplan-PDFs lokal fuer spaetere Auswertung.

Laeuft per Cron auf dem Trigger-Host, unabhaengig von der GitHub-Pipeline.
Die PDFs sind nicht oeffentlich und gehoeren deshalb nie ins (oeffentliche)
Repo: Ablage ausserhalb, Standard /root/leibniz-archiv, per LEIBNIZ_ARCHIV
aenderbar.

Abgerufen werden heute und die naechsten Schultage. Jede inhaltlich neue
Version wird gespeichert, auch PDFs, die die Datumspruefung nicht bestehen:
gerade die sind fuer die Fehlersuche interessant.

Ablage:  <archiv>/<plandatum>/<abrufzeit>_<sha8>.pdf
Index:   <archiv>/index.csv  (eine Zeile je gespeicherter Version)
"""
import csv, hashlib, os, sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fetch_and_build import (ISERV_URL, check_pdf_header, fetch_pdf,
                             get_authenticated_session)

TZ = ZoneInfo("Europe/Berlin")
ARCHIV = Path(os.environ.get("LEIBNIZ_ARCHIV", "/root/leibniz-archiv"))
TAGE_VORAUS = 5   # heute plus die naechsten Schultage
INDEX_FELDER = ["plandatum", "abgerufen", "pdf_stand", "datum_ok", "bytes", "sha256", "datei"]


def plandaten(heute: date, anzahl: int = TAGE_VORAUS) -> list[str]:
    """Heute (falls Schultag) und die folgenden Wochentage, insgesamt `anzahl`."""
    tage, d = [], heute
    while len(tage) < anzahl:
        if d.weekday() < 5:
            tage.append(d.isoformat())
        d += timedelta(days=1)
    return tage


def speichern(archiv: Path, plandatum: str, pdf: bytes, jetzt: datetime,
              pdf_stand: str | None, datum_ok: bool) -> Path | None:
    """Legt das PDF ab, sofern genau dieser Inhalt fuer den Tag noch fehlt.

    iServ liefert fuer noch nicht veroeffentlichte Tage oft kein 404, sondern
    das PDF eines anderen Tages. Solche Kopien (Datumspruefung schlaegt fehl)
    nur ablegen, wenn der Inhalt nirgends im Archiv liegt.
    """
    sha = hashlib.sha256(pdf).hexdigest()
    ordner = archiv / plandatum
    suche = ordner if datum_ok else archiv
    if suche.is_dir() and any(suche.rglob(f"*_{sha[:8]}.pdf")):
        return None
    ordner.mkdir(parents=True, exist_ok=True)
    datei = ordner / f"{jetzt:%Y%m%d-%H%M%S}_{sha[:8]}.pdf"
    datei.write_bytes(pdf)

    index = archiv / "index.csv"
    neu = not index.exists()
    with open(index, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=INDEX_FELDER)
        if neu:
            w.writeheader()
        w.writerow({"plandatum": plandatum, "abgerufen": jetzt.isoformat(timespec="seconds"),
                    "pdf_stand": pdf_stand or "", "datum_ok": int(datum_ok),
                    "bytes": len(pdf), "sha256": sha,
                    "datei": str(datei.relative_to(archiv))})
    return datei


def main() -> int:
    jetzt = datetime.now(TZ)
    session = get_authenticated_session()
    fehler = 0
    for plandatum in plandaten(jetzt.date()):
        try:
            pdf = fetch_pdf(session, ISERV_URL.format(date=plandatum))
        except Exception as e:   # ein Tag darf die anderen nicht blockieren
            print(f"{plandatum}: Abruf fehlgeschlagen: {e}", file=sys.stderr)
            fehler += 1
            continue
        if not pdf:
            continue
        datum_ok, pdf_stand = check_pdf_header(pdf, plandatum)
        datei = speichern(ARCHIV, plandatum, pdf, jetzt, pdf_stand, datum_ok)
        if datei:
            print(f"{plandatum}: neue Version gespeichert: {datei}")
    return 2 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
