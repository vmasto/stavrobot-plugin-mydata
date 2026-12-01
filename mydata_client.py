"""Shared code for the mydata plugin: read-only calls to AADE's myDATA REST API.

Spec: "myDATA API Documentation v2.0.2 official erp" (aade.gr, September 2026).
Only the GET methods RequestTransmittedDocs, RequestDocs, RequestMyIncome and
RequestMyExpenses are used. Nothing here can submit, change or cancel an invoice.
"""

import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PLUGIN_ROOT / "config.json"
BASE_URL = "https://mydatapi.aade.gr/myDATA"
# The plugin-runner kills a tool after 30 seconds. Each request gets 15, and paging stops
# starting new requests after 20 seconds in total.
REQUEST_TIMEOUT = 15
TIME_BUDGET = 20
MAX_PAGES = 25
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_ERROR_TEXT = 300

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MARK_RE = re.compile(r"^\d{1,20}$")
VAT_RE = re.compile(r"^[A-Za-z0-9]{2,20}$")
INVOICE_TYPE_RE = re.compile(r"^\d{1,2}\.\d{1,2}$")

# Table 8.1 of the spec.
INVOICE_TYPES = {
    "1.1": "Τιμολόγιο Πώλησης",
    "1.2": "Τιμολόγιο Πώλησης / Ενδοκοινοτικές Παραδόσεις",
    "1.3": "Τιμολόγιο Πώλησης / Παραδόσεις Τρίτων Χωρών",
    "1.4": "Τιμολόγιο Πώλησης / Πώληση για Λογαριασμό Τρίτων",
    "1.5": "Τιμολόγιο Πώλησης / Εκκαθάριση Πωλήσεων Τρίτων - Αμοιβή από Πωλήσεις Τρίτων",
    "1.6": "Τιμολόγιο Πώλησης / Συμπληρωματικό Παραστατικό",
    "2.1": "Τιμολόγιο Παροχής Υπηρεσιών",
    "2.2": "Τιμολόγιο Παροχής / Ενδοκοινοτική Παροχή Υπηρεσιών",
    "2.3": "Τιμολόγιο Παροχής / Παροχή Υπηρεσιών σε λήπτη Τρίτης Χώρας",
    "2.4": "Τιμολόγιο Παροχής / Συμπληρωματικό Παραστατικό",
    "3.1": "Τίτλος Κτήσης (μη υπόχρεος Εκδότης)",
    "3.2": "Τίτλος Κτήσης (άρνηση έκδοσης από υπόχρεο Εκδότη)",
    "5.1": "Πιστωτικό Τιμολόγιο / Συσχετιζόμενο",
    "5.2": "Πιστωτικό Τιμολόγιο / Μη Συσχετιζόμενο",
    "6.1": "Στοιχείο Αυτοπαράδοσης",
    "6.2": "Στοιχείο Ιδιοχρησιμοποίησης",
    "7.1": "Συμβόλαιο - Έσοδο",
    "8.1": "Ενοίκια - Έσοδο",
    "8.2": "Τέλος ανθεκτικότητας κλιματικής κρίσης",
    "8.4": "Απόδειξη Είσπραξης POS",
    "8.5": "Απόδειξη Επιστροφής POS",
    "8.6": "Δελτίο Παραγγελίας Εστίασης",
    "9.1": "Δελτίο Αποστολής Συσχετιζόμενο",
    "9.2": "Συγκεντρωτικό Δελτίο Αποστολής",
    "9.3": "Δελτίο Αποστολής",
    "10.1": "Δελτίο Ποσοτικής Παραλαβής Συσχετιζόμενο",
    "10.2": "Δελτίο Ποσοτικής Παραλαβής Μη Συσχετιζόμενο",
    "11.1": "ΑΛΠ (Απόδειξη Λιανικής Πώλησης)",
    "11.2": "ΑΠΥ (Απόδειξη Παροχής Υπηρεσιών)",
    "11.3": "Απλοποιημένο Τιμολόγιο",
    "11.4": "Πιστωτικό Στοιχείο Λιανικής",
    "11.5": "Απόδειξη Λιανικής Πώλησης για Λογαριασμό Τρίτων",
    "13.1": "Έξοδα - Αγορές Λιανικών Συναλλαγών ημεδαπής / αλλοδαπής",
    "13.2": "Παροχή Λιανικών Συναλλαγών ημεδαπής / αλλοδαπής",
    "13.3": "Κοινόχρηστα",
    "13.4": "Συνδρομές",
    "13.30": "Παραστατικά Οντότητας ως Αναγράφονται από την ίδια (Δυναμικό)",
    "13.31": "Πιστωτικό Στοιχείο Λιανικής ημεδαπής / αλλοδαπής",
    "14.1": "Τιμολόγιο / Ενδοκοινοτικές Αποκτήσεις",
    "14.2": "Τιμολόγιο / Αποκτήσεις Τρίτων Χωρών",
    "14.3": "Τιμολόγιο / Ενδοκοινοτική Λήψη Υπηρεσιών",
    "14.4": "Τιμολόγιο / Λήψη Υπηρεσιών Τρίτων Χωρών",
    "14.5": "ΕΦΚΑ και λοιποί Ασφαλιστικοί Οργανισμοί",
    "14.30": "Παραστατικά Οντότητας ως Αναγράφονται από την ίδια (Δυναμικό)",
    "14.31": "Πιστωτικό ημεδαπής / αλλοδαπής",
    "15.1": "Συμβόλαιο - Έξοδο",
    "16.1": "Ενοίκιο Έξοδο",
    "17.1": "Μισθοδοσία",
    "17.2": "Αποσβέσεις",
    "17.3": "Λοιπές Εγγραφές Τακτοποίησης Εσόδων - Λογιστική Βάση",
    "17.4": "Λοιπές Εγγραφές Τακτοποίησης Εσόδων - Φορολογική Βάση",
    "17.5": "Λοιπές Εγγραφές Τακτοποίησης Εξόδων - Λογιστική Βάση",
    "17.6": "Λοιπές Εγγραφές Τακτοποίησης Εξόδων - Φορολογική Βάση",
}
# Credit documents count negative in totals.
CREDIT_TYPES = {"5.1", "5.2", "11.4", "13.31", "14.31", "8.5"}

