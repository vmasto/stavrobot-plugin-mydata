"""Tests for the mydata plugin. A local HTTP server stands in for mydatapi.aade.gr.

Run with: python3 -m unittest discover tests
"""

import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import mydata_client as md  # noqa: E402

TOOLS = ["invoices", "invoice", "totals"]
USER, KEY = "albert", "test-key"
NS = 'xmlns="http://www.aade.gr/myDATA/invoice/v1.0" xmlns:icls="https://www.aade.gr/myDATA/incomeClassificaton/v1.0"'


def invoice_xml(mark, date, inv_type, counterpart_vat, net, vat, gross, withheld="0.00", descr=None, cancelled_by=None):
    descr_xml = f"<itemDescr>{descr}</itemDescr>" if descr else ""
    cancelled_xml = f"<cancelledByMark>{cancelled_by}</cancelledByMark>" if cancelled_by else ""
    return f"""
    <invoice>
      <uid>UID{mark}</uid><mark>{mark}</mark>{cancelled_xml}
      <issuer><vatNumber>123456789</vatNumber><country>GR</country><branch>0</branch></issuer>
      <counterpart><vatNumber>{counterpart_vat}</vatNumber><country>GR</country><branch>0</branch></counterpart>
      <invoiceHeader><series>A</series><aa>{mark % 100}</aa><issueDate>{date}</issueDate>
        <invoiceType>{inv_type}</invoiceType><currency>EUR</currency></invoiceHeader>
      <paymentMethods><paymentMethodDetails><type>1</type><amount>{gross}</amount></paymentMethodDetails></paymentMethods>
      <invoiceDetails><lineNumber>1</lineNumber>{descr_xml}<netValue>{net}</netValue><vatCategory>1</vatCategory>
        <vatAmount>{vat}</vatAmount>
        <incomeClassification><icls:classificationType>E3_561_001</icls:classificationType></incomeClassification>
      </invoiceDetails>
      <invoiceSummary><totalNetValue>{net}</totalNetValue><totalVatAmount>{vat}</totalVatAmount>
        <totalWithheldAmount>{withheld}</totalWithheldAmount><totalFeesAmount>0.00</totalFeesAmount>
        <totalStampDutyAmount>0.00</totalStampDutyAmount><totalOtherTaxesAmount>0.00</totalOtherTaxesAmount>
        <totalDeductionsAmount>0.00</totalDeductionsAmount><totalGrossValue>{gross}</totalGrossValue></invoiceSummary>
      <qrCodeUrl>https://mydata.aade.gr/timologio/qrcodeviewer?q={mark}</qrCodeUrl>
    </invoice>"""


PAGE_1 = f"""<?xml version="1.0" encoding="utf-8"?>
<RequestedDoc {NS}>
  <continuationToken><nextPartitionKey>P2</nextPartitionKey><nextRowKey>R2</nextRowKey></continuationToken>
  <invoicesDoc>
    {invoice_xml(400000000000101, "2026-03-02", "2.1", "800000001", "1000.00", "240.00", "1240.00", "200.00", "Web development March")}
    {invoice_xml(400000000000102, "2026-04-01", "2.1", "800000002", "500.00", "120.00", "620.00")}
  </invoicesDoc>
</RequestedDoc>"""

