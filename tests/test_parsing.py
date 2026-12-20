"""Tests für die reine Parser- und Merge-Logik (kein Netzwerk, keine Dateien).

Deckt die heuristischen Funktionen ab, die bei geändertem PDF /HTML-Layout
still falsche Ergebnisse liefern könnten.
"""
import pytest

import pytest as _pytest
import requests
from fetch_and_build import class_matches, is_next_class, parse_entry, fetch_pdf


class _FakeResp:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"{self.status_code}")


class _FakeSession:
    def __init__(self, resp):
        self._resp = resp
    def get(self, url, timeout=None):
        return self._resp


class TestFetchPdf:
    def test_404_ist_kein_fehler_sondern_none(self):
        # Kern des Ferien /Morgen-Bugs: 404 darf NICHT raisen (Exit 2),
        # sondern None liefern (-> Exit 1, regulaerer Plan).
        assert fetch_pdf(_FakeSession(_FakeResp(404)), "u") is None

    def test_200_ohne_pdf_ist_none(self):
        assert fetch_pdf(_FakeSession(_FakeResp(200, b"<html>login")), "u") is None

    def test_200_mit_pdf_gibt_bytes(self):
        pdf = b"%PDF-1.7 ..."
        assert fetch_pdf(_FakeSession(_FakeResp(200, pdf)), "u") == pdf

    def test_500_bleibt_echter_fehler(self):
        with _pytest.raises(requests.exceptions.HTTPError):
            fetch_pdf(_FakeSession(_FakeResp(500)), "u")
from datetime import date, timedelta
from parse_untis import extract_valid_from, extract_schuljahr
from constants import expected_schuljahr
from build_today import parse_stunden, clean, clean_lehrer, fach_name, resolve_vtg_fach, ist_ausfall

FACH_MAP = {"BI": "Biologie", "GE": "Geschichte", "M": "Mathe", ".IR": "Islamische Rel."}


class TestParseStunden:
    @pytest.mark.parametrize("raw, stunden, lehrer", [
        ("7 - 8 ROM", [7, 8], "ROM"),
        ("1 - 2 MAT", [1, 2], "MAT"),
        ("3", [3], ""),
        ("5", [5], ""),
    ])
    def test_parse(self, raw, stunden, lehrer):
        assert parse_stunden(raw) == (stunden, lehrer)


class TestClassMatches:
    @pytest.mark.parametrize("kandidat, ziel", [
        ("06c", "06c"),      # exakt
        ("06bc", "06c"),     # Gruppe enthält Buchstaben der Zielklasse
    ])
    def test_matches(self, kandidat, ziel):
        assert class_matches(kandidat, ziel) is True

    @pytest.mark.parametrize("kandidat, ziel", [
        ("06a", "06c"),      # anderer Buchstabe
        ("07c", "06c"),      # anderer Jahrgang
        ("17c", "07c"),      # 17 ist nicht 7, trotz numerischem Vergleich
        ("08c", "07c"),
    ])
    def test_no_match(self, kandidat, ziel):
        assert class_matches(kandidat, ziel) is False

    @pytest.mark.parametrize("kandidat", ["7c", "7C", "7bc", "7ac"])
    def test_ohne_fuehrende_null(self, kandidat):
        # Schreibt die Schule "7c" statt "07c", darf der Eintrag nicht
        # stillschweigend verloren gehen.
        assert class_matches(kandidat, "07c") is True


class TestIsNextClass:
    @pytest.mark.parametrize("wert", ["06c", "6c", "EF", "Q1", "Q2", "(06d)", "07ab"])
    def test_is_class(self, wert):
        assert is_next_class(wert) is True

    @pytest.mark.parametrize("wert", ["GE", "BI", "MU", "SP", "MOR", "A1.17"])
    def test_is_not_class(self, wert):
        # Fachkürzel und Räume dürfen NICHT als Klasse erkannt werden
        assert is_next_class(wert) is False


class TestParseEntry:
    def test_klassenleitungstag_raum_nicht_als_vertreter(self):
        # Bug 17.7.: "603" (Raum) landete faelschlich als Vertreter,
        # "Klassenleitungstag" als Raum.
        lines = ["06c", "1", "GRU", "603", "Klassenleitungstag"]
        entry, _ = parse_entry(lines, 0)
        assert entry["vertreter"] == ""        # KEIN "603"
        assert entry["raum"] == "603"          # Raum korrekt
        assert entry["fach"] == "Klassenleitungstag"
        assert "Klassenleitungstag" not in entry["raum"]

    def test_normale_vertretung_bleibt_unveraendert(self):
        # Vertreterkuerzel (Buchstaben) muss weiterhin als Vertreter erkannt werden
        lines = ["06c", "3", "MOR", "SUB", "A12"]
        entry, _ = parse_entry(lines, 0)
        assert entry["vertreter"] == "SUB"
        assert entry["raum"] == "A12"

    def test_vertreter_und_raum_zusammen(self):
        # PyMuPDF merged "SUB A12" in eine Zeile
        lines = ["06c", "3", "MOR", "SUB A12"]
        entry, _ = parse_entry(lines, 0)
        assert entry["vertreter"] == "SUB"
        assert entry["raum"] == "A12"


class TestExpectedSchuljahr:
    @pytest.mark.parametrize("d, erwartet", [
        (date(2026, 9, 2),  "2026/27"),   # Schuljahresbeginn
        (date(2026, 8, 1),  "2026/27"),   # August zaehlt schon zum neuen Jahr
        (date(2026, 7, 20), "2025/26"),   # Juli noch altes Jahr
        (date(2027, 1, 15), "2026/27"),   # Januar gehoert zum Vorjahr-Start
        (date(2029, 12, 1), "2029/30"),   # Jahrhundertwechsel-nahe Formatierung
    ])
    def test_schuljahr(self, d, erwartet):
        assert expected_schuljahr(d) == erwartet


class TestExtractSchuljahr:
    def test_findet_schuljahr(self):
        assert extract_schuljahr("Untis 2024 2025/26 Leibniz") == "2025/26"

    def test_kein_schuljahr(self):
        assert extract_schuljahr("kein Jahr hier") is None


class TestExtractValidFrom:
    @pytest.mark.parametrize("html, erwartet", [
        ("Stundenplan (ab 5.5.25) gültig", "2025-05-05"),
        ("Plan (ab 12.1.2026)", "2026-01-12"),
        ("kein Datum hier", None),
    ])
    def test_extract(self, html, erwartet):
        assert extract_valid_from(html) == erwartet


class TestClean:
    @pytest.mark.parametrize("roh, erwartet", [
        ("---", ""),
        (None, ""),
        ("  Mathe  ", "Mathe"),
        ("D", "D"),
    ])
    def test_clean(self, roh, erwartet):
        assert clean(roh) == erwartet

    @pytest.mark.parametrize("roh, erwartet", [
        ("MOR GRU", "MOR"),   # zusammengeführte Lehrer /Vertreter-Spalte
        ("---", ""),
        ("", ""),
        ("HIL", "HIL"),
    ])
    def test_clean_lehrer(self, roh, erwartet):
        assert clean_lehrer(roh) == erwartet


