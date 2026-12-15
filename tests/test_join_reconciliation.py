"""Reconcile source rows independently of how many pairs a join emits."""
import csv
from pathlib import Path

import pytest

from convert_flower import data


def reconcile(folder, left, right, kind, expand=False):
    sources = {}
    for name, header, keys in [('orders', 'account', left), ('contacts', 'id', right)]:
        source = folder / (name + '.csv')
        with source.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow([header, name])
            writer.writerows([key, str(i)] for i, key in enumerate(keys))
        sources[source] = source.read_bytes()
    a, b = sources
    result = data.run(dict(action='join_tables', path=str(a), other=str(b), key='account',
                           other_key='id', join=kind, expand_duplicates=expand))
    assert all(path.read_bytes() == before for path, before in sources.items())
    return result


@pytest.mark.parametrize('kind', ['left', 'inner', 'right', 'full'])
@pytest.mark.parametrize('left,right', [
    (['001', '002', '003'], ['001', '002', '002']),
    (['X', 'X', 'Y', ''], ['X', 'X', 'X', '', 'Z']),
    (['001', '1', ' 1', '', ''], ['1', '001 ', '']),
    ([], ['001']), (['001'], []), ([], []),
])
def test_report_counts_source_rows_even_when_excluded(tmp_path, kind, left, right):
    result = reconcile(tmp_path, left, right, kind, expand=True)
    assert result['status'] == 'completed', result
    pairs = [(i, j) for i, a in enumerate(left) for j, b in enumerate(right) if a and a == b]
    missing_left = len(left) - len({i for i, _ in pairs})
    missing_right = len(right) - len({j for _, j in pairs})
    expected = len(pairs)
    if kind in ('left', 'full'):
        expected += missing_left
    if kind in ('right', 'full'):
        expected += missing_right
    details = result['details']
    assert details['matched_pairs'] == len(pairs)
    assert details['left_rows'] == len(left)
    assert details['right_rows'] == len(right)
    assert details['unmatched_left'] == missing_left
    assert details['unmatched_right'] == missing_right
    with Path(result['output']).open(encoding='utf-8', newline='') as stream:
        assert len(list(csv.reader(stream))) - 1 == details['rows'] == expected


def test_duplicate_expansion_still_requires_opt_in(tmp_path):
    result = reconcile(tmp_path, ['001'], ['001', '001'], 'inner')
    assert result['status'] != 'completed'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['contacts.csv', 'orders.csv']


def test_summary_discloses_dropped_rows_without_listing_keys(tmp_path):
    result = reconcile(tmp_path, ['A001', 'B002'], ['A001', 'C003'], 'inner')
    assert 'Unmatched left: 1' in result['summary']
    assert 'Unmatched right: 1' in result['summary']
    assert all(key not in result['summary'] for key in ['A001', 'B002', 'C003'])


@pytest.mark.parametrize('kind', ['left', 'inner', 'right', 'full'])
@pytest.mark.parametrize('expand', [False, True])
def test_whitespace_accounts_never_route_orders_to_contacts(tmp_path, kind, expand):
    # Blank IDs are independent even when repeated. Preserve every original cell.
    keys = ['  ', '  ', '\u00a0', '\t', '\r\n', ' 01', '01', '01 ']
    result = reconcile(tmp_path, keys, keys, kind, expand)
    assert result['status'] == 'completed', result
    details = result['details']
    assert details['matched_pairs'] == 3
    assert details['unmatched_left'] == details['unmatched_right'] == 5
    with Path(result['output']).open(encoding='utf-8', newline='') as stream:
        rows = list(csv.reader(stream))[1:]
    expected = []
    if kind in ('left', 'full'):
        expected.extend([key, str(i), '', ''] for i, key in enumerate(keys[:5]))
    expected.extend([keys[i], str(i), keys[i], str(i)] for i in range(5, 8))
    if kind in ('right', 'full'):
        expected.extend([key, '', key, str(i)] for i, key in enumerate(keys[:5]))
    assert rows == expected
