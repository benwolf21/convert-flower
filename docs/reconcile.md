# Should this import go ahead?

A shop needs one contact per order. The export has three rows, just like the order list. Before approving it, check **which orders survived**.

| Order | Account | Matching contacts | Export rows |
| --- | --- | --- | --- |
| A | 001 | North | 1 |
| B | 002 | East and West | 2 |
| C | 003 | None | 0 |

**Hold the import.** Confirm which contact belongs to B and obtain a verified contact for C. Picking the first match could send the order to the wrong location.

## When two blank account numbers look like a match

An order and a contact both have two spaces in the account column. An earlier version of the basic check reported a match. The recipient check flagged a missing account. The difference could attach an unrelated contact to the order.

| Account on order | Account on contact | Result |
| --- | --- | --- |
| Two spaces | Two spaces | Missing account. Hold the order. |
| One tab | One tab | Missing account. Hold the order. |
| `" 01"` | `"01"` | Different IDs. Confirm whether the space belongs there. |
| `"01"` | `"01"` | Matching ID. Check the intended recipient separately. |

Both checks and all four export modes now treat whitespace-only IDs as missing. Repeating a blank ID never creates extra pairs, even with duplicate expansion enabled. When a join keeps an unmatched row, its original account text stays intact.

Run `python -m pytest -q tests/test_assignment_check.py tests/test_join_reconciliation.py` to check the reports and exported cells.

## Catch a swap that passes the count check

A support team has already confirmed the intended recipient for each ticket. During migration, East and West trade account numbers. Both still have exactly one match.

With the current repository version of Convert Flower, run this example in a new empty directory.

```sh
printf 'ticket,account,expected\nA,001,North\nB,002,East\nC,003,West\n' > tickets.csv
printf 'account,contact\n001,North\n003,East\n002,West\n' > contacts.csv
convert-flower check-join tickets.csv contacts.csv --key account
convert-flower check-join tickets.csv contacts.csv --key account --expected-column expected --actual-column contact
```

| Check | Status | What to do |
| --- | --- | --- |
| Account only | `completed` · 3 unique matches | Verify the recipient before sending anything. |
| Account and recipient | `review` · 1 verified, 2 mismatched | Hold records 2 and 3. Confirm the assignments with the customer. |
| After correcting East to 002 and West to 003 | `completed` · 3 verified | Test the corrected batch and confirm delivery with the receiving team. |

The expected column must come from an independent record. Copying the destination into both columns would hide the error. For real imports, use stable recipient IDs when names are shared. The check covers source records, so unused contacts in the lookup do not block it.

- Each source record must have one lookup row. Zero matches count as missing. Multiple matches count as ambiguous, even if the contacts agree.
- A blank or whitespace-only key counts as missing. For a unique match to pass the recipient check, both comparison values must be nonblank and exactly equal. Case, leading zeros, accents and surrounding spaces matter.
- `unique_match = verified + mismatched`. A mismatch includes a blank value. Example lists contain at most five one-based data record numbers per category. A quoted multiline record counts once.
- A nonempty, fully verified batch exits 0. Review findings or an empty source return `review` and exit 1. Invalid columns or malformed input return `problem` and exit 1. No joined file is written.

[Run the interactive exercise](https://benwolf21.github.io/imports/) · [Inspect the tests](../tests/test_assignment_check.py)

## Check the files before exporting

With Convert Flower installed, run the following in a new empty directory. These commands create two fictional inputs.

```sh
printf 'account,order\n001,A\n002,B\n003,C\n' > orders.csv
printf 'account,contact\n001,North\n002,East\n002,West\n' > contacts.csv
convert-flower check-join orders.csv contacts.csv --key account
```

Expect `review` and exit code 1. The report flags record 2 as ambiguous and record 3 as missing. Change the last contact from `002,West` to `003,West` in this example and repeat. Expect `completed` and exit code 0.

- Use `--other-key code` if the lookup column is named `code`. A `.tsv` file uses tabs.
- The check requires a nonempty source and exactly one matching lookup row for every source record. Multiple orders can share one contact. Unused contacts do not block this check.
- The report lists up to five record numbers per problem, starting at 1 after the header. Blank lines are skipped and quoted multiline fields count as one record. The check uses temporary copies and saves no export.
- An invalid file or missing column returns `problem` and exit code 1. A successful check cannot establish whether an assignment is correct.

## Reproduce the mismatch

Run this Python example from the repository root in the project environment. It uses the Python data module and fictional CSV files in a temporary directory. The example explicitly allows duplicate keys to demonstrate the failure. By default, the converter refuses repeated nonempty keys.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from convert_flower import data

with TemporaryDirectory() as folder:
    orders = Path(folder) / 'orders.csv'
    contacts = Path(folder) / 'contacts.csv'
    orders.write_text('account,order\n001,A\n002,B\n003,C\n', encoding='utf-8')
    contacts.write_text('account,contact\n001,North\n002,East\n002,West\n', encoding='utf-8')
    result = data.run(dict(action='join_tables', path=str(orders), other=str(contacts),
                           key='account', join='inner', expand_duplicates=True))
    print(result['summary'])
    print(Path(result['output']).read_text(encoding='utf-8'))
```

Expect three matched pairs, **one unmatched left row** and zero unmatched right rows. The exported order column reads A, B, B. A left join would retain C with an empty contact, producing four rows. The unmatched counts stay the same.

## Verify the correction

For this exercise, assume the shop confirms East belongs to 002 and West belongs to 003. Change `002,West` to `003,West`, remove `, expand_duplicates=True` and run again. The export still has three rows. This time the order column reads A, B, C and both unmatched counts are zero.

The [SQLite join](../convert_flower/data.py) compares exact text. Leading zeros and spaces matter. Empty and whitespace-only keys never match. Counts measure coverage only. A correctly formatted but incorrect account ID can still match, so check the assignments against the source records.

Run `python -m pytest -q tests/test_join_reconciliation.py` for left, right, inner and full joins, including repeated keys on both sides and empty tables.
