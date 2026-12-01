#!/usr/bin/env -S uv run
# /// script
# dependencies = []
# ///

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mydata_client as md  # noqa: E402

KNOWN = {"mark", "direction"}


def find(direction: str, mark: int) -> dict | None:
    # RequestDocs returns marks greater than `mark` and at most `maxMark`.
    query = {"mark": str(mark - 1), "maxMark": str(mark)}
    invoices, _, _ = md.fetch_invoices(direction, query, with_lines=True)
    return next((i for i in invoices if i.get("mark") == str(mark)), None)


def main(params: dict) -> dict:
    md.check_params(params, KNOWN)
    mark = md.parse_mark(params.get("mark"))
    if mark < 1:
        raise md.ToolError("mark must be the invoice's ΜΑΡΚ, digits only.")
    if params.get("direction"):
        directions = [md.parse_choice(params["direction"], "direction", ("issued", "received"), "issued")]
    else:
        directions = ["issued", "received"]
    for direction in directions:
        invoice = find(direction, mark)
        if invoice:
            invoice["direction"] = direction
            return invoice
    raise md.ToolError(f"No invoice with ΜΑΡΚ {mark} among the {' or '.join(directions)} invoices of this account.")


if __name__ == "__main__":
    md.run(main)