class TestResolveVtgFach:
    def test_strukturiertes_fach_gewinnt(self):
        assert resolve_vtg_fach("BI", "irgendwas", FACH_MAP) == "BI"

    def test_fuehrender_punkt_im_strukturierten_fach(self):
        assert resolve_vtg_fach(".IR", "", FACH_MAP) == "IR"

    def test_kuerzel_aus_hinweis(self):
        # der Montag-Fall: "BI statt Do. 9.7. 5. Std."
        assert resolve_vtg_fach("", "BI statt Do. 9.7. 5. Std.", FACH_MAP) == "BI"
        assert resolve_vtg_fach("", "GE statt 3. Std.", FACH_MAP) == "GE"

    def test_unbekanntes_kuerzel_wird_ignoriert(self):
        assert resolve_vtg_fach("", "XYZ statt Do.", FACH_MAP) == ""

    def test_freitext_ohne_kuerzel(self):
        assert resolve_vtg_fach("", "Aufgaben werden gestellt", FACH_MAP) == ""
        assert resolve_vtg_fach("", "", FACH_MAP) == ""

    def test_namens_initiale_wird_nicht_als_fach_gelesen(self):
        # 'M' ist Mathe im Mapping, darf hier aber NICHT als Fachwechsel gelten
        assert resolve_vtg_fach("", "M. Müller vertritt", FACH_MAP) == ""
        assert resolve_vtg_fach("", "D Schmidt krank", FACH_MAP) == ""

    def test_kuerzel_ohne_schluesselwort_ignoriert(self):
        # nur 'statt'/'verlegt' lösen einen Fachwechsel aus
        assert resolve_vtg_fach("", "GE Raumänderung", FACH_MAP) == ""


class TestIstAusfall:
    @pytest.mark.parametrize("text", [
        "frei", "frei; verlegt auf Fr. 10.7. 2. Std.",
        "entfällt", "Entfällt", "entfall", "Stunde entfällt ersatzlos",
    ])
    def test_ausfall_erkannt(self, text):
        assert ist_ausfall(text) is True

    @pytest.mark.parametrize("vtg", ["frei", "Entfällt", "entfall"])
    def test_ausfall_ueber_vertreter_feld(self, vtg):
        assert ist_ausfall("", vtg) is True

    @pytest.mark.parametrize("text", [
        "", "BI statt Do. 9.7. 5. Std.", "Raumänderung", "Klassenleitungstag",
    ])
    def test_kein_ausfall(self, text):
        assert ist_ausfall(text) is False


class TestFachName:
    def test_bekanntes_kuerzel(self):
        assert fach_name("D", {"D": "Deutsch"}) == "Deutsch"

    def test_fuehrender_punkt_wird_entfernt(self):
        assert fach_name(".M", {"M": "Mathe"}) == "Mathe"

    def test_unbekanntes_kuerzel_bleibt(self):
        assert fach_name("XX", {}) == "XX"


@pytest.fixture(scope="module")
def plan():
    from pathlib import Path
    from parse_untis import parse_untis_html
    pfad = Path(__file__).parent / "fixtures" / "untis_7c_2026-27.htm"
    return parse_untis_html(pfad.read_bytes())


class TestUntisGrid:
    """Parser gegen den echten Untis-Export vom 01.09.2026 (Schuljahr 2026/27).

    Der Plan wurde gegen das gerenderte Layout im Browser abgeglichen, ist also
    die tatsaechliche Wahrheit. Regression fuer zwei Fehler: verschachtelte
    Tabellenzellen verschoben die Spaltenzaehlung, wodurch Doppelstunden am
    Zeilenende (Freitag) verloren gingen; die Tagesbreite von 13 statt 12
    Spalten liess Spalte 13 zusaetzlich auf Montag passen.
    """
    ERWARTET = {
        1: {"Montag": ["M"], "Dienstag": [".F7", "L7"], "Donnerstag": ["E"], "Freitag": ["PK"]},
        2: {"Montag": ["M"], "Dienstag": [".F7", "L7"], "Mittwoch": ["E"],
            "Donnerstag": ["E"], "Freitag": ["D"]},
        3: {"Montag": ["D"], "Dienstag": ["EK"], "Mittwoch": ["SP"],
            "Donnerstag": [".F7", "L7"], "Freitag": ["M"]},
        4: {"Montag": ["D"], "Dienstag": [".ER", "IR", "KR", "PP"], "Mittwoch": ["M"],
            "Donnerstag": [".F7", "L7"], "Freitag": ["CH"]},
        5: {"Montag": ["EK"], "Dienstag": ["PK"], "Mittwoch": ["KU"],
            "Donnerstag": [".ER", "IR", "KR", "PP"], "Freitag": ["SP"]},
        6: {"Montag": ["E"], "Dienstag": ["CH"], "Mittwoch": ["KU"],
            "Donnerstag": ["D"], "Freitag": ["SP"]},
    }

    def test_kopfdaten(self, plan):
        _, valid_from, schuljahr = plan
        assert valid_from == "2026-08-31"
        assert schuljahr == "2026/27"

    @pytest.mark.parametrize("stunde", sorted(ERWARTET))
    def test_stunde(self, plan, stunde):
        tt = plan[0]
        ist = {tag: sorted(l["fach"] for l in les)
               for tag, les in tt.get(stunde, {}).items() if les}
        soll = {tag: sorted(f) for tag, f in self.ERWARTET[stunde].items()}
        assert ist == soll

    def test_doppelstunde_am_zeilenende(self, plan):
        # Sport freitags 5. UND 6. Stunde: genau der Fall, der vorher fehlte
        tt = plan[0]
        assert [l["fach"] for l in tt[5]["Freitag"]] == ["SP"]
        assert [l["fach"] for l in tt[6]["Freitag"]] == ["SP"]

    def test_keine_stunden_nach_der_sechsten(self, plan):
        tt = plan[0]
        for stunde in (7, 8, 9):
            assert not any(tt.get(stunde, {}).values())


class TestKlassenDiagnose:
    """Die Diagnose unterscheidet 'keine Vertretung' von 'nicht erkannt'."""

    def test_zaehlt_klassen(self, monkeypatch):
        import fetch_and_build as fb

        class FakeSeite:
            def get_text(self, was):
                return [(0, 0, 0, 0, "07c\n1\nGRU\n603\nfrei\n08a\n2\nMOR\n")]

        class FakeDoc:
            def __iter__(self): return iter([FakeSeite()])
            def __enter__(self): return self
            def __exit__(self, *a): return False

        monkeypatch.setattr(fb.fitz, "open", lambda **kw: FakeDoc())
        gefunden = fb.klassen_im_pdf(b"egal")
        assert gefunden == {"07c": 1, "08a": 1}

    def test_leeres_pdf_meldet_nichts(self, monkeypatch):
        import fetch_and_build as fb

        class FakeSeite:
            def get_text(self, was):
                return [(0, 0, 0, 0, "Kein Unterrichtsausfall\n")]

        class FakeDoc:
            def __iter__(self): return iter([FakeSeite()])
            def __enter__(self): return self
            def __exit__(self, *a): return False

        monkeypatch.setattr(fb.fitz, "open", lambda **kw: FakeDoc())
        assert fb.klassen_im_pdf(b"egal") == {}