# Table 8.12.
PAYMENT_METHODS = {
    "1": "Επαγ. Λογαριασμός Πληρωμών Ημεδαπής",
    "2": "Επαγ. Λογαριασμός Πληρωμών Αλλοδαπής",
    "3": "Μετρητά",
    "4": "Επιταγή",
    "5": "Επί Πιστώσει",
    "6": "Web Banking",
    "7": "POS / e-POS",
    "8": "Άμεσες Πληρωμές IRIS",
}

# Table 8.2.
VAT_CATEGORIES = {
    "1": "24%",
    "2": "13%",
    "3": "6%",
    "4": "17%",
    "5": "9%",
    "6": "4%",
    "7": "0% (άνευ ΦΠΑ)",
    "8": "εγγραφές χωρίς ΦΠΑ",
    "9": "3%",
    "10": "4%",
}

# issued and recorded both come from what this account transmitted; recorded are the
# receiver-side documents (types 13.x to 17.x) the owner books for their own expenses.
DOC_METHODS = {"issued": "RequestTransmittedDocs", "recorded": "RequestTransmittedDocs", "received": "RequestDocs"}
DIRECTIONS = ("issued", "received", "recorded")
RECEIVER_TYPE_PREFIXES = ("13.", "14.", "15.", "16.", "17.")


def is_receiver_type(invoice_type: str | None) -> bool:
    """Types the receiver transmits for its own expenses (spec table 8.1, B1/B2 and entity records)."""
    return bool(invoice_type) and invoice_type.startswith(RECEIVER_TYPE_PREFIXES)


def direction_of(method_direction: str, invoice_type: str | None) -> str:
    if method_direction == "received":
        return "received"
    return "recorded" if is_receiver_type(invoice_type) else "issued"
BOOK_METHODS = {"income": "RequestMyIncome", "expenses": "RequestMyExpenses"}


class ToolError(Exception):
    """An error whose message is shown to the agent."""


def run(main) -> None:
    """Read the parameters from stdin, call main, and print its result as JSON."""
    try:
        params = json.load(sys.stdin)
        if not isinstance(params, dict):
            raise ToolError("Parameters must be a JSON object.")
        json.dump(main(params), sys.stdout, ensure_ascii=False)
    except ToolError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)


def check_params(params: dict, known: set) -> None:
    unknown = set(params) - known
    if unknown:
        raise ToolError(f"Unknown parameters: {', '.join(sorted(unknown))}")


