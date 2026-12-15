"""Regression checks for decimal precision in JSON support exports."""
from decimal import Decimal
import json
from pathlib import Path

import pytest

from convert_flower import data
from convert_flower.__main__ import main


def read(result):
    assert result['status'] == 'completed', result
    return json.loads(Path(result['output']).read_text(encoding='utf8'), parse_float=Decimal)


def test_format_preserves_values_and_types(tmp_path):
    source = tmp_path / 'ticket.json'
    text = r'{"a\"b":[9007199254740993.0,1e-400,1e0,"1e-400",true,null,{},[]]}'
    source.write_text(text)
    result = read(data.run(dict(action='format_json', path=str(source))))
    assert result == json.loads(text, parse_float=Decimal)
    assert isinstance(result['a"b'][2], Decimal)
    assert source.read_text() == text


def test_report_contains_both_exact_numbers(tmp_path):
    left, right = tmp_path/'a.json', tmp_path/'b.json'
    left.write_text('{"a/b~":9007199254740992.0,"items":[1e-400]}')
    right.write_text('{"a/b~":9007199254740993.0,"items":[0.0]}')
    report = read(data.run(dict(action='compare_json', path=str(left), other=str(right))))
    assert not report['equal']
    assert report['changes'] == [
        {'op':'replace', 'path':'/a~1b~0', 'before':Decimal('9007199254740992.0'),
         'after':Decimal('9007199254740993.0')},
        {'op':'replace', 'path':'/items', 'before':[Decimal('1e-400')], 'after':[Decimal('0.0')]},
    ]


@pytest.mark.parametrize('left,right,equal', [
    ('[{"a":1.00,"b":2}]', '[{"b":2,"a":1e0}]', True),
    ('[1.0]', '[1]', False), ('[true]', '[1]', False), ('[1.0]', '["1.0"]', False),
    ('[1,2]', '[2,1]', False),
])
def test_cli_summary_matches_file_without_printing_values(tmp_path, capsys, left, right, equal):
    a, b = tmp_path/'a.json', tmp_path/'b.json'
    a.write_text(left)
    b.write_text(right)
    assert main(['compare-json', str(a), str(b)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['details']['equal'] is read(result)['equal'] is equal
    assert 'changes' not in result['details']
    assert result['details']['reported_changes'] == int(not equal)


def test_output_limit_leaves_no_partial_file(tmp_path, monkeypatch):
    source = tmp_path / 'source.json'
    source.write_text('[1e-400,1e-400]')
    monkeypatch.setattr(data, 'MAX_OUTPUT_BYTES', 18)
    assert data.run(dict(action='format_json', path=str(source)))['status'] == 'problem'
    assert list(tmp_path.iterdir()) == [source]


def test_cli_reports_truncation_and_invalid_input(tmp_path, capsys, monkeypatch):
    a, b = tmp_path/'a.json', tmp_path/'b.json'
    a.write_text('{"first":0.1,"second":0.2}')
    b.write_text('{"first":0.2,"second":0.3}')
    monkeypatch.setattr(data, 'MAX_CHANGES', 1)
    assert main(['compare-json', str(a), str(b)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['details']['truncated'] is True
    report = read(result)
    assert not report['equal'] and len(report['changes']) == 1
    files = set(tmp_path.iterdir())
    b.write_text('{"first":1,"first":2}')
    assert main(['compare-json', str(a), str(b)]) == 1
    assert 'Duplicate JSON key' in json.loads(capsys.readouterr().out)['problem']
    assert set(tmp_path.iterdir()) == files