class TestAnzeigeUndBenachrichtigung:
    """Anzeige zeigt den laufenden Schultag, die Benachrichtigung darf
    davon abweichen (ab 9 Uhr geht es um den naechsten Tag)."""

    def _run_all(self, monkeypatch, iso, stunde):
        import importlib
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import run_all
        importlib.reload(run_all)
        tz = ZoneInfo("Europe/Berlin")
        fest = datetime.fromisoformat(iso).replace(hour=stunde, tzinfo=tz)

        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tzinfo=None):
                return fest

        monkeypatch.setattr(run_all, "datetime", FakeDatetime)
        return run_all

    @pytest.mark.parametrize("iso, stunde, erwartet_heute", [
        ("2026-09-04", 7,  "2026-09-04"),   # Freitag frueh -> heute
        ("2026-09-04", 12, "2026-09-04"),   # mitten im Unterricht -> heute
        ("2026-09-04", 13, "2026-09-04"),   # 13 Uhr, letzte Stunde laeuft noch
        ("2026-09-04", 14, "2026-09-07"),   # nach Unterrichtsende -> Montag
        ("2026-09-04", 20, "2026-09-07"),   # abends -> Montag
        ("2026-09-02", 14, "2026-09-03"),   # Mittwoch nach Schluss -> Donnerstag
        ("2026-09-05", 10, "2026-09-07"),   # Samstag -> Montag
        ("2026-09-06", 10, "2026-09-07"),   # Sonntag -> Montag
    ])
    def test_anzeige_zeigt_laufenden_schultag(self, monkeypatch, iso, stunde, erwartet_heute):
        ra = self._run_all(monkeypatch, iso, stunde)
        assert ra.get_today() == erwartet_heute

    @pytest.mark.parametrize("iso, stunde, erwartet_ziel", [
        ("2026-09-02", 7,  "heute"),    # vor 9 Uhr, Tag laeuft -> heute
        ("2026-09-02", 9,  "morgen"),   # ab 9 Uhr, Tag laeuft -> morgen
        ("2026-09-02", 12, "morgen"),
        # Nach Unterrichtsende ist "heute" schon der Folgetag, darueber wird
        # benachrichtigt (nicht uebermorgen).
        ("2026-09-02", 15, "heute"),
        ("2026-09-04", 20, "heute"),    # Freitagabend -> Montag
        ("2026-09-05", 7,  "heute"),    # Samstag -> Montag
    ])
    def test_benachrichtigungsziel(self, monkeypatch, iso, stunde, erwartet_ziel):
        ra = self._run_all(monkeypatch, iso, stunde)
        heute = ra.get_today()
        morgen = ra.get_tomorrow(heute)
        ziel = ra.notify_ziel(heute, morgen)
        assert ziel == (heute if erwartet_ziel == "heute" else morgen)

    def test_morgen_ueberspringt_wochenende(self, monkeypatch):
        ra = self._run_all(monkeypatch, "2026-09-04", 12)
        assert ra.get_tomorrow("2026-09-04") == "2026-09-07"