# --- Parameter parsing ---------------------------------------------------------------


def parse_date(value, name: str) -> dt.date | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ToolError(f"{name} must be a date written YYYY-MM-DD.")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{name} is not a real date: {value}.") from None


def date_range(params: dict, today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """date_from and date_to, defaulting to 1 January of the current year and today."""
    today = today or dt.date.today()
    date_from = parse_date(params.get("date_from"), "date_from")
    date_to = parse_date(params.get("date_to"), "date_to")
    if date_from is None:
        date_from = dt.date((date_to or today).year, 1, 1)
    if date_to is None:
        date_to = max(today, date_from)
    if date_from > date_to:
        raise ToolError("date_from is after date_to.")
    return date_from, date_to


def parse_choice(value, name: str, choices, default: str) -> str:
    if value is None or value == "":
        return default
    if value not in choices:
        raise ToolError(f"{name} must be one of: {', '.join(choices)}.")
    return value


def parse_vat(value, name: str = "counterpart_vat") -> str | None:
    if value is None or value == "":
        return None
    value = str(value).strip().upper()
    if value.startswith(("EL", "GR")):
        value = value[2:]
    if not VAT_RE.match(value):
        raise ToolError(f"{name} must be a VAT number (ΑΦΜ), letters and digits only.")
    return value


def parse_invoice_type(value) -> str | None:
    if value is None or value == "":
        return None
    value = str(value).strip()
    if not INVOICE_TYPE_RE.match(value):
        raise ToolError("invoice_type must be a myDATA type code such as 2.1 or 11.2.")
    return value


def parse_mark(value) -> int:
    value = str(value if value is not None else "").strip()
    if not MARK_RE.match(value):
        raise ToolError("mark must be the invoice's ΜΑΡΚ, digits only.")
    return int(value)


def api_date(day: dt.date) -> str:
    return day.strftime("%d/%m/%Y")


# --- HTTP ----------------------------------------------------------------------------


def load_config() -> tuple[str, str, str | None]:
    """user_id, subscription_key and the optional entity_vat."""
    try:
        config = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        config = {}
    user_id = str(config.get("user_id") or "").strip()
    key = str(config.get("subscription_key") or "").strip()
    if not user_id or not key:
        raise ToolError(
            "The mydata plugin is not set up: set user_id and subscription_key on /settings/plugins. "
            "Both come from the myDATA REST API registration at https://www1.aade.gr/saadeapps2/bookkeeper-web."
        )
    entity_vat = parse_vat(config.get("entity_vat"), "entity_vat")
    return user_id, key, entity_vat


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The subscription key is sent only to mydatapi.aade.gr, never to a redirect target."""

    def redirect_request(self, *_args, **_kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _error_messages(root: ET.Element) -> list[str]:
    messages = []
    for error in iter_local(root, "error"):
        code = child_text(error, "code")
        message = child_text(error, "message")
        if message:
            messages.append(f"{message} (code {code})" if code else message)
    return messages


def get_xml(method: str, query: dict) -> ET.Element:
    """GET one myDATA method and return the parsed XML root. Raises ToolError."""
    user_id, key, entity_vat = load_config()
    query = {k: v for k, v in query.items() if v is not None}
    if entity_vat:
        # Accountants and company representatives read another ΑΦΜ's books this way.
        query["entityVatNumber"] = entity_vat
    url = f"{BASE_URL}/{method}?{urllib.parse.urlencode(query)}"
    # No Accept header: with "Accept: application/xml" myDATA wraps its XML as escaped text
    # inside a Microsoft <string> element.
    headers = {"aade-user-id": user_id, "Ocp-Apim-Subscription-Key": key}
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _opener.open(request, timeout=REQUEST_TIMEOUT) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        text = error.read(4000).decode("utf-8", "replace")
        if error.code in (401, 403):
            raise ToolError(
                "myDATA refused the credentials. Check user_id (the myDATA REST API username, not the "
                "TAXISnet one) and subscription_key on /settings/plugins."
            ) from None
        if error.code == 429:
            # The body is JSON such as {"message": "Rate limit is exceeded. Try again in 192 seconds."}.
            wait = re.search(r"Try again in (\d+) seconds", text)
            after = f"{wait.group(1)} seconds" if wait else "a few minutes"
            raise ToolError(
                f"myDATA is rate limiting this account. Try again in {after}, and avoid repeating calls."
            ) from None
        detail = text
        try:
            detail = "; ".join(_error_messages(ET.fromstring(text))) or text
        except ET.ParseError:
            pass
        raise ToolError(f"myDATA answered {error.code}: {detail.strip()[:MAX_ERROR_TEXT]}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise ToolError(f"myDATA did not answer ({str(reason)[:150]}). Try again later.") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise ToolError("myDATA's answer is too large. Use a shorter date range.")
    try:
        root = ET.fromstring(body)
        if local(root.tag) == "string" and root.text and root.text.lstrip().startswith("<"):
            root = ET.fromstring(root.text.strip().encode())
    except ET.ParseError:
        raise ToolError(f"myDATA answered with something that is not XML: {body[:200]!r}") from None
    if local(root.tag) == "ResponseDoc":
        messages = _error_messages(root)
        if messages:
            raise ToolError("myDATA refused the request: " + "; ".join(messages)[:MAX_ERROR_TEXT])
    return root


def get_paged(method: str, query: dict) -> tuple[list[ET.Element], bool]:
    """Follow nextPartitionKey/nextRowKey. Returns (pages, complete)."""
    started = time.monotonic()
    pages = []
    query = dict(query)
    while True:
        root = get_xml(method, query)
        pages.append(root)
        token = find_local(root, "continuationToken")
        if token is None:
            return pages, True
        partition, row = child_text(token, "nextPartitionKey"), child_text(token, "nextRowKey")
        if not partition or not row:
            return pages, True
        if len(pages) >= MAX_PAGES or time.monotonic() - started > TIME_BUDGET:
            return pages, False
        query["nextPartitionKey"], query["nextRowKey"] = partition, row


# --- XML helpers (namespace-agnostic: myDATA mixes several namespaces) ------------------


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def iter_local(element: ET.Element, name: str):
    return (e for e in element.iter() if local(e.tag) == name)


def find_local(element: ET.Element, name: str) -> ET.Element | None:
    return next(iter_local(element, name), None)


def child(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    return next((e for e in element if local(e.tag) == name), None)


def children(element: ET.Element | None, name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [e for e in element if local(e.tag) == name]


def child_text(element: ET.Element | None, name: str) -> str | None:
    found = child(element, name)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def number(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def drop_empty(data: dict) -> dict:
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


# --- Invoices ------------------------------------------------------------------------


def _party(element: ET.Element | None) -> dict | None:
    if element is None:
        return None
    address = child(element, "address")
    address_text = None
    if address is not None:
        parts = [
            " ".join(p for p in (child_text(address, "street"), child_text(address, "number")) if p),
            " ".join(p for p in (child_text(address, "postalCode"), child_text(address, "city")) if p),
        ]
        address_text = ", ".join(p for p in parts if p) or None
    return drop_empty(
        {
            "vat": child_text(element, "vatNumber"),
            "country": child_text(element, "country"),
            "name": child_text(element, "name"),
            "address": address_text,
            "branch": child_text(element, "branch") if child_text(element, "branch") not in ("0", None) else None,
        }
    )


def line_text(row: ET.Element) -> str | None:
    """A line's description. Issuers fill itemDescr or the free-text lineComments, or neither."""
    parts = [child_text(row, "itemDescr"), child_text(row, "lineComments")]
    return " / ".join(dict.fromkeys(p for p in parts if p)) or None


def parse_invoice(element: ET.Element, with_lines: bool) -> dict:
    header = child(element, "invoiceHeader")
    summary = child(element, "invoiceSummary")
    invoice_type = child_text(header, "invoiceType")
    descriptions = [line_text(row) for row in children(element, "invoiceDetails")]
    descriptions = [d for d in descriptions if d]
    data = {
        "mark": child_text(element, "mark"),
        "issue_date": child_text(header, "issueDate"),
        "type": invoice_type,
        "type_name": INVOICE_TYPES.get(invoice_type or ""),
        "series": child_text(header, "series"),
        "number": child_text(header, "aa"),
        "issuer": _party(child(element, "issuer")),
        "counterpart": _party(child(element, "counterpart")),
        "currency": child_text(header, "currency") or "EUR",
        "net": number(child_text(summary, "totalNetValue")),
        "vat": number(child_text(summary, "totalVatAmount")),
        "withheld": number(child_text(summary, "totalWithheldAmount")),
        "other_taxes": number(child_text(summary, "totalOtherTaxesAmount")),
        "stamp_duty": number(child_text(summary, "totalStampDutyAmount")),
        "fees": number(child_text(summary, "totalFeesAmount")),
        "deductions": number(child_text(summary, "totalDeductionsAmount")),
        "gross": number(child_text(summary, "totalGrossValue")),
        "cancelled_by_mark": child_text(element, "cancelledByMark"),
        "correlated_marks": [c.text.strip() for c in children(header, "correlatedInvoices") if c.text],
        "payment_methods": [
            drop_empty(
                {
                    "method": PAYMENT_METHODS.get(child_text(p, "type") or "", child_text(p, "type")),
                    "amount": number(child_text(p, "amount")),
                    "info": child_text(p, "paymentMethodInfo"),
                }
            )
            for p in iter_local(element, "paymentMethodDetails")
        ],
        "qr_url": child_text(element, "qrCodeUrl"),
        "uid": child_text(element, "uid"),
    }
    # Zero-valued minor taxes are noise in a list.
    for key in ("other_taxes", "stamp_duty", "fees", "deductions", "withheld"):
        if data[key] == 0:
            data[key] = None
    if with_lines:
        data["lines"] = [
            drop_empty(
                {
                    "line": child_text(row, "lineNumber"),
                    "description": line_text(row),
                    "quantity": number(child_text(row, "quantity")),
                    "net": number(child_text(row, "netValue")),
                    "vat_rate": VAT_CATEGORIES.get(child_text(row, "vatCategory") or "", child_text(row, "vatCategory")),
                    "vat": number(child_text(row, "vatAmount")),
                    "vat_exemption_code": child_text(row, "vatExemptionCategory"),
                    "withheld": number(child_text(row, "withheldAmount")) or None,
                }
            )
            for row in children(element, "invoiceDetails")
        ]
    else:
        data["description"] = "; ".join(descriptions)[:200] or None
        data.pop("payment_methods")
        data.pop("uid")
    return drop_empty(data)


def parse_docs(pages: list[ET.Element], with_lines: bool) -> tuple[list[dict], dict[str, dict]]:
    """Invoices and a map invoice mark -> cancellation, from RequestDocs-style pages."""
    invoices: dict[str, dict] = {}
    cancellations: dict[str, dict] = {}
    for root in pages:
        for doc in iter_local(root, "invoicesDoc"):
            for element in children(doc, "invoice"):
                invoice = parse_invoice(element, with_lines)
                invoices[invoice.get("mark") or str(len(invoices))] = invoice
        for doc in iter_local(root, "cancelledInvoicesDoc"):
            for element in children(doc, "cancelledInvoice"):
                mark = child_text(element, "invoiceMark")
                if mark:
                    cancellations[mark] = drop_empty(
                        {
                            "cancellation_mark": child_text(element, "cancellationMark"),
                            "cancellation_date": child_text(element, "cancellationDate"),
                        }
                    )
    for mark, cancellation in cancellations.items():
        if mark in invoices:
            invoices[mark]["cancelled"] = True
            invoices[mark].setdefault("cancelled_by_mark", cancellation.get("cancellation_mark"))
            if cancellation.get("cancellation_date"):
                invoices[mark]["cancellation_date"] = cancellation["cancellation_date"]
    for invoice in invoices.values():
        if invoice.get("cancelled_by_mark"):
            invoice["cancelled"] = True
    return list(invoices.values()), cancellations


def fetch_invoices(direction: str, query: dict, with_lines: bool) -> tuple[list[dict], dict, bool]:
    pages, complete = get_paged(DOC_METHODS[direction], query)
    invoices, cancellations = parse_docs(pages, with_lines)
    return invoices, cancellations, complete


def sign(invoice_type: str | None) -> int:
    return -1 if invoice_type in CREDIT_TYPES else 1


def add_totals(totals: dict, currency: str, values: dict, factor: int) -> None:
    bucket = totals.setdefault(currency, {"net": 0.0, "vat": 0.0, "withheld": 0.0, "gross": 0.0})
    for key in bucket:
        bucket[key] = round(bucket[key] + factor * (values.get(key) or 0.0), 2)
