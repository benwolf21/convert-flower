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
