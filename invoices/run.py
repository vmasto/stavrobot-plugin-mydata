#!/usr/bin/env -S uv run
# /// script
# dependencies = []
# ///

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mydata_client as md  # noqa: E402

KNOWN = {"direction", "date_from", "date_to", "counterpart_vat", "invoice_type", "limit"}
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def main(params: dict) -> dict:
    md.check_params(params, KNOWN)
    direction = md.parse_choice(params.get("direction"), "direction", md.DIRECTIONS, "issued")
    date_from, date_to = md.date_range(params)
    counterpart_vat = md.parse_vat(params.get("counterpart_vat"))
    invoice_type = md.parse_invoice_type(params.get("invoice_type"))
    if invoice_type and direction != "received" and md.direction_of(direction, invoice_type) != direction:
        right = md.direction_of(direction, invoice_type)
        raise md.ToolError(f"Type {invoice_type} documents are listed with direction {right}, not {direction}.")
    limit = params.get("limit", DEFAULT_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise md.ToolError(f"limit must be a whole number from 1 to {MAX_LIMIT}.")

    query = {
        "mark": "0",
        "dateFrom": md.api_date(date_from),
        "dateTo": md.api_date(date_to),
        "invType": invoice_type,
    }
    invoices, _, complete = md.fetch_invoices(direction, query, with_lines=False)

    # The other party: the client for issued invoices, the supplier otherwise.
    own_side, other_side = ("issuer", "counterpart") if direction == "issued" else ("counterpart", "issuer")
    rows = []
    for invoice in invoices:
        if md.direction_of(direction, invoice.get("type")) != direction:
            continue
        invoice.pop(own_side, None)
        party = invoice.pop(other_side, None)
        if party:
            invoice["client" if direction == "issued" else "supplier"] = party
        party_vat = (party or {}).get("vat")
        if counterpart_vat and party_vat != counterpart_vat:
            continue
        if invoice_type and invoice.get("type") != invoice_type:
            continue
        issue_date = invoice.get("issue_date") or ""
        if issue_date and not (date_from.isoformat() <= issue_date <= date_to.isoformat()):
            continue
        rows.append(invoice)

    rows.sort(key=lambda r: (r.get("issue_date") or "", int(r.get("mark") or 0)), reverse=True)

    totals: dict = {}
    cancelled = 0
    for row in rows:
        if row.get("cancelled"):
            cancelled += 1
            continue
        md.add_totals(totals, row.get("currency") or "EUR", row, md.sign(row.get("type")))

    result = {
        "direction": direction,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "count": len(rows),
        "cancelled_count": cancelled,
        "totals": totals,
        "totals_note": "Totals leave out cancelled invoices and subtract credit notes.",
        "invoices": rows[:limit],
    }
    if len(rows) > limit:
        result["truncated"] = f"Showing the newest {limit} of {len(rows)}. Raise limit or narrow the dates."
    if not complete:
        result["incomplete"] = "myDATA had more pages than fit in one call. Use a shorter date range."
    return result


if __name__ == "__main__":
    md.run(main)
