import pytest
import requests

from recallrx.adapters.ad_salut import PDF_ROOT, Notice, PdfHostUnavailable, SalutAndorraAdapter, parse_notice
from recallrx.build import build_dataset, merge_records, write_country
from recallrx.report import render_build_summary


def test_pdf_host_outage_preserves_previous_country_export(monkeypatch, tmp_path):
    notice = Notice("ARS/2026/19832", "2026-12-21", "Magnesia", PDF_ROOT + "m.pdf")
    adapter = SalutAndorraAdapter(None, request_delay_seconds=0)
    monkeypatch.setattr(adapter, "discover", lambda: [notice])

    class Http:
        def get_bytes(self, url):
            raise requests.exceptions.SSLError("certificate verification failed")

    class Other:
        country = "FR"

        def build(self):
            return [], {"source": "fr_ansm"}

    adapter.http = Http()
    monkeypatch.setattr("recallrx.build.create_adapter",
                        lambda source, **kwargs: adapter if source == "ad_salut" else Other())
    sources = ["fr_ansm", "ad_salut"]
    with pytest.raises(PdfHostUnavailable, match="SSLError"):
        build_dataset(tmp_path, sources)

    record = parse_notice(notice, "ARS/2026/19832\nLot A019 CAD: 06/2027", notice.url)
    write_country(tmp_path, "ad", [record], [])
    root = tmp_path / "countries/ad"
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*.json")}
    metadata = build_dataset(tmp_path, sources)
    assert metadata["sources_updated"] == ["fr_ansm"]
    assert "SSLError" in render_build_summary(tmp_path)
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*.json")}
    with pytest.raises(PdfHostUnavailable):
        build_dataset(tmp_path, sources, mode="full")
    with pytest.raises(PdfHostUnavailable):
        build_dataset(tmp_path, ["ad_salut"])
    monkeypatch.setattr(adapter.http, "get_bytes", lambda url: b"<html></html>")
    with pytest.raises(ValueError, match="No readable"):
        build_dataset(tmp_path, sources)


def test_escaped_pdf_links_and_incremental_updates(monkeypatch):
    notices = [
        Notice("ARS/2026/19832", "2026-12-21", "Magnesia", PDF_ROOT + "MAGNESIA%20CINFA.pdf"),
        Notice("ARS/2026/19807", "2026-12-03", "Vacunes", PDF_ROOT + "AL%C2%B7LERGIA.pdf"),
        Notice("ARS/2026/19754", "2026-11-01", "Afiveg", PDF_ROOT + "AFIVEG%20I%20MYNZEPLI.pdf"),
    ]
    documents = {
        notices[0].url: b"%PDF ARS/2026/19832\nLot A019 CAD: 06/2027",
        notices[1].url: b"%PDF ARS/2026/19807\nLot 00027161/k CAD: 11/2027",
        notices[2].url: b"%PDF ARS/2026/19754\nCIP: 3400930323632",
    }

    class Http:
        def get_bytes(self, url):
            value = documents[url]
            if isinstance(value, Exception):
                raise value
            return value

    adapter = SalutAndorraAdapter(Http(), request_delay_seconds=0)
    monkeypatch.setattr(adapter, "discover", lambda: notices)
    monkeypatch.setattr("recallrx.adapters.ad_salut.pdf_text", bytes.decode)
    records, _ = adapter.build()
    assert records[0].lots == ["A019"]
    assert records[1].lots == ["00027161/k"]
    assert records[2].product_codes[0].value == "3400930323632"

    url = notices[0].url
    documents[url] = requests.Timeout()
    failed, _ = adapter.build()
    assert failed[0].warnings == ["listing_only", "pdf_fetch_failed"]
    retained = merge_records(records, failed)
    retained = merge_records(retained, failed)
    assert retained[0].lots == ["A019"]
    assert retained[0].warnings == ["previous_pdf_details"]
    failed[0].raw["title"] = "Corrected listing"
    assert not merge_records(retained, failed)[0].lots

    response = requests.Response()
    response.status_code = 404
    documents[url] = requests.HTTPError(response=response)
    missing, _ = adapter.build()
    assert merge_records(retained, missing)[0].warnings == ["listing_only"]

    documents[url] = b"%PDF ARS/2026/19832\nLot A027 CAD: 06/2027"
    corrected, _ = adapter.build()
    updated = merge_records(retained, corrected)[0]
    assert updated.lots == ["A027"]
    assert not updated.warnings


