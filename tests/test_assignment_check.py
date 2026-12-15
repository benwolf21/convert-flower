"""Verify ownership independently of how many records the join produces."""
import json

import pytest

from convert_flower.__main__ import main


def report(tmp_path, capsys, tickets, directory, options=None, code=1):
    left = tmp_path / 'tickets.csv'
    right = tmp_path / 'contacts.tsv'
    left.write_bytes(('account,expected\r\n' + tickets).encode())
    right.write_bytes(('code\tcontact\n' + directory).encode())
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    args = ['check-join', str(left), str(right), '--key', 'account', '--other-key', 'code']
    if options is None:
        options = ['--expected-column', 'expected', '--actual-column', 'contact']
    assert main(args + options) == code
    output = capsys.readouterr().out
    assert 'PRIVATE' not in output
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}
    return json.loads(output)


def test_two_swapped_recipients_pass_coverage_but_fail_assignment(tmp_path, capsys):
    tickets = '001,PRIVATE-N\n002,PRIVATE-E\n003,PRIVATE-W\n'
    directory = '001\tPRIVATE-N\n002\tPRIVATE-W\n003\tPRIVATE-E\n'
    assert report(tmp_path, capsys, tickets, directory, [], 0)['status'] == 'completed'
    result = report(tmp_path, capsys, tickets, directory)
    assert result['status'] == 'review'
    assert result['details'] == dict(records=3, unique_match=3, missing=0, ambiguous=0,
                                     verified=1, mismatched=2, mismatched_examples=[2, 3],
                                     missing_examples=[], ambiguous_examples=[])


def test_missing_and_duplicate_keys_do_not_count_as_recipient_checks(tmp_path, capsys):
    result = report(tmp_path, capsys, '001,N\n002,E\n003,W\n004,X\n',
                    '001\tN\n002\tE\n002\tE\n004\tZ\n')
    details = result['details']
    assert details['ambiguous_examples'] == [2]
    assert details['missing_examples'] == [3]
    assert details['mismatched_examples'] == [4]
    assert details['unique_match'] == details['verified'] + details['mismatched'] == 2


def test_repeated_accounts_are_checked_per_record_and_keep_exact_text(tmp_path, capsys):
    tickets = '01,"PRIVATE\nWest"\n01,PRIVATE\n02,001\n03,A \n04,é\n'
    directory = '01\t"PRIVATE\nWest"\n02\t1\n03\tA\n04\te\u0301\n'
    details = report(tmp_path, capsys, tickets, directory)['details']
    assert details['verified'] == 1
    assert details['mismatched_examples'] == [2, 3, 4, 5]


def test_blank_values_cannot_verify_each_other_and_examples_are_bounded(tmp_path, capsys):
    result = report(tmp_path, capsys, 'A,\nB,  \nC,N\nD,\n' * 2, 'A\t\nB\t  \nC\t\nD\tN\n')
    assert result['details']['mismatched'] == 8
    assert result['details']['mismatched_examples'] == [1, 2, 3, 4, 5]


def test_confirmed_directory_and_empty_batch(tmp_path, capsys):
    directory = '001\tN\n002\tE\n999\tSpare\n'
    result = report(tmp_path, capsys, '001,N\n001,N\n002,E\n', directory, code=0)
    assert result['status'] == 'completed'
    assert result['details']['verified'] == 3
    assert report(tmp_path, capsys, '', directory)['status'] == 'review'


@pytest.mark.parametrize('options', [
    ['--expected-column', 'expected'], ['--actual-column', 'contact'],
    ['--expected-column', 'unknown', '--actual-column', 'contact'],
    ['--expected-column', 'expected', '--actual-column', 'unknown'],
    ['--expected-column', 'account', '--actual-column', 'code'],
])
def test_misconfigured_check_never_falls_back_to_coverage(tmp_path, capsys, options):
    result = report(tmp_path, capsys, '001,PRIVATE\n', '001\tPRIVATE\n', options)
    assert result['status'] == 'problem'
    assert 'details' not in result


def test_assignment_needs_a_nonblank_account(tmp_path, capsys):
    result = report(tmp_path, capsys, '  ,N\n 001,N\n', '  \tN\n 001\tN\n')
    assert result['details']['missing_examples'] == [1]
    assert result['details']['verified'] == 1


@pytest.mark.parametrize('options', [[], None])
def test_coverage_and_recipient_checks_agree_on_blank_accounts(tmp_path, capsys, options):
    tickets = '  ,PRIVATE\n\u00a0,PRIVATE\n"\t",PRIVATE\n 01,North\n01,East\n'
    directory = '  \tPRIVATE\n\u00a0\tPRIVATE\n"\t"\tPRIVATE\n 01\tNorth\n01\tEast\n'
    result = report(tmp_path, capsys, tickets, directory, options)
    assert result['status'] == 'review'
    assert result['details']['missing_examples'] == [1, 2, 3]
    assert result['details']['unique_match'] == 2
    if options is None:
        assert result['details']['verified'] == 2
