#!/usr/bin/env -S uv run
# /// script
# dependencies = []
# ///

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mydata_client as md  # noqa: E402

KNOWN = {"kind", "date_from", "date_to", "counterpart_vat", "invoice_type", "group_by"}
AMOUNTS = ("net", "vat", "withheld", "gross")
FIELDS = {"net": "netValue", "vat": "vatAmount", "withheld": "withheldAmount", "gross": "grossValue"}
MAX_GROUPS = 200


def parse_rows(pages) -> list[dict]:
    rows = []
    for root in pages:
        for element in root.iter():
            if md.child(element, "issueDate") is None or md.child(element, "count") is None:
                continue
            row = {
                "issue_date": md.child_text(element, "issueDate"),
                "counterpart_vat": md.child_text(element, "counterVatNumber"),
                "type": md.child_text(element, "invType"),
                "count": int(md.child_text(element, "count") or 0),
            }
            for key, field in FIELDS.items():
                row[key] = md.number(md.child_text(element, field)) or 0.0
            rows.append(row)
    return rows


def group_key(row: dict, group_by: str) -> str:
    if group_by == "month":
        return (row["issue_date"] or "")[:7]
    if group_by == "counterpart":
        return row["counterpart_vat"] or "(none: retail or no VAT number)"
    return row["type"] or ""


def main(params: dict) -> dict:
    md.check_params(params, KNOWN)
    kind = md.parse_choice(params.get("kind"), "kind", ("income", "expenses"), "income")
    group_by = md.parse_choice(params.get("group_by"), "group_by", ("month", "counterpart", "type"), "month")
    date_from, date_to = md.date_range(params)
    counterpart_vat = md.parse_vat(params.get("counterpart_vat"))
    invoice_type = md.parse_invoice_type(params.get("invoice_type"))

    query = {
        "dateFrom": md.api_date(date_from),
        "dateTo": md.api_date(date_to),
        "counterVatNumber": counterpart_vat,
        "invType": invoice_type,
    }
    pages, complete = md.get_paged(md.BOOK_METHODS[kind], query)
    rows = parse_rows(pages)

    totals = {key: 0.0 for key in AMOUNTS}
    totals["count"] = 0
    groups: dict[str, dict] = {}
    for row in rows:
        group = groups.setdefault(group_key(row, group_by), {key: 0.0 for key in AMOUNTS} | {"count": 0})
        for bucket in (totals, group):
            for key in AMOUNTS:
                bucket[key] = round(bucket[key] + row[key], 2)
            bucket["count"] += row["count"]

    ordered = sorted(groups.items(), key=lambda item: item[0], reverse=(group_by == "month"))
    if group_by == "counterpart":
        ordered = sorted(groups.items(), key=lambda item: item[1]["gross"], reverse=True)
    result = {
        "kind": kind,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "totals": totals,
        "group_by": group_by,
        "groups": [
            {group_by: key, **({"type_name": md.INVOICE_TYPES.get(key)} if group_by == "type" else {}), **values}
            for key, values in ordered[:MAX_GROUPS]
        ],
    }
    if len(ordered) > MAX_GROUPS:
        result["truncated"] = f"Showing {MAX_GROUPS} of {len(ordered)} groups."
    if not complete:
        result["incomplete"] = "myDATA had more pages than fit in one call. Use a shorter date range."
    return result


if __name__ == "__main__":
    md.run(main)
