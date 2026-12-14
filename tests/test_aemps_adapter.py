import json
from pathlib import Path

import pytest

from recallrx.adapters.es_aemps import AempsSpainAdapter
from recallrx.build import write_country


class DummyHttp:
    def get_json(self, url, params=None):
        return []

    def get_text(self, url):
        return ""

    def get_bytes(self, url):
        return b""


def fixture(name):
    return Path("tests/fixtures").joinpath(name).read_text(encoding="utf-8")


def test_presentation_cn_is_separate_from_registration_number(tmp_path):
    detail = Path("data/countries/es/recalls/ES_AEMPS_R_12_2026.json")
    notice = json.loads(detail.read_text(encoding="utf-8"))["raw"]
    adapter = AempsSpainAdapter(http=DummyHttp(), mode="full", start_year=2026)
    records = adapter.parse_official_list("const normalizedData = " + json.dumps([notice]))
    write_country(tmp_path, "es", records, [])
    base = tmp_path / "countries/es"
    [summary] = json.loads((base / "recalls-summary.json").read_text())
    assert summary["product_codes"] == [{"system": "CN", "value": "707966"}]
    assert json.loads((base / "by-code/cn-707966.json").read_text()) == ["ES_AEMPS_R_12_2026"]
    assert not (base / "by-code/cn-115990001.json").exists()
    assert records[0].raw["products"][0]["cn"] == "115990001"

    del notice["products"][0]["lots"][0]["nationalCodePresentation"]
    [record] = adapter.parse_official_list("const normalizedData = " + json.dumps([notice]))
    assert record.product_codes == []
    assert "missing_cn" in record.warnings


def test_official_list_covers_december_gap():
    adapter = AempsSpainAdapter(http=DummyHttp(), mode="full", start_year=2026)
    records = adapter.parse_official_list("<script>const normalizedData = " + fixture("aemps_official_list.json") + ";</script>")
    assert {r.local_id for r in records} == {f"R_{n}/2026" for n in range(40, 44)}
    assert len({r.source_url for r in records}) == 4
    by_id = {r.local_id: r for r in records}
    assert "958588" in by_id["R_40/2026"].lots
    assert by_id["R_41/2026"].lots == ["Todas las unidades elaboradas"]
    assert by_id["R_43/2026"].recall_class == "1"
    assert by_id["R_43/2026"].date == "2026-12-03"


@pytest.mark.parametrize("html", ["", "const normalizedData = [];", "const normalizedData = broken;"])
def test_official_list_failure_stops_build(html):
    class ListHttp(DummyHttp):
        def get_text(self, url):
            return html
    with pytest.raises(ValueError):
        AempsSpainAdapter(http=ListHttp()).build()


def test_parse_human_medicine_recall():
    adapter = AempsSpainAdapter(http=DummyHttp())

    record = adapter.parse_html(
        fixture("aemps_recall.html"),
        "https://www.aemps.gob.es/informa/oculotect-50-mg-ml-colirio-en-solucion/",
    )

    assert record is not None
    assert record.id == "ES_AEMPS_R_21_2026"
    assert record.local_id == "R_21/2026"
    assert record.date == "2026-06-03"
    assert record.publication_date == "2026-06-04"
    assert record.product_codes[0].system == "CN"
    assert record.product_codes[0].value == "755215"
    assert record.lots == ["ABC123", "ABC124"]
    assert record.recall_class == "2"
    assert record.pdf_url.endswith("R21_2026.pdf")


def test_rejects_veterinary_alerts():
    adapter = AempsSpainAdapter(http=DummyHttp())

    record = adapter.parse_html(
        fixture("aemps_veterinary.html"),
        "https://www.aemps.gob.es/informa/nicilan/",
    )

    assert record is None


def test_discovery_queries_include_broad_recall_terms():
    adapter = AempsSpainAdapter(http=DummyHttp())

    queries = adapter.discovery_queries()

    assert "Retirada medicamento lote" in queries
    assert "defecto calidad medicamento" in queries
    assert any(query.startswith("Nº alerta medicamento ") for query in queries)


def test_wp_post_discovery_finds_human_medicine_recalls():
    class PostHttp(DummyHttp):
        def get_json(self, url, params=None):
            if params["page"] == 1:
                return [
                    {
                        "id": 1,
                        "date": "2026-06-04T08:35:50",
                        "link": "https://www.aemps.gob.es/informa/oculotect/",
                        "title": {"rendered": "OCULOTECT"},
                        "excerpt": {"rendered": "<p>Nº alerta: R_21/2026 Producto: Medicamento</p>"},
                        "content": {"rendered": "<p>Medicamento de uso humano</p>"},
                    },
                    {
                        "id": 2,
                        "date": "2026-06-03T08:35:50",
                        "link": "https://www.aemps.gob.es/informa/veterinario/",
                        "title": {"rendered": "Veterinario"},
                        "excerpt": {"rendered": "<p>Nº alerta: R_01/2026 Producto: Medicamento veterinario</p>"},
                        "content": {"rendered": ""},
                    },
                ]
            return []

    adapter = AempsSpainAdapter(http=PostHttp(), request_delay_seconds=0)

    candidates = adapter.discover()

    assert [candidate.url for candidate in candidates] == ["https://www.aemps.gob.es/informa/oculotect/"]
