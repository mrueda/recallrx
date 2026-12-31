from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import requests
from bs4 import BeautifulSoup

from recallrx.http import HttpClient
from recallrx.models import ProductCode, RecallRecord
from recallrx.text import clean_text, fold, unique


LIST_URL = "https://webapps.govern.ad/alertes/alertes.php"
PDF_ROOT = "https://www.salut.ad/xmls/alertes/pdf/"
WITHDRAWAL = "MEDICAMENTS - Retirada"


class PdfHostUnavailable(RuntimeError):
    """Every PDF request failed before a document could be checked."""


@dataclass(frozen=True)
class Notice:
    reference: str
    date: str
    title: str
    url: str


def pdf_text(content: bytes) -> str:
    import pdfplumber

    with pdfplumber.open(BytesIO(content)) as pdf:
        return "\n".join(page.extract_text() for page in pdf.pages)


def parse_notice(notice: Notice, text: str, pdf_url: str | None) -> RecallRecord | None:
    description = fold(notice.title + " " + text)
    if "veterinar" in description or "alertes de productes sanitaris" in description:
        return None

    warnings = []
    reference = re.search(r"ARS/\d{4}/\d+", text)
    if reference and reference[0] != notice.reference:
        warnings.append("reference_mismatch")
        if reference[0].split("/")[-1] != notice.reference.split("/")[-1]:
            text = ""
            pdf_url = None
    if not reference:
        text = ""
    if not text:
        warnings.append("listing_only")

    def field(pattern: str) -> str | None:
        match = re.search(pattern, text, re.M | re.S | re.I)
        return clean_text(match[1]) if match else None

    name = field(r"^Productes?\s+(.+?)\n(?:CN\b|CIP\b|DCI\b|Laboratori|Lots?\b|Observacions)")
    # A combined notice can list different lots for several medicines.
    if not name or len(name) > 250 or re.match(r"i lots?\b", name, re.I) or "CAD:" in name:
        name = notice.title
    codes = []
    for system, number in re.findall(r"\b(CN|CIP)[ :]+([0-9][0-9 ]*)", text):
        value = number.replace(" ", "")
        code = ProductCode(system, value)
        if len(value) == {"CN": 6, "CIP": 13}[system] and code not in codes:
            codes.append(code)

    if len(codes) > 1:
        name = notice.title
        warnings.append("multiple_presentations")

    # Require an expiry marker so strengths, registration numbers and dates
    # in the surrounding text cannot become lot matches.
    pairs = re.findall(
        r"\b([A-Z0-9][A-Z0-9-]{2,19}(?:/[a-zA-Z])?)[ ]*(?:\([^\n)]*\))?[ ,;–-]*"
        r"(?i:cad\.?|data de caducitat|exp)[: ]+((?:\d{1,2}/)?\d{1,2}/\d{4})\b",
        text,
    )
    lots = unique([lot for lot, _ in pairs])
    if text and not lots:
        warnings.append("missing_lot")
    source = LIST_URL + "?" + urlencode({
        "tipus": WITHDRAWAL, "titol": "", "data1": notice.date, "data2": notice.date, "_pagi_pg": 1,
    }) + "#" + notice.reference
    return RecallRecord(
        id="AD_SALUT_" + notice.reference.replace("/", "_"),
        local_id=notice.reference, country="AD", authority="SALUT",
        date=notice.date, publication_date=notice.date, recall_class=None,
        product_type="medicine", medicine=name,
        manufacturer=field(r"^Laboratori[s]? +([^\n]+)"),
        product_codes=codes, lots=lots, expiry_dates=unique([date for _, date in pairs]),
        reason=field(r"^Observacions\s+(.+?)\n(?:Antecedents|CONDUCTA)"),
        source_url=pdf_url or source, pdf_url=pdf_url,
        confidence=0.9 if not warnings else 0.6, warnings=warnings,
        raw={"title": notice.title, "document_reference": reference[0] if reference else None},
    )


