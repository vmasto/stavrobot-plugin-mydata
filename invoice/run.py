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
    # The Request*Docs methods return marks greater than `mark` and at most `maxMark`.
    query = {"mark": str(mark - 1), "maxMark": str(mark)}
    invoices, _, _ = md.fetch_invoices(direction, query, with_lines=True)
    invoice = next((i for i in invoices if i.get("mark") == str(mark)), None)
    if invoice:
        invoice["direction"] = md.direction_of(direction, invoice.get("type"))
    return invoice


def main(params: dict) -> dict:
    md.check_params(params, KNOWN)
    mark = md.parse_mark(params.get("mark"))
    if mark < 1:
        raise md.ToolError("mark must be the invoice's ΜΑΡΚ, digits only.")
    if params.get("direction"):
        direction = md.parse_choice(params["direction"], "direction", md.DIRECTIONS, "issued")
        # issued and recorded are one myDATA call: what this account transmitted.
        searches = ["received" if direction == "received" else "issued"]
    else:
        searches = ["issued", "received"]
    for direction in searches:
        invoice = find(direction, mark)
        if invoice:
            return invoice
    where = "transmitted by this account or issued to it" if len(searches) == 2 else (
        "issued to this account" if searches == ["received"] else "transmitted by this account"
    )
    raise md.ToolError(f"No document with ΜΑΡΚ {mark} {where}.")


if __name__ == "__main__":
    md.run(main)
