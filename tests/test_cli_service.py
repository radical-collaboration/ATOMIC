"""``atomic-service``: which endpoint process it turns into."""

import os
import sys

import pytest

from atomic_wm.cli import service

URL = 'https://127.0.0.1:8003'


@pytest.fixture
def launched(tmp_path, monkeypatch):
    """Capture the exec instead of replacing the test process."""

    script = tmp_path / 'endpoint.py'
    script.write_text('')
    for key in ('RADICAL_ORBIT_BROKER_URL', 'RADICAL_ORBIT_TOKEN',
                'RADICAL_ORBIT_BROKER_TOKEN', 'ATOMIC_CAMPAIGN_ENDPOINT'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('ATOMIC_ENDPOINT_BIN', str(script))
    calls = []
    monkeypatch.setattr(os, 'execve', lambda *a: calls.append(a))
    return calls


def _opt(argv, key):
    return argv[argv.index(key) + 1]


def test_it_becomes_an_endpoint_with_only_the_campaign_plugin(launched):
    assert service.main(['--broker', URL]) == 0
    exe, argv, _ = launched[0]
    assert exe == argv[0] == sys.executable
    assert _opt(argv, '--name')    == 'ep_cm'
    assert _opt(argv, '--plugins') == 'atomic_campaign'
    assert _opt(argv, '--url')     == URL


def test_the_settings_come_from_the_environment(launched, monkeypatch):
    monkeypatch.setenv('RADICAL_ORBIT_BROKER_URL', URL)
    monkeypatch.setenv('ATOMIC_CAMPAIGN_ENDPOINT', 'ep_other')
    assert service.main([]) == 0
    assert _opt(launched[0][1], '--name') == 'ep_other'
    assert _opt(launched[0][1], '--url')  == URL


@pytest.mark.parametrize('how', ['arg', 'env'])
def test_the_token_is_never_on_the_command_line(launched, monkeypatch, how):
    args = ['--broker', URL]
    if how == 'arg':
        args += ['--token', 's3cret']
    else:
        monkeypatch.setenv('RADICAL_ORBIT_TOKEN', 's3cret')
    assert service.main(args) == 0
    _, argv, env = launched[0]
    assert 's3cret' not in ' '.join(argv)
    assert env['RADICAL_ORBIT_BROKER_TOKEN'] == 's3cret'


@pytest.mark.parametrize('args', [
    [], ['--broker', URL, '--name', 'broker'],
    ['--broker', URL, '--endpoint-bin', '/does/not/exist']])
def test_a_bad_call_starts_nothing(launched, capsys, args):
    assert service.main(args) == 2
    assert not launched
    assert 'atomic-service: error:' in capsys.readouterr().err
