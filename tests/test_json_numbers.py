"""JSON-to-CSV validation must still run when numbers are copied as text."""
import pytest

from convert_flower import petals


@pytest.mark.parametrize('field', [
    '"value":NaN', '"value":Infinity', '"value":-1e999',
    '"value":1,"value":2', '"value":[1.20]', '"value":{"amount":1}',
])
def test_rejected_export_leaves_only_the_original(tmp_path, field):
    source = tmp_path / 'readings.json'
    original = ('[{' + field + '}]').encode()
    source.write_bytes(original)
    assert petals.run('data', 'json_to_csv', source)['status'] == 'problem'
    assert list(tmp_path.iterdir()) == [source]
    assert source.read_bytes() == original
