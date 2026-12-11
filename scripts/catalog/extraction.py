"""Extraction: pull structured fields out of messy, unstructured text."""

from scripts.catalog import Case, ProblemSpec

INVOICE_EXTRACTOR = ProblemSpec(
    slug="invoice-extractor",
    title="Invoice Extractor",
    category="extraction",
    difficulty="medium",
    skills=("dates", "currency", "multilingual"),
    statement="""\
Extract `vendor`, `date` (ISO 8601), `total` (number) and `currency` (ISO 4217)
from messy invoice text. Return a JSON object with exactly those four keys.
""",
    gates=[
        {
            "type": "json_schema",
            "schema": {"type": "object", "required": ["vendor", "date", "total", "currency"]},
        },
        {"type": "json_fields", "fields": ["date", "currency"]},
        {"type": "numeric_tolerance", "field": "total", "abs_tol": 0.01},
    ],
    cases=[
        Case(
            {
                "text": "INVOICE #1182 from Northwind Traders, dated 3 March 2026. Amount due: $1,240.50"
            },
            {
                "vendor": "Northwind Traders",
                "date": "2026-03-03",
                "total": 1240.5,
                "currency": "USD",
            },
            sample=True,
        ),
        Case(
            {"text": "Rechnung - Müller GmbH - 12.01.2026 - Gesamt 89,90 EUR"},
            {"vendor": "Müller GmbH", "date": "2026-01-12", "total": 89.9, "currency": "EUR"},
            sample=True,
        ),
        Case(
            {"text": "bill from tata consultancy dt 2026-02-28 total INR 45,000"},
            {"vendor": "Tata Consultancy", "date": "2026-02-28", "total": 45000, "currency": "INR"},
            sample=True,
        ),
        Case(
            {"text": "Contoso Ltd | Inv 77 | 15/04/2026 | GBP 312.00 incl. VAT"},
            {"vendor": "Contoso Ltd", "date": "2026-04-15", "total": 312.0, "currency": "GBP"},
        ),
        Case(
            {"text": "Payment request: Initech, May 1st 2026, total due 7.5k USD"},
            {"vendor": "Initech", "date": "2026-05-01", "total": 7500, "currency": "USD"},
        ),
        Case(
            {"text": "¥98,000 — Sakura Shoji K.K. — 2026年6月10日"},
            {
                "vendor": "Sakura Shoji K.K.",
                "date": "2026-06-10",
                "total": 98000,
                "currency": "JPY",
            },
        ),
        Case(
            {
                "text": "Umbrella Corp invoice. Subtotal 100 CAD, tax 13 CAD, TOTAL 113 CAD. Date: 2026-07-07"
            },
            {"vendor": "Umbrella Corp", "date": "2026-07-07", "total": 113, "currency": "CAD"},
        ),
        Case(
            {
                "text": "From: Hooli <billing@hooli.example> Sent 2026-08-19. Your total is AUD 64.20"
            },
            {"vendor": "Hooli", "date": "2026-08-19", "total": 64.2, "currency": "AUD"},
        ),
    ],
)

CONTACT_CARD = ProblemSpec(
    slug="contact-card",
    title="Contact Card",
    category="extraction",
    difficulty="easy",
    skills=("entities", "phone-numbers"),
    statement="""\
Turn an email signature into a contact card. Return a JSON object with exactly these
keys:

- `name`: the person's name, without honorifics such as Dr., Mr. or Ms.
- `email`: the email address, as written.
- `phone`: the phone number in E.164 form (`+` then digits only), or `null` when the
  signature has none. A number without a country code belongs to the country the
  signature names; when it names none, it is a US number. Drop a leading trunk `0`.
""",
    gates=[
        {
            "type": "json_schema",
            "schema": {"type": "object", "required": ["name", "email", "phone"]},
        },
        {"type": "json_fields", "fields": ["name"]},
        {"type": "json_fields", "fields": ["email"]},
        {"type": "json_fields", "fields": ["phone"]},
    ],
    cases=[
        Case(
            {
                "text": "Best,\nPriya Raman\nSenior Engineer, Fabrikam\npriya.raman@fabrikam.example | +1 (415) 555-0132"
            },
            {
                "name": "Priya Raman",
                "email": "priya.raman@fabrikam.example",
                "phone": "+14155550132",
            },
            sample=True,
        ),
        Case(
            {
                "text": "--\nJonas Weber | Vertrieb\nTel. +49 30 1234567\njonas.weber@contoso.example"
            },
            {
                "name": "Jonas Weber",
                "email": "jonas.weber@contoso.example",
                "phone": "+49301234567",
            },
            sample=True,
        ),
        Case(
            {"text": "Regards,\nDr. Elena García\nelena.garcia@hospital.example"},
            {"name": "Elena García", "email": "elena.garcia@hospital.example", "phone": None},
            sample=True,
        ),
        Case(
            {
                "text": "Thanks!\nAmit (he/him)\nCall me: 098765 43210 (India)\namit@northwind.example"
            },
            {"name": "Amit", "email": "amit@northwind.example", "phone": "+919876543210"},
        ),
        Case(
            {
                "text": "Sam O'Neil — Head of Ops — sam.oneil@initech.example — mobile: +44 7700 900123"
            },
            {"name": "Sam O'Neil", "email": "sam.oneil@initech.example", "phone": "+447700900123"},
        ),
        Case(
            {"text": "Mei Tanaka\nTokyo office: +81-3-1234-5678\nEmail: mei.tanaka@sakura.example"},
            {"name": "Mei Tanaka", "email": "mei.tanaka@sakura.example", "phone": "+81312345678"},
        ),
        Case(
            {"text": "Cheers, Lucas\nlucas@startup.example\n(555) 010-2299 · Austin, TX"},
            {"name": "Lucas", "email": "lucas@startup.example", "phone": "+15550102299"},
        ),
        Case(
            {"text": "Ms. Fatima Al-Sayed\nfatima.alsayed@gulf.example\nNo phone, please email."},
            {"name": "Fatima Al-Sayed", "email": "fatima.alsayed@gulf.example", "phone": None},
        ),
    ],
)

PROBLEMS = [INVOICE_EXTRACTOR, CONTACT_CARD]