@dataclass
class SalutAndorraAdapter:
    http: HttpClient
    start_year: int = 2020
    mode: str = "incremental"
    country: str = "AD"
    authority: str = "SALUT"
    request_delay_seconds: float = 0.3

    def discover(self) -> list[Notice]:
        notices = {}
        page = 1
        while True:
            params = {"tipus": WITHDRAWAL, "titol": "", "data1": f"{self.start_year}-01-01",
                      "data2": datetime.now().date().isoformat(), "_pagi_pg": page}
            html = self.http.get_text(LIST_URL + "?" + urlencode(params))
            soup = BeautifulSoup(html, "html.parser")
            rows = soup.select(".table-striped tbody tr")
            if not rows or any(not row.select_one("img[src$='med_ret.jpg']") for row in rows):
                raise ValueError(f"Unexpected Andorra medicine listing on page {page}")
            before = len(notices)
            for row in rows:
                _, day, ref, link = row.find_all("td")
                reference = clean_text(ref.text)
                url = link.a["href"]
                if not re.fullmatch(r"ARS/\d{4}/\d+", reference) or not url.startswith(PDF_ROOT):
                    raise ValueError(f"Invalid Andorra notice: {reference}")
                date = datetime.strptime(day.text.strip(), "%d/%m/%Y").date().isoformat()
                # Prefer the matching filename when the archive repeats a reference.
                filename = url.rsplit("/", 1)[-1].partition(".")[2]
                if reference not in notices or reference.replace("/", "") in filename:
                    notices[reference] = Notice(reference, date, clean_text(link.text), url)
            if len(notices) == before:
                raise ValueError("Andorra archive pagination repeated a page")
            if self.mode == "incremental" or not any(
                str(page + 1) in parse_qs(urlsplit(a["href"]).query).get("_pagi_pg", [])
                for a in soup.select("a[href*='_pagi_pg']")
            ):
                return list(notices.values())
            page += 1
            time.sleep(self.request_delay_seconds)

    def build(self) -> tuple[list[RecallRecord], dict]:
        notices = self.discover()
        records, rejected = [], []
        failures = []
        for notice in notices:
            time.sleep(self.request_delay_seconds)
            # Preserve existing escapes (%20, %C2%B7) and encode raw legacy filenames.
            filename = notice.url[len(PDF_ROOT):]
            filename = re.sub(r"%(?![0-9a-fA-F]{2})", "%25", filename)
            try:
                url = PDF_ROOT + quote(filename, safe="/%", encoding="latin-1")
            except UnicodeEncodeError:
                url = PDF_ROOT + quote(filename, safe="/%")
            temporary_failure = False
            try:
                content = self.http.get_bytes(url)
            except (requests.Timeout, requests.exceptions.RetryError, requests.ConnectionError) as exc:
                failures.append(type(exc).__name__)
                temporary_failure = True
                content = b""
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                temporary_failure = status in {408, 429, 500, 502, 503, 504}
                if not temporary_failure and status != 404:
                    raise
                if temporary_failure:
                    failures.append(f"HTTP {status}")
                content = b""
            text = pdf_text(content) if content.startswith(b"%PDF") else ""
            record = parse_notice(notice, text, url if content.startswith(b"%PDF") else None)
            if record:
                if temporary_failure:
                    record.raw["failed_pdf_url"] = url
                    record.warnings.append("pdf_fetch_failed")
                records.append(record)
            else:
                rejected.append({"url": url, "title": notice.title, "reason": "not_human_medicine"})
        if notices and len(failures) == len(notices):
            raise PdfHostUnavailable(
                f"All {len(notices)} Andorra PDF downloads failed: {', '.join(sorted(set(failures)))}"
            )
        if not any("listing_only" not in record.warnings for record in records):
            raise ValueError("No readable Andorra withdrawal notices")
        return records, {
            "source": "ad_salut", "candidates": len(notices), "accepted": len(records),
            "rejected": rejected, "warnings": [r.local_id for r in records if r.warnings],
        }