PAGE_2 = f"""<?xml version="1.0" encoding="utf-8"?>
<RequestedDoc {NS}>
  <invoicesDoc>
    {invoice_xml(400000000000103, "2026-05-10", "2.1", "800000001", "300.00", "72.00", "372.00")}
    {invoice_xml(400000000000104, "2026-05-11", "5.2", "800000001", "100.00", "24.00", "124.00")}
    {invoice_xml(400000000000105, "2026-02-01", "2.2", "DE12345678", "2000.00", "0.00", "2000.00")}
    <invoice>
      <mark>400000000000106</mark>
      <issuer><vatNumber>812871812</vatNumber><country>DE</country><branch>0</branch><name>Hetzner Online GmbH</name></issuer>
      <counterpart><vatNumber>123456789</vatNumber><country>GR</country><branch>0</branch></counterpart>
      <invoiceHeader><series>X</series><aa>9</aa><issueDate>2026-05-20</issueDate><invoiceType>14.3</invoiceType>
        <currency>EUR</currency></invoiceHeader>
      <invoiceDetails><lineNumber>1</lineNumber><netValue>19.33</netValue><vatCategory>1</vatCategory><vatAmount>4.64</vatAmount></invoiceDetails>
      <invoiceSummary><totalNetValue>19.33</totalNetValue><totalVatAmount>4.64</totalVatAmount><totalGrossValue>23.97</totalGrossValue></invoiceSummary>
    </invoice>
  </invoicesDoc>
  <cancelledInvoicesDoc>
    <cancelledInvoice><invoiceMark>400000000000105</invoiceMark><cancellationMark>400000000000199</cancellationMark>
      <cancellationDate>2026-02-03</cancellationDate></cancelledInvoice>
  </cancelledInvoicesDoc>
</RequestedDoc>"""

BOOK = f"""<?xml version="1.0" encoding="utf-8"?>
<RequestedBookInfo {NS}>
  <bookInfo><counterVatNumber>800000001</counterVatNumber><issueDate>2026-03-02</issueDate><invType>2.1</invType>
    <netValue>1000</netValue><vatAmount>240</vatAmount><withheldAmount>200</withheldAmount><grossValue>1240</grossValue>
    <count>1</count><minMark>1</minMark><maxMark>1</maxMark></bookInfo>
  <bookInfo><counterVatNumber>800000002</counterVatNumber><issueDate>2026-04-01</issueDate><invType>2.1</invType>
    <netValue>500</netValue><vatAmount>120</vatAmount><grossValue>620</grossValue><count>1</count></bookInfo>
  <bookInfo><counterVatNumber>800000001</counterVatNumber><issueDate>2026-03-20</issueDate><invType>2.1</invType>
    <netValue>300</netValue><vatAmount>72</vatAmount><grossValue>372</grossValue><count>2</count></bookInfo>
</RequestedBookInfo>"""

ERROR_DOC = """<?xml version="1.0" encoding="utf-8"?>
<ResponseDoc xmlns="http://www.aade.gr/myDATA/invoice/v1.0"><response><statusCode>ValidationError</statusCode>
<errors><error><message>Wrong date format</message><code>101</code></error></errors></response></ResponseDoc>"""


