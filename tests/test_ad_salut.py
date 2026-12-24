import pytest

from recallrx.adapters.ad_salut import PDF_ROOT, Notice, SalutAndorraAdapter, parse_notice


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
