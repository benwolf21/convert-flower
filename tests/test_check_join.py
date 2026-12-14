import json

import pytest

from convert_flower import data
from convert_flower.__main__ import main


def check(tmp_path, capsys, orders, contacts, expected):
    left, right = tmp_path / 'orders.csv', tmp_path / 'lookup.tsv'
    left.write_text('account,order\n' + orders, encoding='utf-8')
    right.write_text('code\tcontact\n' + contacts, encoding='utf-8')
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    exit_code = main(['check-join', str(left), str(right), '--key', 'account', '--other-key', 'code'])
    assert exit_code == expected
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before
    output = capsys.readouterr().out
    assert 'PRIVATE' not in output
    return json.loads(output)


def test_balanced_totals_can_hide_two_bad_records(tmp_path, capsys):
    result = check(tmp_path, capsys, '001,A\n002,B\nPRIVATE,C\n',
                   '001\tNorth\n002\tEast\n002\tPRIVATE\n', 1)
    assert result['status'] == 'review'
    assert result['details'] == dict(records=3, unique_match=1, missing=1, ambiguous=1,
                                     missing_examples=[3], ambiguous_examples=[2])


def test_multiple_orders_can_share_a_contact(tmp_path, capsys):
    result = check(tmp_path, capsys, '001,A\n001,B\n', '001\tPRIVATE\n002\tSpare\n', 0)
    assert result['status'] == 'completed'
    assert result['details']['unique_match'] == 2


def test_empty_keys_and_exact_text_and_bounded_record_numbers(tmp_path, capsys):
    result = check(tmp_path, capsys, '001,"two\nlines"\n,A\n1,B\n 001,C\n' + 'PRIVATE,Z\n' * 8,
                   '001\tNorth\n\tBlank\n', 1)
    assert result['details']['missing'] == 11
    assert result['details']['missing_examples'] == [2, 3, 4, 5, 6]


def test_empty_batch_never_passes(tmp_path, capsys):
    assert check(tmp_path, capsys, '', '001\tNorth\n', 1)['status'] == 'review'


@pytest.mark.parametrize('orders', ['001,A,extra\n', '"incomplete,A'])
def test_invalid_records_are_input_errors(tmp_path, capsys, orders):
    assert check(tmp_path, capsys, orders, '001\tNorth\n', 1)['status'] == 'problem'


def test_changed_source_invalidates_report(tmp_path, monkeypatch):
    source = tmp_path / 'orders.csv'
    source.write_text('id\n001\n')
    snapshot = data.table_snapshot

    def change(path, destination):
        revision = snapshot(path, destination)
        if destination.stem == 'right':
            source.write_text('id\n001\n002\n')
        return revision

    monkeypatch.setattr(data, 'table_snapshot', change)
    result = data.run(dict(action='check_join', path=str(source), other=str(source), key='id'))
    assert result['status'] == 'problem'
    assert 'changed' in result['problem']
    assert 'details' not in result


def test_same_header_by_default_and_actionable_lookup_error(tmp_path, capsys):
    source = tmp_path / 'orders.csv'
    source.write_text('account,order\n001,A\n002,B\n')
    lookup = tmp_path / 'contacts.csv'
    lookup.write_text('account,contact\n001,North\n002,South\n')
    args = ['check-join', str(source), str(lookup), '--key', 'account']
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)['details']['unique_match'] == 2
    assert main(args + ['--other-key', 'missing']) == 1
    assert '--other-key' in json.loads(capsys.readouterr().out)['problem']