class FakeApi(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_):
        pass

    def answer(self, status, body, location=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/xml")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        method = url.path.rsplit("/", 1)[-1]
        FakeApi.requests.append((method, query))
        if self.headers.get("aade-user-id") != USER or self.headers.get("Ocp-Apim-Subscription-Key") != KEY:
            return self.answer(401, '{"statusCode": 401, "message": "Access denied"}')
        if query.get("dateFrom") == "01/01/1999":
            return self.answer(200, ERROR_DOC)
        if query.get("dateFrom") == "03/03/1999":
            return self.answer(429, '{ "statusCode": 429, "message": "Rate limit is exceeded. Try again in 192 seconds." }')
        if query.get("dateFrom") == "02/02/1999":
            return self.answer(302, "", location="http://example.com/")
        if method in ("RequestTransmittedDocs", "RequestDocs"):
            if method == "RequestDocs":
                return self.answer(200, f'<RequestedDoc {NS}></RequestedDoc>')
            if "maxMark" in query:
                wanted = int(query["maxMark"])
                for page in (PAGE_1, PAGE_2):
                    if f"<mark>{wanted}</mark>" in page:
                        return self.answer(200, page)
                return self.answer(200, f'<RequestedDoc {NS}></RequestedDoc>')
            return self.answer(200, PAGE_2 if query.get("nextPartitionKey") == "P2" else PAGE_1)
        if method in ("RequestMyIncome", "RequestMyExpenses"):
            FakeApi.accept = self.headers.get("Accept")
            if query.get("dateFrom") == "04/04/1999":
                wrapped = BOOK.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                return self.answer(200, f'<string xmlns="http://schemas.microsoft.com/2003/10/Serialization/">{wrapped}</string>')
            return self.answer(200, BOOK)
        return self.answer(404, "not found")


def load_tool(name):
    spec = importlib.util.spec_from_file_location(f"{name}_run", ROOT / name / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MydataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.tools = {name: load_tool(name) for name in TOOLS}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeApi.requests = []
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "config.json"
        self.config.write_text(json.dumps({"user_id": USER, "subscription_key": KEY}))
        base = f"http://127.0.0.1:{self.server.server_port}/myDATA"
        self.patches = [mock.patch.object(md, "BASE_URL", base), mock.patch.object(md, "CONFIG_PATH", self.config)]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def call(self, tool, params):
        return self.tools[tool].main(params)

    def run_cli(self, tool, params):
        """Run a tool the way the plugin-runner does: JSON in, JSON out, exit code."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(params))), redirect_stdout(out), redirect_stderr(err):
            try:
                md.run(self.tools[tool].main)
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    # --- invoices ---

    def test_invoices_follows_pages_and_sums(self):
        result = self.call("invoices", {"date_from": "2026-01-01", "date_to": "2026-12-31"})
        self.assertEqual(len(FakeApi.requests), 2)
        method, query = FakeApi.requests[0]
        self.assertEqual(method, "RequestTransmittedDocs")
        self.assertEqual(query["mark"], "0")
        self.assertEqual(query["dateFrom"], "01/01/2026")
        self.assertEqual(query["dateTo"], "31/12/2026")
        self.assertEqual(FakeApi.requests[1][1]["nextRowKey"], "R2")

        self.assertEqual(result["count"], 5)
        self.assertEqual(result["cancelled_count"], 1)
        # 1240 + 620 + 372 - 124 (credit note); the cancelled 2000 is left out.
        self.assertEqual(result["totals"]["EUR"]["gross"], 2108.0)
        self.assertEqual(result["totals"]["EUR"]["net"], 1700.0)
        self.assertEqual(result["totals"]["EUR"]["withheld"], 200.0)
        dates = [i["issue_date"] for i in result["invoices"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

        first_march = next(i for i in result["invoices"] if i["mark"] == "400000000000101")
        self.assertEqual(first_march["client"], {"vat": "800000001", "country": "GR"})
        self.assertNotIn("issuer", first_march)
        self.assertEqual(first_march["description"], "Web development March")
        self.assertEqual(first_march["type_name"], "Τιμολόγιο Παροχής Υπηρεσιών")
        self.assertNotIn("lines", first_march)
        cancelled = next(i for i in result["invoices"] if i["mark"] == "400000000000105")
        self.assertTrue(cancelled["cancelled"])
        self.assertEqual(cancelled["cancelled_by_mark"], "400000000000199")
        self.assertEqual(cancelled["cancellation_date"], "2026-02-03")

    def test_invoices_filters_counterpart_and_type(self):
        result = self.call("invoices", {"date_from": "2026-01-01", "counterpart_vat": "EL800000001", "invoice_type": "2.1"})
        self.assertEqual(sorted(i["mark"] for i in result["invoices"]), ["400000000000101", "400000000000103"])
        self.assertEqual(FakeApi.requests[0][1]["invType"], "2.1")

    def test_invoices_limit_truncates_but_totals_cover_all(self):
        result = self.call("invoices", {"date_from": "2026-01-01", "date_to": "2026-12-31", "limit": 2})
        self.assertEqual(len(result["invoices"]), 2)
        self.assertIn("truncated", result)
        self.assertEqual(result["totals"]["EUR"]["gross"], 2108.0)

    def test_invoices_default_dates(self):
        result = self.call("invoices", {"date_to": "2026-06-30"})
        self.assertEqual(result["date_from"], "2026-01-01")
        self.assertEqual(result["date_to"], "2026-06-30")

    def test_invoices_received_uses_request_docs(self):
        result = self.call("invoices", {"direction": "received", "date_from": "2026-01-01"})
        self.assertEqual(FakeApi.requests[0][0], "RequestDocs")
        self.assertEqual(result["count"], 0)

    def test_issued_leaves_out_recorded_expenses(self):
        result = self.call("invoices", {"date_from": "2026-01-01", "date_to": "2026-12-31"})
        self.assertNotIn("400000000000106", [i["mark"] for i in result["invoices"]])

    def test_recorded_lists_self_booked_expenses_with_supplier(self):
        result = self.call("invoices", {"direction": "recorded", "date_from": "2026-01-01", "date_to": "2026-12-31"})
        self.assertEqual(FakeApi.requests[0][0], "RequestTransmittedDocs")
        self.assertEqual([i["mark"] for i in result["invoices"]], ["400000000000106"])
        self.assertEqual(result["invoices"][0]["supplier"]["name"], "Hetzner Online GmbH")
        self.assertNotIn("client", result["invoices"][0])
        self.assertEqual(result["totals"]["EUR"]["gross"], 23.97)

    def test_type_in_wrong_direction_is_explained(self):
        with self.assertRaises(md.ToolError) as caught:
            self.call("invoices", {"invoice_type": "14.3"})
        self.assertIn("direction recorded", str(caught.exception))
        self.assertEqual(FakeApi.requests, [])

    def test_invoice_labels_recorded_document(self):
        result = self.call("invoice", {"mark": "400000000000106"})
        self.assertEqual(result["direction"], "recorded")
        self.assertEqual(result["issuer"]["name"], "Hetzner Online GmbH")

    def test_invoices_rejects_bad_params(self):
        for params in (
            {"date_from": "1/1/2026"},
            {"date_from": "2026-02-30"},
            {"date_from": "2026-05-01", "date_to": "2026-04-01"},
            {"direction": "sideways"},
            {"limit": 0},
            {"limit": True},
            {"invoice_type": "abc"},
            {"counterpart_vat": "12 34"},
            {"bogus": 1},
        ):
            with self.subTest(params=params), self.assertRaises(md.ToolError):
                self.call("invoices", params)
        self.assertEqual(FakeApi.requests, [])

    # --- invoice ---

    def test_invoice_by_mark_has_lines(self):
        result = self.call("invoice", {"mark": "400000000000101"})
        self.assertEqual(FakeApi.requests[0][1], {"mark": "400000000000100", "maxMark": "400000000000101"})
        self.assertEqual(result["direction"], "issued")
        self.assertEqual(result["issuer"]["vat"], "123456789")
        self.assertEqual(result["lines"][0]["description"], "Web development March")
        self.assertEqual(result["lines"][0]["vat_rate"], "24%")
        self.assertEqual(result["payment_methods"][0]["method"], "Επαγ. Λογαριασμός Πληρωμών Ημεδαπής")
        self.assertTrue(result["qr_url"].startswith("https://mydata.aade.gr/"))

    def test_invoice_not_found_tries_both_directions(self):
        with self.assertRaises(md.ToolError) as caught:
            self.call("invoice", {"mark": "5"})
        self.assertEqual([r[0] for r in FakeApi.requests], ["RequestTransmittedDocs", "RequestDocs"])
        self.assertIn("No document with ΜΑΡΚ 5", str(caught.exception))

    def test_invoice_rejects_bad_mark(self):
        for mark in ("", "abc", "0", None):
            with self.subTest(mark=mark), self.assertRaises(md.ToolError):
                self.call("invoice", {"mark": mark})

    # --- totals ---

    def test_totals_by_month(self):
        result = self.call("totals", {"date_from": "2026-01-01", "date_to": "2026-12-31"})
        method, query = FakeApi.requests[0]
        self.assertEqual(method, "RequestMyIncome")
        self.assertNotIn("counterVatNumber", query)
        self.assertEqual(result["totals"], {"net": 1800.0, "vat": 432.0, "withheld": 200.0, "gross": 2232.0, "count": 4})
        self.assertEqual([g["month"] for g in result["groups"]], ["2026-04", "2026-03"])
        self.assertEqual(result["groups"][1]["gross"], 1612.0)

    def test_totals_sends_no_accept_header(self):
        self.call("totals", {})
        self.assertNotEqual(FakeApi.accept, "application/xml")

    def test_totals_unwraps_string_envelope(self):
        result = self.call("totals", {"date_from": "1999-04-04", "date_to": "1999-04-05"})
        self.assertEqual(result["totals"]["count"], 4)

    def test_totals_by_counterpart_and_expenses(self):
        result = self.call("totals", {"kind": "expenses", "group_by": "counterpart", "counterpart_vat": "800000001"})
        self.assertEqual(FakeApi.requests[0][0], "RequestMyExpenses")
        self.assertEqual(FakeApi.requests[0][1]["counterVatNumber"], "800000001")
        self.assertEqual(result["groups"][0]["counterpart"], "800000001")

    def test_totals_by_type_names_types(self):
        result = self.call("totals", {"group_by": "type"})
        self.assertEqual(result["groups"][0]["type_name"], "Τιμολόγιο Παροχής Υπηρεσιών")

    # --- errors and runtime contract ---

    def test_missing_config(self):
        self.config.write_text("{}")
        with self.assertRaises(md.ToolError) as caught:
            self.call("invoices", {})
        self.assertIn("bookkeeper-web", str(caught.exception))

    def test_entity_vat_is_sent(self):
        self.config.write_text(json.dumps({"user_id": USER, "subscription_key": KEY, "entity_vat": "EL999999999"}))
        self.call("totals", {})
        self.assertEqual(FakeApi.requests[0][1]["entityVatNumber"], "999999999")

    def test_no_entity_vat_by_default(self):
        self.call("totals", {})
        self.assertNotIn("entityVatNumber", FakeApi.requests[0][1])

    def test_wrong_key(self):
        self.config.write_text(json.dumps({"user_id": USER, "subscription_key": "wrong"}))
        with self.assertRaises(md.ToolError) as caught:
            self.call("totals", {})
        self.assertIn("refused the credentials", str(caught.exception))

    def test_error_document_becomes_tool_error(self):
        with self.assertRaises(md.ToolError) as caught:
            self.call("totals", {"date_from": "1999-01-01", "date_to": "1999-01-02"})
        self.assertIn("Wrong date format (code 101)", str(caught.exception))

    def test_rate_limit_says_how_long(self):
        with self.assertRaises(md.ToolError) as caught:
            self.call("totals", {"date_from": "1999-03-03", "date_to": "1999-03-04"})
        self.assertIn("Try again in 192 seconds", str(caught.exception))

    def test_line_comments_are_descriptions(self):
        import xml.etree.ElementTree as ET
        row = ET.fromstring("<invoiceDetails><lineNumber>1</lineNumber><lineComments>Hosting 03/2024</lineComments></invoiceDetails>")
        self.assertEqual(md.line_text(row), "Hosting 03/2024")

    def test_redirect_is_not_followed(self):
        with self.assertRaises(md.ToolError) as caught:
            self.call("totals", {"date_from": "1999-02-02", "date_to": "1999-02-03"})
        self.assertIn("302", str(caught.exception))

    def test_unreachable(self):
        with mock.patch.object(md, "BASE_URL", "http://127.0.0.1:9/myDATA"), self.assertRaises(md.ToolError) as caught:
            self.call("totals", {})
        self.assertIn("did not answer", str(caught.exception))

    def test_cli_success_and_failure(self):
        code, out, err = self.run_cli("invoices", {"date_from": "2026-01-01", "date_to": "2026-12-31"})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["count"], 5)
        self.assertIn("Τιμολόγιο", out)  # Greek is written as text, not \u escapes
        code, out, err = self.run_cli("invoices", {"bogus": 1})
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Unknown parameters: bogus", err)

    def test_manifests_match_tools(self):
        plugin = json.loads((ROOT / "manifest.json").read_text())
        self.assertEqual(plugin["name"], "mydata")
        for name in TOOLS:
            manifest = json.loads((ROOT / name / "manifest.json").read_text())
            self.assertEqual(manifest["name"], name)
            self.assertEqual(set(manifest["parameters"]), self.tools[name].KNOWN)
            for spec in manifest["parameters"].values():
                self.assertIn(spec["type"], {"string", "integer", "number", "boolean"})
            mode = os.stat(ROOT / name / "run.py").st_mode
            self.assertTrue(mode & stat.S_IXUSR, f"{name}/run.py is not executable")


if __name__ == "__main__":
    unittest.main()
