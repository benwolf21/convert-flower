# Should this import go ahead?

A shop needs one contact per order. The export has three rows, just like the order list. Before approving it, check **which orders survived**.

| Order | Account | Matching contacts | Export rows |
| --- | --- | --- | --- |
| A | 001 | North | 1 |
| B | 002 | East and West | 2 |
| C | 003 | None | 0 |

**Hold the import.** Confirm which contact belongs to B and obtain a verified contact for C. Picking the first match could send the order to the wrong location.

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

The [SQLite join](../convert_flower/data.py) compares exact text. Leading zeros and spaces matter. Empty keys never match. Counts measure coverage only. A correctly formatted but incorrect account ID can still match, so check the assignments against the source records.

Run `python -m pytest -q tests/test_join_reconciliation.py` for left, right, inner and full joins, including repeated keys on both sides and empty tables.
