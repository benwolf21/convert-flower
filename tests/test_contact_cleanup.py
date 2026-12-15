"""Regression cases for customer imports. All records are synthetic."""
import csv
from pathlib import Path

import pytest

from convert_flower import petals


def clean(tmp_path, header, values):
    source = tmp_path / 'import.csv'
    with source.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['Account', header])
        writer.writerows(['Demo', value] for value in values)
    before = source.read_bytes()
    result = petals.run('data', 'clean_csv', source)
    assert source.read_bytes() == before
    with Path(result['output']).open(newline='', encoding='utf-8') as stream:
        rows = list(csv.reader(stream))[1:]
    return [row[1] for row in rows], result['details']


@pytest.mark.parametrize('header,values', [
    ('Hotel', ['North', 'South']),
    ('Mobile plan', ['Standard', 'Premium']),
    ('Phone', ['unknown', 'withheld', '']),
    ('Phone', ['+1 202 555 0100', '+44 202 555 0100', '2025550100']),
    ('Phone', ['2025550100 ext 7', '20255501007']),
    ('Phone', ['2025550100 / 2', '20255501002']),
    ('Mailing address', ['PO Box ABC', 'PO Box XYZ']),
    ('Ticket ID', ['Aa001', 'AA001']),
])
def test_distinct_values_survive_cleanup(tmp_path, header, values):
    actual, details = clean(tmp_path, header, values)
    assert actual == values
    assert details['duplicate_rows_removed'] == 0
    assert details['emails_lowercased'] == 0


@pytest.mark.parametrize('header', ['Phone', 'Home phone', 'Téléphone', 'Tel.', 'Mobile Number'])
def test_formatting_only_duplicates_keep_first_spelling(tmp_path, header):
    values = ['+1 (202) 555-0100', '+1.202.555.0100']
    actual, details = clean(tmp_path, header, values)
    assert actual == values[:1]
    assert details['duplicate_rows_removed'] == 1


def test_email_cleanup_still_matches_addresses(tmp_path):
    actual, details = clean(tmp_path, 'Work e-mail', ['DEMO@example.org', 'demo@example.org'])
    assert actual == ['demo@example.org']
    assert details['emails_lowercased'] == details['duplicate_rows_removed'] == 1


def test_customer_import_preserves_hotel_and_prefix(tmp_path):
    source = tmp_path / 'customers.csv'
    rows = [
        ['Demo', 'North', '+1 (202) 555-0100'],
        ['Demo', 'North', '+1.202.555.0100'],
        ['Demo', 'South', '+1 (202) 555-0100'],
        ['Demo', 'North', '+44 202 555 0100'],
    ]
    with source.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['Account', 'Hotel', 'Phone'])
        writer.writerows(rows)
    result = petals.run('data', 'clean_csv', source)
    with Path(result['output']).open(newline='', encoding='utf-8') as stream:
        assert list(csv.reader(stream))[1:] == [rows[0], rows[2], rows[3]]
    assert result['details']['rows_kept'] == 3
    assert result['details']['duplicate_rows_removed'] == 1


@pytest.mark.parametrize('suffix,delimiter', [('csv', ','), ('tsv', '\t')])
@pytest.mark.parametrize('breaks', ['\r\n', '\n\n', '\r\r', ' \n ', '\n  ', '\u2028\u2028'])
def test_shared_number_does_not_flatten_multiline_pickup_instructions(tmp_path, suffix, delimiter, breaks):
    source = tmp_path / ('orders.' + suffix)
    rows = [
        ['Name', 'Phone', 'Pickup'],
        ['Camille', '+1 (202) 555-0100', 'Hall' + breaks + 'Nord'],
        ['Camille', '+1.202.555.0100', 'Hall Nord'],
        ['Camille', '+1.202.555.0100', 'Hall' + breaks + 'Nord'],
        ['Camille B', '+1.202.555.0100', 'Hall Nord'],
    ]
    with source.open('w', newline='', encoding='utf-8') as stream:
        csv.writer(stream, delimiter=delimiter).writerows(rows)
    before = source.read_bytes()
    result = petals.run('data', 'clean_csv', source)
    assert result['status'] == 'completed', result
    assert source.read_bytes() == before
    with Path(result['output']).open(newline='', encoding='utf-8') as stream:
        assert list(csv.reader(stream, delimiter=delimiter)) == [rows[0], rows[1], rows[2], rows[4]]
    assert result['details']['duplicate_rows_removed'] == 1


def test_duplicate_examples_use_nonblank_records_and_hide_contact_values(tmp_path):
    source = tmp_path / 'notes.csv'
    source.write_bytes(b'account,note\r\nPRIVATE,"first\r\nline"\r\n\r\n'
                       b'PRIVATE,first line\r\nPRIVATE,"first\r\nline"\r\n'
                       + b'PRIVATE,first   line\r\n' * 7)
    report = petals.run('data', 'clean_csv', source)['details']
    assert report['empty_rows_removed'] == 1
    assert report['rows_kept'] == 2
    assert report['duplicate_rows_removed'] == 8
    assert report['duplicate_examples'] == [
        '3 matches 1', '4 matches 2', '5 matches 2', '6 matches 2', '7 matches 2']
    assert 'PRIVATE' not in str(report)


def test_multiline_indentation_and_blank_lines_survive_a_second_cleanup(tmp_path):
    values = ['Desk\r\n  02', 'Desk\r\n 02', 'Desk\r\n\r\n02', 'Desk 02', 'Desk\n02\n']
    first, _ = clean(tmp_path, 'Note', values)
    second, details = clean(tmp_path, 'Note', first)
    assert first == second == values
    assert details['duplicate_examples'] == []


def test_duplicates_count_toward_input_limit(tmp_path, monkeypatch):
    from convert_flower import data
    monkeypatch.setattr(data, 'MAX_ROWS', 2)
    source = tmp_path / 'records.csv'
    source.write_bytes(b'Name\nDemo\n\nDemo\nDemo\n')
    with pytest.raises(ValueError, match='exceeds'):
        data.clean_csv(source, {})
