#!/usr/bin/env python3
"""Baut die Wochenuebersicht (Mo bis Fr) aus dem Untis-Plan und den
vorhandenen Vertretungsdaten nach data/week_7c.json.

Der regulaere Wochenplan liegt vollstaendig in untis_7c.json vor. Vertretungen
gibt es nur fuer die Tage, fuer die die Schule bereits ein PDF veroeffentlicht
hat. Tage ohne Vertretungsdaten werden mit has_vertretungsplan=False
gekennzeichnet, damit im Frontend kein falscher Eindruck von Vollstaendigkeit
entsteht.

Wurde ein Tag in einem frueheren Lauf schon mit Vertretungsplan gebaut, bleibt
dieser Stand erhalten, wenn er in diesem Lauf nicht abgerufen wurde (morgens
werden nur der laufende Tag und der Folgetag geholt).
"""
import json, sys
from pathlib import Path
from datetime import datetime, date, timedelta, timezone

from build_today import build_plan, fach_name, load_fach_map, load_json, load_untis
from constants import DAYS_DE

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"

def week_start(d: date) -> date:
    """Montag der Woche, die d enthaelt."""
    return d - timedelta(days=d.weekday())


def vtg_file_by_date() -> dict:
    """Mappt Datum -> Vertretungsdateiname fuer alle vorhandenen Dateien.

    run_all.py legt latest_7c.json (heute), latest_7c_tomorrow.json (morgen)
    und latest_7c_extra_<datum>.json fuer die uebrigen Schultage der Woche an.
    Zugeordnet wird ueber das date-Feld in der Datei, nicht ueber den Namen.
    """
    mapping = {}
    # Extras zuerst, damit die beiden Hauptdateien bei gleichem Datum gewinnen:
    # sie werden bei jedem Lauf frisch geschrieben.
    dateien = sorted(DATA.glob("latest_7c*.json"),
                     key=lambda p: ("extra" not in p.name, p.name))
    for pfad in dateien:
        data = load_json(pfad)
        d = data.get("date")
        if d:
            mapping[d] = pfad.name
    return mapping


def wahlgruppen(plaene: list[dict], fach_map: dict) -> list[dict]:
    """Parallelkurse der Klasse als Gruppen, z.B. Latein/Franzoesisch.

    Mehrere echte Faecher in derselben Stunde gehoeren zu einer Wahlgruppe,
    ueber alle Stunden per Union-Find zusammengefasst. Grundlage ist der
    Untis-Plan, nicht die angezeigte Woche: liegen alle Stunden einer Gruppe
    auf Ferien oder einem Projekttag, fehlte sie sonst in der Kurswahl.
    Die id entspricht der, unter der das Frontend die Auswahl speichert.
    """
    eltern = {}

    def finde(x):
        while eltern[x] != x:
            eltern[x] = eltern[eltern[x]]
            x = eltern[x]
        return x

    for plan in plaene:
        for stunde, tage in plan.items():
            if not str(stunde).isdigit():
                continue
            for lektionen in (tage or {}).values():
                kuerzel = sorted({l["fach"].lstrip(".") for l in lektionen or []
                                  if l.get("fach") and not l["fach"].lstrip(".").upper().startswith("NK")})
                if len(kuerzel) < 2:
                    continue
                for k in kuerzel:
                    eltern.setdefault(k, k)
                for k in kuerzel[1:]:
                    eltern[finde(k)] = finde(kuerzel[0])

    gruppen = {}
    for k in eltern:
        gruppen.setdefault(finde(k), []).append(k)
    return sorted(({"id": "|".join(sorted(m)),
                    "mitglieder": [{"kurz": k, "fach": fach_name(k, fach_map)} for k in sorted(m)]}
                   for m in gruppen.values()), key=lambda g: g["id"])


def build_week(target_date: str | None = None, vorher_datei: str = "week_7c.json") -> dict:
    if target_date:
        base_day = date.fromisoformat(target_date)
    else:
        base_day = datetime.now(timezone.utc).date()
    monday = week_start(base_day)
    by_date = vtg_file_by_date()

    # Bisherigen Stand einlesen. Morgens werden die spaeteren Wochentage nicht
    # abgerufen (siehe WEEK_FETCH_FROM_HOUR); ohne diesen Uebertrag wuerden
    # ihre bereits bekannten Vertretungen bis 9 Uhr aus der Ansicht fallen.
    vorher = {t.get("date"): t for t in load_json(DATA / vorher_datei).get("days", [])}

    days = []
    untis_stale = False
    untis_schuljahr = ""
    for offset in range(5):
        d = monday + timedelta(days=offset)
        iso = d.isoformat()
        vtg = by_date.get(iso)
        if vtg is None:
            alt = vorher.get(iso)
            if alt and alt.get("has_vertretungsplan"):
                days.append(alt)
                continue
        # Ohne passende Vertretungsdatei einen leeren Platzhalter verwenden,
        # damit build_plan den regulaeren Plan liefert.
        plan_data = build_plan(iso, vtg_file=vtg or "__keine__.json")
        if plan_data is None:
            continue
        untis_stale = untis_stale or plan_data["untis_stale"]
        untis_schuljahr = untis_schuljahr or plan_data["untis_schuljahr"]
        days.append({
            "date": iso,
            "day": DAYS_DE[d.weekday()],
            "plan": plan_data["plan"],
            "vtg_count": plan_data["vtg_count"],
            "has_vertretungsplan": vtg is not None and not plan_data.get("schulfrei"),
            "schulfrei": plan_data.get("schulfrei", ""),
            "pdf_stand": plan_data["pdf_stand"],
        })

    # Je Tag der Untis-Plan, der an diesem Tag gilt (valid_from, Vorversion)
    plaene = [load_untis((monday + timedelta(days=o)).isoformat())[0] for o in range(5)]

    return {
        "week_start": monday.isoformat(),
        "class": "07c",
        "days": days,
        "wahlgruppen": wahlgruppen(plaene, load_fach_map()),
        "untis_schuljahr": untis_schuljahr,
        "untis_stale": untis_stale,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    out_file = sys.argv[2] if len(sys.argv) > 2 else "week_7c.json"
    if not (DATA / "untis_7c.json").exists():
        print("FEHLER: untis_7c.json fehlt – bitte parse_untis.py ausführen.")
        sys.exit(1)

    week = build_week(target, vorher_datei=out_file)
    if not week["days"]:
        print("FEHLER: Keine Tage gebaut.")
        sys.exit(1)

    with open(DATA / out_file, "w", encoding="utf-8") as f:
        json.dump(week, f, indent=2, ensure_ascii=False)

    if week["untis_stale"]:
        print("WARNUNG: Untis-Plan ist aus Schuljahr " + week["untis_schuljahr"]
              + ", regulaere Stunden koennen falsch sein.")
    print("Woche ab " + week["week_start"] + ":")
    for tag in week["days"]:
        vtg = "mit Vertretungsplan" if tag["has_vertretungsplan"] else "nur regulaer"
        stunden = len({p["stunde"] for p in tag["plan"]})
        print(f"  {tag['day']:<11} {tag['date']}  {stunden} Std, "
              f"{tag['vtg_count']} Aenderungen ({vtg})")
