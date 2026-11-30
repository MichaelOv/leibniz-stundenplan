import csv
from datetime import date, datetime
from zoneinfo import ZoneInfo

from archiv_pdfs import plandaten, speichern

JETZT = datetime(2026, 11, 30, 9, 0, 5, tzinfo=ZoneInfo("Europe/Berlin"))


class TestPlandaten:
    def test_montag_ganze_woche(self):
        assert plandaten(date(2026, 11, 30)) == [
            "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]

    def test_wochenende_wird_uebersprungen(self):
        # Sonntagabend laedt die Schule den Montagsplan hoch
        assert plandaten(date(2026, 11, 29), 2) == ["2026-11-30", "2026-12-01"]


class TestSpeichern:
    def test_neue_version_mit_index(self, tmp_path):
        datei = speichern(tmp_path, "2026-11-30", b"%PDF-a", JETZT,
                          "2026-11-30T08:59:00+01:00", True)
        assert datei.read_bytes() == b"%PDF-a"
        assert datei.parent.name == "2026-11-30"
        zeilen = list(csv.DictReader(open(tmp_path / "index.csv", encoding="utf-8")))
        assert len(zeilen) == 1
        assert zeilen[0]["pdf_stand"] == "2026-11-30T08:59:00+01:00"
        assert zeilen[0]["datum_ok"] == "1"

    def test_gleicher_inhalt_nur_einmal(self, tmp_path):
        assert speichern(tmp_path, "2026-11-30", b"%PDF-a", JETZT, None, True)
        assert speichern(tmp_path, "2026-11-30", b"%PDF-a", JETZT, None, True) is None
        assert len(list((tmp_path / "2026-11-30").glob("*.pdf"))) == 1

    def test_jede_aenderung_wird_behalten(self, tmp_path):
        speichern(tmp_path, "2026-11-30", b"%PDF-a", JETZT, None, True)
        speichern(tmp_path, "2026-11-30", b"%PDF-b", JETZT.replace(minute=5), None, False)
        assert len(list((tmp_path / "2026-11-30").glob("*.pdf"))) == 2
        zeilen = list(csv.DictReader(open(tmp_path / "index.csv", encoding="utf-8")))
        assert [z["datum_ok"] for z in zeilen] == ["1", "0"]   # auch das kaputte PDF

    def test_kopie_eines_anderen_tages_wird_nicht_doppelt_abgelegt(self, tmp_path):
        # Realfall 30.11.: fuer 03.12. lieferte iServ das PDF vom 30.11.
        speichern(tmp_path, "2026-11-30", b"%PDF-mo", JETZT, None, True)
        assert speichern(tmp_path, "2026-12-03", b"%PDF-mo", JETZT, None, False) is None
        assert not (tmp_path / "2026-12-03").exists()

    def test_unbekanntes_pdf_mit_falschem_datum_wird_behalten(self, tmp_path):
        assert speichern(tmp_path, "2026-11-30", b"%PDF-x", JETZT, None, False)