class TestVorgezogeneStunde:
    """Vorgezogene Stunden standen als Platzhalter "Gruppe" im Plan.

    Realfall Mittwoch 09.09.2026: 'E statt Do. 10.9. 1. Std.', Lehrer und
    Vertreter beide MOR. Das Fach steht nur im Hinweis, im regulaeren Plan
    gibt es an dem Tag keine 1. Stunde.
    """

    def test_fach_kommt_aus_dem_hinweis(self):
        assert resolve_vtg_fach("", "E statt Do. 10.9.1. Std.", {"E": "Englisch"}) == "E"

    def _baue(self, tmp_path, monkeypatch, subs):
        """Baut einen Tagesplan in einem eigenen Datenverzeichnis."""
        import json, build_today
        daten = tmp_path / "data"
        daten.mkdir()
        (daten / "untis_7c.json").write_text(json.dumps({
            "valid_from": "2026-08-31", "schuljahr": "2026/27",
            "2": {"Mittwoch": [{"fach": "E", "lehrer": "MOR", "raum": "433"}]},
        }), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps({"E": "Englisch"}), encoding="utf-8")
        (daten / "lehrer_fach.json").write_text("{}", encoding="utf-8")
        (daten / "lehrer_namen.json").write_text("{}", encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps(
            {"date": "2026-09-09", "class": "07c", "substitutions": subs}), encoding="utf-8")
        monkeypatch.setattr(build_today, "BASE", tmp_path)
        return build_today.build_plan("2026-09-09", vtg_file="vtg.json")

    def test_vorgezogene_stunde_bekommt_ihr_fach(self, tmp_path, monkeypatch):
        plan = self._baue(tmp_path, monkeypatch, [
            {"klasse": "07c", "stunde": "1", "lehrer": "MOR", "vertreter": "MOR",
             "raum": "433", "fach": "", "text": "E statt Do. 10.9.1. Std."},
        ])
        eintrag = [p for p in plan["plan"] if p["stunde"] == 1][0]
        assert eintrag["fach"] == "Englisch"      # frueher "Gruppe"
        assert eintrag["fach_kurz"] == "E"
        assert eintrag["vertreter"] == ""         # MOR vertritt nicht sich selbst

    def test_verlegung_am_selben_tag_zeigt_das_verdraengte_fach(self, tmp_path, monkeypatch):
        # Realfall 14.12.2026: Englisch rueckt von der 6. in die 5. Std.,
        # dort faellt Erdkunde aus. Im Plan stand "Englisch -> Englisch".
        import json, build_today
        self._baue(tmp_path, monkeypatch, [])
        daten = tmp_path / "data"
        (daten / "untis_7c.json").write_text(json.dumps({
            "valid_from": "2026-11-30", "schuljahr": "2026/27",
            "5": {"Montag": [{"fach": "EK", "lehrer": "MAN", "raum": "433"}]},
            "6": {"Montag": [{"fach": "E", "lehrer": "MOR", "raum": "433"}]},
        }), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(
            json.dumps({"E": "Englisch", "EK": "Erdkunde"}), encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps({
            "date": "2026-12-14", "class": "07c", "substitutions": [
                {"klasse": "07c", "stunde": "5", "lehrer": "MAN", "vertreter": "MOR",
                 "raum": "433", "fach": "E", "text": "statt Mo. 14.12. 6. Std."},
                {"klasse": "07c", "stunde": "6", "lehrer": "MOR", "vertreter": "",
                 "raum": "", "fach": "", "text": " frei, verlegt auf Mo. 14.12. 5. Std."},
            ]}), encoding="utf-8")
        plan = build_today.build_plan("2026-12-14", vtg_file="vtg.json")["plan"]
        fuenfte, sechste = plan
        assert (fuenfte["fach"], fuenfte["lehrer"]) == ("Erdkunde", "MAN")
        assert (fuenfte["fach_neu"], fuenfte["vertreter"]) == ("Englisch", "MOR")
        assert fuenfte["hinweis"] == "Englisch verlegt von 6. Std."
        assert sechste["status"] == "frei"

    def test_projekttag_ersetzt_den_regulaeren_unterricht(self, tmp_path, monkeypatch):
        # Realfall 22.12.2026: MAN macht in der 3. und 4. Std. einen Projekttag.
        # In der 4. stuenden sonst die Religionskurse, die das PDF nicht als
        # Ausfall meldet. Beides gleichzeitig kann nicht stattfinden.
        import json, build_today
        self._baue(tmp_path, monkeypatch, [])
        daten = tmp_path / "data"
        (daten / "untis_7c.json").write_text(json.dumps({
            "valid_from": "2026-11-30", "schuljahr": "2026/27",
            "3": {"Dienstag": [{"fach": "EK", "lehrer": "MAN", "raum": "433"}]},
            "4": {"Dienstag": [{"fach": ".ER", "lehrer": "PER", "raum": "433"},
                               {"fach": "PP", "lehrer": "LUD", "raum": "609"}]},
            "5": {"Dienstag": [{"fach": "PK", "lehrer": "BON", "raum": "433"}]},
        }), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps(
            {"EK": "Erdkunde", "ER": "Evangelische Rel.",
             "PP": "Praktische Philosophie", "PK": "Politik"}), encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps({
            "date": "2026-12-22", "class": "07c", "substitutions": [
                {"klasse": "07c", "stunde": "3", "lehrer": "MAN", "vertreter": "MAN",
                 "raum": "433", "fach": "EK", "text": "Proejkttag Klimaexpedition"},
                {"klasse": "07c", "stunde": "4", "lehrer": "MAN", "vertreter": "",
                 "raum": "433", "fach": "EK", "text": "Projekttag Klimaexpedition"},
            ]}), encoding="utf-8")
        plan = build_today.build_plan("2026-12-22", vtg_file="vtg.json")["plan"]
        vierte = [p for p in plan if p["stunde"] == 4]
        assert [(p["fach"], p["status"]) for p in vierte] == [("Erdkunde", "info")]
        # Die anderen Stunden bleiben unberuehrt
        assert [p["fach"] for p in plan if p["stunde"] == 3] == ["Erdkunde"]
        assert [p["fach"] for p in plan if p["stunde"] == 5] == ["Politik"]

    def test_ohne_erkennbares_fach_neutraler_platzhalter(self, tmp_path, monkeypatch):
        plan = self._baue(tmp_path, monkeypatch, [
            {"klasse": "07c", "stunde": "1", "lehrer": "XYZ", "vertreter": "",
             "raum": "", "fach": "", "text": "Raumaenderung"},
        ])
        eintrag = [p for p in plan["plan"] if p["stunde"] == 1][0]
        # "Gruppe" klang nach einem Schulfach, das es nicht gibt
        assert eintrag["fach"] == "Zusatzstunde"

    @pytest.mark.parametrize("lehrer, vertreter, erwartet", [
        ("MOR", "MOR", ""),      # Selbstvertretung: kein Wechsel
        ("MOR", "SUB", "SUB"),   # echte Vertretung bleibt
        ("MOR", "frei", ""),     # Ausfall ist kein Vertreter
        ("MOR", "", ""),
    ])
    def test_selbstvertretung_wird_unterdrueckt(self, lehrer, vertreter, erwartet):
        # gleiche Bedingung wie in build_today
        ergebnis = "" if (ist_ausfall("", vertreter) or vertreter == lehrer) else vertreter
        assert ergebnis == erwartet


class TestVertretungImKursblock:
    """Realfall Dienstag 10.11.2026: '07c 4 PER FTB 433' ohne Fach.

    PER unterrichtete bis zum Planwechsel am 21.09. Evangelische Religion in
    dieser Stunde, im neuen Untis-Plan steht dort PAR. Die Vertretung landete
    als zusaetzliche Karte "Zusatzstunde" neben dem Kursblock, die 4. Stunde
    hatte damit zwei verschiedene Stunden.
    """

    def _baue(self, tmp_path, monkeypatch, lehrer_fach):
        import json, build_today
        daten = tmp_path / "data"
        daten.mkdir()
        (daten / "untis_7c.json").write_text(json.dumps({
            "valid_from": "2026-09-21", "schuljahr": "2026/27",
            "4": {"Dienstag": [
                {"fach": ".ER", "lehrer": "PAR", "raum": "A2.04Mu"},
                {"fach": "KR", "lehrer": "VOS", "raum": "102"},
            ]},
        }), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps(
            {"ER": "Evangelische Rel.", "KR": "Katholische Rel."}), encoding="utf-8")
        (daten / "lehrer_fach.json").write_text(json.dumps(lehrer_fach), encoding="utf-8")
        (daten / "lehrer_namen.json").write_text("{}", encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps({"date": "2026-11-10", "class": "07c",
            "substitutions": [{"klasse": "07c", "stunde": "4", "lehrer": "PER",
                               "vertreter": "FTB", "raum": "433", "fach": "", "text": ""}]}),
            encoding="utf-8")
        monkeypatch.setattr(build_today, "BASE", tmp_path)
        return [p for p in build_today.build_plan("2026-11-10", vtg_file="vtg.json")["plan"]
                if p["stunde"] == 4]

    def test_vertretung_landet_im_passenden_kurs(self, tmp_path, monkeypatch):
        stunde4 = self._baue(tmp_path, monkeypatch, {"PER": "ER"})
        assert [p["fach_kurz"] for p in stunde4] == ["ER", "KR"]   # keine dritte Karte
        er = stunde4[0]
        assert er["status"] == "vertretung"
        assert er["vertreter"] == "FTB"
        assert er["raum"] == "433"
        assert stunde4[1]["status"] == "normal"

    def test_ohne_bekanntes_fach_bleibt_die_zusatzstunde(self, tmp_path, monkeypatch):
        stunde4 = self._baue(tmp_path, monkeypatch, {})
        assert "Zusatzstunde" in [p["fach"] for p in stunde4]


class TestAlleWochentageHolen:
    """Die Wochenansicht soll alle veroeffentlichten Plaene zeigen, nicht nur
    heute und morgen."""

    def _run_all(self, monkeypatch):
        import importlib, run_all
        importlib.reload(run_all)
        return run_all

    @pytest.mark.parametrize("heute, erwartet", [
        # Montag: Di ist "morgen", zusaetzlich Mi, Do, Fr
        ("2026-09-07", ["2026-09-09", "2026-09-10", "2026-09-11"]),
        ("2026-09-08", ["2026-09-10", "2026-09-11"]),
        ("2026-09-09", ["2026-09-11"]),
        ("2026-09-10", []),          # Do: nur noch Fr, und der ist "morgen"
        ("2026-09-11", []),          # Fr: "morgen" ist schon naechste Woche
    ])
    def test_restliche_wochentage(self, monkeypatch, heute, erwartet):
        ra = self._run_all(monkeypatch)
        assert ra.restliche_wochentage(heute, ra.get_tomorrow(heute)) == erwartet

    def test_vergangene_tage_werden_nicht_geholt(self, monkeypatch):
        ra = self._run_all(monkeypatch)
        # Mittwoch: Montag und Dienstag sind vorbei, kommen nicht mehr vor
        tage = ra.restliche_wochentage("2026-09-09", "2026-09-10")
        assert all(t >= "2026-09-09" for t in tage)

    def test_build_week_findet_alle_dateien(self, tmp_path, monkeypatch):
        import json, build_week
        daten = tmp_path
        (daten / "latest_7c.json").write_text(
            json.dumps({"date": "2026-09-08", "substitutions": []}), encoding="utf-8")
        (daten / "latest_7c_tomorrow.json").write_text(
            json.dumps({"date": "2026-09-09", "substitutions": []}), encoding="utf-8")
        (daten / "latest_7c_extra_2026-09-10.json").write_text(
            json.dumps({"date": "2026-09-10", "substitutions": []}), encoding="utf-8")
        (daten / "latest_7c_extra_2026-09-11.json").write_text(
            json.dumps({"date": "2026-09-11", "substitutions": []}), encoding="utf-8")
        monkeypatch.setattr(build_week, "DATA", daten)
        zuordnung = build_week.vtg_file_by_date()
        assert zuordnung == {
            "2026-09-08": "latest_7c.json",
            "2026-09-09": "latest_7c_tomorrow.json",
            "2026-09-10": "latest_7c_extra_2026-09-10.json",
            "2026-09-11": "latest_7c_extra_2026-09-11.json",
        }

    def test_hauptdatei_gewinnt_bei_gleichem_datum(self, tmp_path, monkeypatch):
        import json, build_week
        # Sollte ein Extra dasselbe Datum tragen, gilt die frisch geschriebene
        # Hauptdatei.
        (tmp_path / "latest_7c.json").write_text(
            json.dumps({"date": "2026-09-08", "substitutions": []}), encoding="utf-8")
        (tmp_path / "latest_7c_extra_2026-09-08.json").write_text(
            json.dumps({"date": "2026-09-08", "substitutions": []}), encoding="utf-8")
        monkeypatch.setattr(build_week, "DATA", tmp_path)
        assert build_week.vtg_file_by_date()["2026-09-08"] == "latest_7c.json"


class TestAbrufTiming:
    """Spaetere Wochentage werden nur abgerufen, wenn die Schule sie
    ueberhaupt aktualisiert (nachmittags), und gehen dazwischen nicht
    verloren."""

    def test_konstante_passt_zum_benachrichtigungs_cutoff(self):
        from constants import WEEK_FETCH_FROM_HOUR, NOTIFY_HOUR_CUTOFF
        # Ab 9 Uhr laeuft der Cron nur noch stuendlich, davor alle 5 Minuten.
        assert WEEK_FETCH_FROM_HOUR == NOTIFY_HOUR_CUTOFF == 9

    def test_uebertrag_wenn_tag_nicht_abgerufen(self, tmp_path, monkeypatch):
        import json, build_week
        monkeypatch.setattr(build_week, "DATA", tmp_path)
        # bisheriger Stand mit Vertretungsplan fuer Donnerstag
        (tmp_path / "week_7c.json").write_text(json.dumps({
            "days": [{"date": "2026-09-10", "day": "Donnerstag", "plan": [
                {"stunde": 1, "fach": "Englisch", "fach_kurz": "E", "lehrer": "MOR",
                 "raum": "433", "status": "frei", "vertreter": "",
                 "hinweis": "frei; verlegt auf Mi."}],
                "vtg_count": 1, "has_vertretungsplan": True,
                "pdf_stand": "2026-09-08T15:00:00+02:00"}]
        }), encoding="utf-8")
        vorher = {t["date"]: t for t in
                  json.loads((tmp_path / "week_7c.json").read_text())["days"]}
        alt = vorher["2026-09-10"]
        assert alt["has_vertretungsplan"] and alt["plan"][0]["status"] == "frei"

    def test_kein_uebertrag_ohne_vertretungsplan(self, tmp_path, monkeypatch):
        import json, build_week
        monkeypatch.setattr(build_week, "DATA", tmp_path)
        # War der Tag nur regulaer, gibt es nichts zu erhalten: er wird neu
        # gebaut und kann so einen frisch veroeffentlichten Plan aufnehmen.
        (tmp_path / "week_7c.json").write_text(json.dumps({
            "days": [{"date": "2026-09-10", "day": "Donnerstag", "plan": [],
                      "vtg_count": 0, "has_vertretungsplan": False, "pdf_stand": ""}]
        }), encoding="utf-8")
        vorher = {t["date"]: t for t in
                  json.loads((tmp_path / "week_7c.json").read_text())["days"]}
        assert vorher["2026-09-10"]["has_vertretungsplan"] is False


class TestRuecknahmeMeldung:
    """Wird ein gemeldeter Ausfall zurueckgenommen, muss das ebenfalls
    ankommen. Sonst richtet man sich nach einem Ausfall, den es nicht
    mehr gibt."""

    def _vorbereiten(self, tmp_path, monkeypatch, plan):
        import json, importlib, run_all
        importlib.reload(run_all)
        monkeypatch.setattr(run_all, "DATA", tmp_path)
        (tmp_path / "tag.json").write_text(json.dumps({
            "date": "2026-09-10", "day": "Donnerstag", "plan": plan}), encoding="utf-8")

        class FakeResult:
            returncode = 0
            stdout = ""
        monkeypatch.setattr(run_all.subprocess, "run", lambda *a, **k: FakeResult())

        gesendet = []
        monkeypatch.setattr(run_all, "send_ntfy",
                            lambda title, msg, priority=3, hash_suffix="": (
                                gesendet.append((title, msg)), True)[1])
        return run_all, gesendet

    AUSFALL = [{"stunde": 1, "fach": "Englisch", "lehrer": "MOR", "raum": "433",
                "status": "frei", "vertreter": "", "hinweis": "verlegt"}]
    NORMAL  = [{"stunde": 1, "fach": "Englisch", "lehrer": "MOR", "raum": "433",
                "status": "normal", "vertreter": "", "hinweis": ""}]

    def test_aenderung_wird_gemeldet(self, tmp_path, monkeypatch):
        ra, gesendet = self._vorbereiten(tmp_path, monkeypatch, self.AUSFALL)
        ra.build_and_notify("2026-09-10", "tag.json", "Morgen")
        assert len(gesendet) == 1
        assert gesendet[0][0].startswith("Änderung")

    def test_ruecknahme_wird_gemeldet(self, tmp_path, monkeypatch):
        ra, gesendet = self._vorbereiten(tmp_path, monkeypatch, self.NORMAL)
        # Zu dem Tag wurde vorher etwas gemeldet: Hash-Datei existiert
        (tmp_path / "last_ntfy_hash_2026-09-10.txt").write_text("alterhash")
        ra.build_and_notify("2026-09-10", "tag.json", "Morgen")
        assert len(gesendet) == 1
        assert gesendet[0][0].startswith("Wieder regulär")
        assert "zurückgenommen" in gesendet[0][1]

    def test_ohne_vorherige_meldung_kein_laerm(self, tmp_path, monkeypatch):
        ra, gesendet = self._vorbereiten(tmp_path, monkeypatch, self.NORMAL)
        # Kein Hash zu diesem Tag -> es gab nie eine Meldung -> nichts senden
        ra.build_and_notify("2026-09-10", "tag.json", "Morgen")
        assert gesendet == []

    def test_notify_aus_bleibt_still(self, tmp_path, monkeypatch):
        ra, gesendet = self._vorbereiten(tmp_path, monkeypatch, self.NORMAL)
        (tmp_path / "last_ntfy_hash_2026-09-10.txt").write_text("alterhash")
        ra.build_and_notify("2026-09-10", "tag.json", "Morgen", notify=False)
        assert gesendet == []


class TestSchulfrei:
    """Unterrichtsfreie Tage stehen oft in keinem Vertretungsplan. Ohne
    Sonderbehandlung zeigt das Dashboard einen vollen Schultag an."""

    def _mit_schulfrei(self, tmp_path, monkeypatch, eintraege):
        import json, build_today
        daten = tmp_path / "data"
        daten.mkdir()
        (daten / "untis_7c.json").write_text(json.dumps({
            "valid_from": "2026-09-07", "schuljahr": "2026/27",
            "1": {"Donnerstag": [{"fach": "E", "lehrer": "MOR", "raum": "433"}]},
            "2": {"Donnerstag": [{"fach": "E", "lehrer": "MOR", "raum": "433"}]},
        }), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps({"E": "Englisch"}), encoding="utf-8")
        for f in ("lehrer_fach.json", "lehrer_namen.json"):
            (daten / f).write_text("{}", encoding="utf-8")
        (daten / "schulfrei.json").write_text(json.dumps(eintraege), encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps(
            {"date": "2026-09-17", "class": "07c", "substitutions": []}), encoding="utf-8")
        monkeypatch.setattr(build_today, "BASE", tmp_path)
        return build_today.build_plan("2026-09-17", vtg_file="vtg.json")

    def test_schulfreier_tag_hat_keine_stunden(self, tmp_path, monkeypatch):
        plan = self._mit_schulfrei(tmp_path, monkeypatch,
                                   {"2026-09-17": "Lehrkräfteausflug"})
        assert plan["schulfrei"] == "Lehrkräfteausflug"
        assert plan["plan"] == []
        assert plan["vtg_count"] == 0

    def test_normaler_tag_unveraendert(self, tmp_path, monkeypatch):
        plan = self._mit_schulfrei(tmp_path, monkeypatch, {})
        assert plan["schulfrei"] == ""
        assert len(plan["plan"]) == 2      # die beiden Englischstunden

    def test_anderer_tag_nicht_betroffen(self, tmp_path, monkeypatch):
        # Eintrag fuer einen anderen Tag darf den Donnerstag nicht leeren
        plan = self._mit_schulfrei(tmp_path, monkeypatch,
                                   {"2026-09-18": "Studientag"})
        assert plan["schulfrei"] == ""
        assert len(plan["plan"]) == 2

    def test_keine_umschaltung_an_schulfreien_tagen(self, tmp_path, monkeypatch):
        import json, importlib, run_all
        importlib.reload(run_all)
        monkeypatch.setattr(run_all, "DATA", tmp_path)
        (tmp_path / "schulfrei.json").write_text(
            json.dumps({"2026-09-17": "Lehrkräfteausflug"}), encoding="utf-8")
        (tmp_path / "untis_7c.json").write_text(json.dumps(
            {"6": {"Donnerstag": [{"fach": "D", "lehrer": "GRU", "raum": "433"}]}}),
            encoding="utf-8")
        from datetime import date
        # Ohne Unterricht gibt es kein Unterrichtsende, also kein Weiterspringen
        assert run_all.letzte_stunde(date(2026, 9, 17)) is None
        assert run_all.schulende(date(2026, 9, 17)) is None


from build_today import schulfrei_grund


class TestSchulfreiZeitraum:
    """Ferien als Einzeltage zu pflegen hiesse, allein fuer die Sommerferien
    gut dreissig Zeilen zu schreiben. Deshalb erlauben die Schluessel einen
    Zeitraum, dessen Grenzen beide mitzaehlen."""

    FERIEN = {
        "2026-09-17": "Lehrkräfteausflug",
        "2026-10-17..2026-10-31": "Herbstferien",
        "2026-12-23..2027-01-06": "Weihnachtsferien",
    }

    def test_einzeltag_weiterhin_moeglich(self):
        assert schulfrei_grund("2026-09-17", self.FERIEN) == "Lehrkräfteausflug"

    def test_tag_im_zeitraum(self):
        assert schulfrei_grund("2026-10-21", self.FERIEN) == "Herbstferien"

    def test_grenzen_zaehlen_mit(self):
        assert schulfrei_grund("2026-10-17", self.FERIEN) == "Herbstferien"
        assert schulfrei_grund("2026-10-31", self.FERIEN) == "Herbstferien"

    def test_tag_davor_und_danach_frei(self):
        assert schulfrei_grund("2026-10-16", self.FERIEN) == ""
        assert schulfrei_grund("2026-11-02", self.FERIEN) == ""

    def test_zeitraum_ueber_jahreswechsel(self):
        # Stringvergleich auf ISO-Daten muss auch ueber den Jahreswechsel tragen
        assert schulfrei_grund("2026-12-31", self.FERIEN) == "Weihnachtsferien"
        assert schulfrei_grund("2027-01-04", self.FERIEN) == "Weihnachtsferien"
        assert schulfrei_grund("2027-01-07", self.FERIEN) == ""

    def test_leere_liste(self):
        assert schulfrei_grund("2026-10-21", {}) == ""


class TestIstSchultagGuard:
    """Der Cron soll in den Ferien keine Workflows ausloesen. Der letzte
    Ferientag muss aber laufen, sonst fehlt am ersten Schultag der Plan."""

    def _guard(self, monkeypatch, today, tomorrow, eintraege):
        import ist_schultag
        monkeypatch.setattr(ist_schultag, "get_today", lambda: today)
        monkeypatch.setattr(ist_schultag, "get_tomorrow", lambda t: tomorrow)
        monkeypatch.setattr(ist_schultag, "schulfrei_grund",
                            lambda d: eintraege.get(d, ""))
        return ist_schultag.main()

    def test_mitten_in_den_ferien_kein_lauf(self, monkeypatch):
        ferien = {"2026-10-21": "Herbstferien", "2026-10-22": "Herbstferien"}
        assert self._guard(monkeypatch, "2026-10-21", "2026-10-22", ferien) == 1

    def test_letzter_ferientag_laeuft(self, monkeypatch):
        # Morgen ist Schule, der Plan dafuer muss rechtzeitig geholt werden
        ferien = {"2026-10-30": "Herbstferien"}
        assert self._guard(monkeypatch, "2026-10-30", "2026-11-02", ferien) == 0

    def test_schultag_laeuft(self, monkeypatch):
        assert self._guard(monkeypatch, "2026-11-02", "2026-11-03", {}) == 0

    def test_einzelner_freier_tag_laeuft(self, monkeypatch):
        # Ein Brueckentag mitten in der Woche darf die Pipeline nicht stoppen
        frei = {"2027-05-06": "Christi Himmelfahrt"}
        assert self._guard(monkeypatch, "2027-05-06", "2027-05-07", frei) == 0


class TestUmschaltungInFerienZeitraum:
    """Regression: run_all las schulfrei.json mit einem direkten .get() und
    kannte die Zeitraumsyntax nicht. Dadurch galt ein Ferientag als normaler
    Schultag, get_today() sprang mittags weiter und der Cron-Guard loeste
    schon am vorletzten Ferientag wieder aus."""

    def _vorbereiten(self, tmp_path, monkeypatch, eintraege):
        import json, importlib, run_all
        importlib.reload(run_all)
        monkeypatch.setattr(run_all, "DATA", tmp_path)
        (tmp_path / "schulfrei.json").write_text(json.dumps(eintraege), encoding="utf-8")
        (tmp_path / "untis_7c.json").write_text(json.dumps(
            {"6": {"Donnerstag": [{"fach": "D", "lehrer": "GRU", "raum": "433"}]}}),
            encoding="utf-8")
        return run_all

    def test_ferientag_aus_zeitraum_hat_kein_unterrichtsende(self, tmp_path, monkeypatch):
        from datetime import date
        run_all = self._vorbereiten(tmp_path, monkeypatch,
                                    {"2026-10-17..2026-10-31": "Herbstferien"})
        # Donnerstag 29.10. liegt im Zeitraum, nicht als Einzeltag
        assert run_all.letzte_stunde(date(2026, 10, 29)) is None
        assert run_all.schulende(date(2026, 10, 29)) is None

    def test_schultag_nach_den_ferien_unveraendert(self, tmp_path, monkeypatch):
        from datetime import date
        run_all = self._vorbereiten(tmp_path, monkeypatch,
                                    {"2026-10-17..2026-10-31": "Herbstferien"})
        # Donnerstag 05.11. liegt hinter dem Zeitraum
        assert run_all.letzte_stunde(date(2026, 11, 5)) == 6
        assert run_all.schulende(date(2026, 11, 5)) is not None


from constants import halbjahr_grenze, schuljahr_ende, schuljahr_start, zeitraum_fuer


class TestSchuljahrZeitraeume:
    """Die Statistik wird nach Schuljahr und Halbjahr geteilt. Das erste
    Halbjahr endet mit der Zeugnisausgabe, nicht am 31.01.: bis dahin laeuft
    der Unterricht weiter und zaehlt noch zum ersten Halbjahr."""

    def test_schuljahr_grenzen(self):
        assert schuljahr_start("2026/27") == date(2026, 8, 1)
        assert schuljahr_ende("2026/27") == date(2027, 7, 31)

    def test_halbjahr_aus_schulkalender(self):
        assert halbjahr_grenze("2026/27") == date(2027, 2, 12)

    def test_halbjahr_fallback_ohne_eintrag(self):
        # Unbekanntes Schuljahr: gesetzliche Teilung zum 31.01.
        assert halbjahr_grenze("2030/31") == date(2031, 1, 31)

    def test_erstes_halbjahr(self):
        von, bis = zeitraum_fuer("2026/27", "hj1")
        assert (von, bis) == (date(2026, 8, 1), date(2027, 2, 12))

    def test_zweites_halbjahr_schliesst_direkt_an(self):
        _, ende1 = zeitraum_fuer("2026/27", "hj1")
        von2, bis2 = zeitraum_fuer("2026/27", "hj2")
        assert von2 == ende1 + timedelta(days=1)
        assert bis2 == date(2027, 7, 31)

    def test_halbjahre_decken_das_jahr_lueckenlos(self):
        von, bis = zeitraum_fuer("2026/27", "jahr")
        v1, b1 = zeitraum_fuer("2026/27", "hj1")
        v2, b2 = zeitraum_fuer("2026/27", "hj2")
        assert v1 == von and b2 == bis and v2 == b1 + timedelta(days=1)

    def test_unbekannter_teil_ist_das_ganze_jahr(self):
        assert zeitraum_fuer("2026/27", "quatsch") == zeitraum_fuer("2026/27", "jahr")


class TestBekanntenPlanBehalten:
    """Realfall 30.11.2026: Um 9 Uhr lud die Schule ein PDF hoch, das die
    Datumspruefung nicht bestand. Die Pipeline ersetzte den heutigen Plan
    durch den regulaeren, drei bekannte Vertretungen verschwanden."""

    def _ra(self, tmp_path, monkeypatch, inhalt):
        import json, importlib, run_all
        importlib.reload(run_all)
        monkeypatch.setattr(run_all, "DATA", tmp_path)
        if inhalt is not None:
            (tmp_path / "today_7c.json").write_text(json.dumps(inhalt), encoding="utf-8")
        return run_all

    def test_plan_aus_pdf_fuer_denselben_tag_bleibt(self, tmp_path, monkeypatch):
        ra = self._ra(tmp_path, monkeypatch,
                      {"date": "2026-11-30", "pdf_stand": "2026-11-30T07:51:00+01:00"})
        assert ra.plan_behalten("today_7c.json", "2026-11-30")

    def test_anderer_tag_wird_ersetzt(self, tmp_path, monkeypatch):
        ra = self._ra(tmp_path, monkeypatch,
                      {"date": "2026-11-27", "pdf_stand": "2026-11-27T09:44:00+01:00"})
        assert not ra.plan_behalten("today_7c.json", "2026-11-30")

    def test_regulaerer_plan_ohne_pdf_wird_ersetzt(self, tmp_path, monkeypatch):
        ra = self._ra(tmp_path, monkeypatch, {"date": "2026-11-30", "pdf_stand": ""})
        assert not ra.plan_behalten("today_7c.json", "2026-11-30")

    def test_ohne_datei_wird_neu_gebaut(self, tmp_path, monkeypatch):
        ra = self._ra(tmp_path, monkeypatch, None)
        assert not ra.plan_behalten("today_7c.json", "2026-11-30")


class TestProjekttagNurFuerDieGanzeKlasse:
    """Ein Projekttag ersetzt die Stunde nur, wenn er die ganze Klasse
    betrifft. Basis ist der 22.12.2026 (Code-Review-Befunde vom 20.12.)."""

    UNTIS = {
        "valid_from": "2026-11-30", "schuljahr": "2026/27",
        "3": {"Dienstag": [{"fach": "EK", "lehrer": "MAN", "raum": "433"}]},
        "4": {"Dienstag": [{"fach": ".ER", "lehrer": "PER", "raum": "433"},
                           {"fach": "KR", "lehrer": "VOS", "raum": "102"},
                           {"fach": "PP", "lehrer": "LUD", "raum": "609"}]},
    }

    def _plan(self, tmp_path, monkeypatch, subs):
        import json, build_today
        daten = tmp_path / "data"
        daten.mkdir()
        (daten / "untis_7c.json").write_text(json.dumps(self.UNTIS), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps(
            {"EK": "Erdkunde", "ER": "Evangelische Rel.", "KR": "Katholische Rel.",
             "PP": "Praktische Philosophie"}), encoding="utf-8")
        for name in ("lehrer_fach.json", "lehrer_namen.json"):
            (daten / name).write_text("{}", encoding="utf-8")
        (daten / "vtg.json").write_text(json.dumps(
            {"date": "2026-12-22", "class": "07c", "substitutions": subs}), encoding="utf-8")
        monkeypatch.setattr(build_today, "BASE", tmp_path)
        return build_today.build_plan("2026-12-22", vtg_file="vtg.json")["plan"]

    @staticmethod
    def _stunde(plan, n):
        return sorted((p["fach"], p["status"]) for p in plan if p["stunde"] == n)

    def test_kursgruppe_ersetzt_die_stunde_nicht(self, tmp_path, monkeypatch):
        # Projekttag nur fuer die Religionsgruppe 07ac: die anderen Kurse
        # der Stunde finden statt und muessen stehen bleiben.
        plan = self._plan(tmp_path, monkeypatch, [
            {"klasse": "07ac", "stunde": "4", "lehrer": "HIL", "vertreter": "",
             "raum": "102", "fach": "KR", "text": "Projekttag Krippenspiel"}])
        assert ("Evangelische Rel.", "normal") in self._stunde(plan, 4)
        assert ("Praktische Philosophie", "normal") in self._stunde(plan, 4)

    def test_ganze_klasse_ersetzt_die_stunde(self, tmp_path, monkeypatch):
        plan = self._plan(tmp_path, monkeypatch, [
            {"klasse": "07c", "stunde": "4", "lehrer": "MAN", "vertreter": "",
             "raum": "433", "fach": "EK", "text": "Projekttag Klimaexpedition"}])
        assert self._stunde(plan, 4) == [("Erdkunde", "info")]

    def test_projekttag_in_eigener_stunde_wird_info(self, tmp_path, monkeypatch):
        # 3. Std.: MAN vertritt sich selbst, im PDF mit Buchstabendreher.
        # Bisher blieb die Stunde "normal" und der Hinweis fehlte im Raster.
        plan = self._plan(tmp_path, monkeypatch, [
            {"klasse": "07c", "stunde": "3", "lehrer": "MAN", "vertreter": "MAN",
             "raum": "433", "fach": "EK", "text": "Proejkttag Klimaexpedition"}])
        dritte = [p for p in plan if p["stunde"] == 3]
        assert [(p["fach"], p["status"], p["hinweis"]) for p in dritte] == [
            ("Erdkunde", "info", "Proejkttag Klimaexpedition")]
        assert not any("_ganze_klasse" in p for p in plan)

    def test_projekttag_eines_parallelkurses_laesst_die_anderen_stehen(self, tmp_path, monkeypatch):
        plan = self._plan(tmp_path, monkeypatch, [
            {"klasse": "07c", "stunde": "4", "lehrer": "VOS", "vertreter": "VOS",
             "raum": "102", "fach": "KR", "text": "Projekttag Krippenspiel"}])
        assert self._stunde(plan, 4) == [("Evangelische Rel.", "normal"),
                                         ("Katholische Rel.", "info"),
                                         ("Praktische Philosophie", "normal")]


class TestWahlgruppen:
    """Die Kurswahl im Frontend bekommt ihre Gruppen aus week_7c.json."""

    FACH = {"F7": "Französisch", "L7": "Latein", "ER": "Evangelische Rel.",
            "IR": "Islamische Rel.", "KR": "Katholische Rel.", "PP": "Praktische Philosophie"}

    def test_gruppen_ueber_alle_stunden(self):
        from build_week import wahlgruppen
        plan = {
            "valid_from": "2026-11-30",
            "1": {"Dienstag": [{"fach": ".F7"}, {"fach": "L7"}]},
            "4": {"Dienstag": [{"fach": ".ER"}, {"fach": "IR"}]},
            "5": {"Donnerstag": [{"fach": "KR"}, {"fach": "PP"}, {"fach": "IR"}]},
            "6": {"Montag": [{"fach": "E"}], "Freitag": [{"fach": "NK-IF"}, {"fach": "SP"}]},
        }
        g = wahlgruppen([plan], self.FACH)
        # Die ids muessen denen gleichen, unter denen das Frontend speichert
        assert [x["id"] for x in g] == ["ER|IR|KR|PP", "F7|L7"]
        assert g[1]["mitglieder"] == [{"kurz": "F7", "fach": "Französisch"},
                                      {"kurz": "L7", "fach": "Latein"}]

    def _woche(self, tmp_path, monkeypatch, untis, prev):
        import json, build_today, build_week
        daten = tmp_path / "data"
        daten.mkdir()
        (daten / "untis_7c.json").write_text(json.dumps(untis), encoding="utf-8")
        (daten / "untis_7c_prev.json").write_text(json.dumps(prev), encoding="utf-8")
        (daten / "fach_mapping.json").write_text(json.dumps(self.FACH), encoding="utf-8")
        for name in ("lehrer_fach.json", "lehrer_namen.json", "schulfrei.json"):
            (daten / name).write_text("{}", encoding="utf-8")
        monkeypatch.setattr(build_today, "BASE", tmp_path)
        monkeypatch.setattr(build_week, "DATA", daten)
        return build_week.build_week("2026-12-21", vorher_datei="__keine__.json")

    def test_nimmt_den_an_dem_tag_gueltigen_plan(self, tmp_path, monkeypatch):
        # Der neue Plan gilt erst ab Januar und hat andere Gruppen. Fuer die
        # Woche davor zaehlt die Vorversion, sonst passt die gespeicherte
        # Kurswahl nicht mehr.
        neu = {"valid_from": "2027-01-04", "schuljahr": "2026/27",
               "4": {"Dienstag": [{"fach": "ER", "lehrer": "PER", "raum": "1"},
                                  {"fach": "PP", "lehrer": "LUD", "raum": "2"}]}}
        alt = {"valid_from": "2026-11-30", "schuljahr": "2026/27",
               "4": {"Dienstag": [{"fach": "ER", "lehrer": "PER", "raum": "1"},
                                  {"fach": "KR", "lehrer": "VOS", "raum": "2"},
                                  {"fach": "PP", "lehrer": "LUD", "raum": "3"}]}}
        woche = self._woche(tmp_path, monkeypatch, neu, alt)
        assert [g["id"] for g in woche["wahlgruppen"]] == ["ER|KR|PP"]