def test_sugammadex_multiple_presentations():
    notice = Notice("ARS/2024/18882", "2024-10-02", "Retirada lots sugammadex", PDF_ROOT + "s.pdf")
    record = parse_notice(notice, """2/ octubre /2024 ARS/2024/18882
Producte i lot SUGAMMADEX ORION
CN: 762458
• 23201V, CAD: 31/05/2026
• 23202V, CAD: 30/06/2026
SUGAMMADEX SALA
CN: 607630
• 23202V, CAD: 30/06/2026
• 23204A, CAD: 31/10/2026
Laboratori LABORATORIO REIG JOFRÉ, S.A.
Observacions Resultats fora d’especificacions.
Antecedents AEMPS""", notice.url)
    assert record.id == "AD_SALUT_ARS_2024_18882"
    assert [code.value for code in record.product_codes] == ["762458", "607630"]
    assert record.lots == ["23201V", "23202V", "23204A"]
    assert record.medicine == notice.title
    assert "multiple_presentations" in record.warnings


def test_unreadable_or_wrong_document_keeps_listing_only():
    notice = Notice("ARS/2022/17847", "2022-06-01", "Retirada lot losartan", PDF_ROOT + "l.pdf")
    scan = parse_notice(notice, "", notice.url)
    assert scan.source_url == notice.url
    assert scan.warnings == ["listing_only"]
    wrong = parse_notice(notice, "ARS/2022/17848\nLot ABC123 CAD: 06/2024", notice.url)
    assert wrong.lots == []
    assert wrong.pdf_url is None
    assert "reference_mismatch" in wrong.warnings
    assert parse_notice(notice, "Medicament veterinari", notice.url) is None
    assert parse_notice(notice, "ALERTES DE PRODUCTES SANITARIS", notice.url) is None


def test_daily_and_full_collection(monkeypatch):
    class Http:
        def get_text(self, url):
            assert "tipus=MEDICAMENTS+-+Retirada" in url
            ref = "19840" if "_pagi_pg=1" in url else "19807"
            row = f"""<tr><td><img src="med_ret.jpg"></td><td>03/12/2026</td>
              <td>ARS/2026/{ref}</td><td><a href="{PDF_ROOT}{ref}_AL·LERGIA.pdf">Retirada lots</a></td></tr>"""
            return f'<table class="table-striped"><tbody>{row}{row}</tbody></table><a href="?_pagi_pg=2#1">2</a>'

        def get_bytes(self, url):
            assert "AL%B7LERGIA" in url
            if "19840" in url:
                return b"%PDF ARS/2026/19840\nCIP : 34009 302 917 9 5\nLot M009, CAD: 06/2027"
            return b"%PDF ARS/2026/19807\nLot 00027161/k, CAD: 11/2027"

    monkeypatch.setattr("recallrx.adapters.ad_salut.pdf_text", bytes.decode)
    adapter = SalutAndorraAdapter(Http(), request_delay_seconds=0)
    daily, _ = adapter.build()
    assert len(daily) == 1
    assert daily[0].product_codes[0].value == "3400930291795"
    adapter.mode = "full"
    records, report = adapter.build()
    assert report["accepted"] == 2
    assert records[1].lots == ["00027161/k"]
    monkeypatch.setattr(adapter.http, "get_text", lambda url: "<html></html>")
    with pytest.raises(ValueError, match="listing"):
        adapter.build()
