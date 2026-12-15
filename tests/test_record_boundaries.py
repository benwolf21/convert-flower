"""Regression checks for records split by carriage returns inside cells."""
import csv
import json
from pathlib import Path

import pytest

from convert_flower import data, petals, structured


def rows(result, delimiter=','):
    assert result['status'] == 'completed', result
    with Path(result['output']).open(encoding='utf-8', newline='') as stream:
        return list(csv.reader(stream, delimiter=delimiter, strict=True))


@pytest.mark.parametrize('separator', ['\r', '\n', '\r\n'])
def test_export_and_reimport_keep_line_breaks_in_one_cell(tmp_path, separator):
    source = tmp_path / 'orders.json'
    column = 'pickup' + separator + 'note'
    original = [{'id': '001', column: 'étage' + separator + 'deux'},
                {'id': '002', column: 'Desk "B", left'}]
    before = json.dumps(original).encode()
    source.write_bytes(before)
    export = petals.run('data', 'json_to_csv', source)
    assert rows(export) == [['id', column], *[list(row.values()) for row in original]]
    restored = petals.run('data', 'csv_to_json', Path(export['output']))
    assert json.loads(Path(restored['output']).read_text(encoding='utf-8')) == original
    assert source.read_bytes() == before


@pytest.mark.parametrize('extension, delimiter', [('csv', ','), ('tsv', '\t')])
def test_cleanup_preserves_a_quoted_carriage_return(tmp_path, extension, delimiter):
    source = tmp_path / ('orders.' + extension)
    record = f'001{delimiter}"north\rdesk"\r\n'
    source.write_bytes((f'id{delimiter}note\r\n' + record * 2).encode())
    result = petals.run('data', 'clean_csv', source)
    assert rows(result, delimiter) == [['id', 'note'], ['001', 'north\rdesk']]
    assert result['details']['duplicate_rows_removed'] == 1


def test_join_retains_record_boundaries_on_both_sides(tmp_path):
    left, right = tmp_path / 'orders.csv', tmp_path / 'notes.csv'
    left.write_bytes(b'id,room\r\n001,"floor\rthree"\r\n002,lobby\r\n')
    right.write_bytes(b'id,note\r\n001,"north\rdesk"\r\n')
    result = data.run(dict(action='join_tables', path=str(left), other=str(right), key='id'))
    assert rows(result) == [['id', 'room', 'note'], ['001', 'floor\rthree', 'north\rdesk'],
                            ['002', 'lobby', '']]


@pytest.mark.parametrize('reference,separator', [
    ('&#13;', '\r'), ('&#10;', '\n'), ('&#13;&#10;', '\r\n'),
])
def test_xml_ticket_round_trip_preserves_mixed_content(tmp_path, reference, separator):
    source = tmp_path / 'ticket.xml'
    original = (
        f'<ticket xmlns="urn:desk" note="a{reference}b">'
        f'Entrée{reference}deux<reply>Desk{reference}B</reply>'
        f'Next{reference}step &amp;#13;</ticket>'
    ).encode()
    source.write_bytes(original)

    def convert(action, path):
        result = petals.run('data', action, path)
        assert result['status'] == 'completed', result
        return Path(result['output'])

    first = convert('xml_to_json', source)
    expected = json.loads(first.read_bytes())
    assert expected['attributes']['note'] == 'a' + separator + 'b'
    assert expected['text'] == 'Entrée' + separator + 'deux'
    reply, = expected['children']
    assert reply['text'] == 'Desk' + separator + 'B'
    assert reply['tail'] == 'Next' + separator + 'step &#13;'

    exported = convert('json_to_xml', first)
    restored = convert('xml_to_json', exported)
    assert json.loads(restored.read_bytes()) == expected
    assert source.read_bytes() == original


def test_xml_trailing_document_whitespace_stays_outside_the_root():
    tree = structured.xml_read('<ticket>Line&#13;B</ticket>')
    tree['tail'] = '\r\n'
    assert structured.xml_write(tree) == '<ticket>Line&#13;B</ticket>\r\n\n'
