# Spain (AEMPS) Collector

## Current Official List

The collector now reads the structured `normalizedData` array embedded in
AEMPS's official pharmaceutical recall list. This includes notices that are
absent from the older WordPress posts endpoint. Incremental builds select the
current year's notices and retain previously collected history.

The product field `raw.products[].cn` holds the registration number (NR).
Only `lots[].nationalCodePresentation` supplies the Código Nacional (CN)
used in search. For example, R_12/2026 has NR 115990001 and CN 707966.
If no presentation code is available, the record carries a `missing_cn` warning.

Each record links to its own official document. Product names, CN codes, lots,
expiry dates, recall class, and withdrawal instructions come from the list.
Dates are interpreted in the Europe/Madrid time zone. Missing or malformed
list data stops the build, preventing publication of a fresh update timestamp
after a source failure.

Regression fixtures include the official R_40/2026 through R_43/2026 notices.
The WordPress discovery and HTML parser below remain as legacy utilities;
they are no longer the production build's source.

## Legacy WordPress Collector

The Spain collector first asks the public AEMPS search service for pages that
might be medicine recalls. These possible matches are called candidates. It
then opens each candidate and rejects pages that are not relevant.

The search endpoint is:

```text
https://www.aemps.gob.es/wp-json/aemps-search/v1/search
```

## Finding Candidates

The collector uses several Spanish search phrases, including `Nº alerta`,
`Retirada medicamento lote`, and `defecto calidad medicamento`. Full builds add
the year to these searches and move through every result page with `page=N`.

Search results can include unrelated material. The collector removes obvious
veterinary, cosmetic, product-safety, and general news pages before and after
reading the detail page.

An accepted human-medicine alert normally has an identifier such as:

```text
R_21/2026
```

Veterinary identifiers such as `VDC` are rejected.

## Reading a Notice

AEMPS detail pages normally provide labeled fields such as:

- `Nº alerta`
- `Fecha`
- `Producto`
- `Marca comercial y presentación`
- `Lote`
- `Laboratorio titular`
- `Clasificación de los defectos`
- `Descripción del defecto`

HTML is the first choice because it is faster to download and easier to parse.
If required fields are missing and AEMPS links a PDF, the collector can inspect
that PDF with `pdfplumber`. The PDF is stored only in temporary space and is not
committed to the repository.

## Maintenance Risk

AEMPS can change page templates, labels, and search behavior. When a real page
introduces a new format, add a small fixture that reproduces it and update the
adapter test before broadening the parser.
