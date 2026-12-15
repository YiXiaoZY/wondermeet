import logging
from pathlib import Path

import pytest

from wondermeet_engineai_mqtt.common import DEFAULT_TOKEN_ENV_NAMES, load_token


def test_explicit_file_wins_over_environment(tmp_path, monkeypatch):
    token_file = tmp_path / 'token'
    token_file.write_text('file-token\n', encoding='utf-8')
    for name in DEFAULT_TOKEN_ENV_NAMES:
        monkeypatch.setenv(name, 'env-token')
    assert load_token(token_file=str(token_file)) == 'file-token'


def test_environment_order_and_default_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv('WM_TEST_MODEL_TOKEN', 'model-token')
    monkeypatch.setenv('WM_TEST_BRAND_TOKEN', 'brand-token')
    assert load_token(
        env_names=('WM_TEST_MODEL_TOKEN', 'WM_TEST_BRAND_TOKEN'),
        default_file=tmp_path / 'missing-token',
    ) == 'model-token'

    monkeypatch.delenv('WM_TEST_MODEL_TOKEN')
    assert load_token(
        env_names=('WM_TEST_MODEL_TOKEN', 'WM_TEST_BRAND_TOKEN'),
        default_file=tmp_path / 'missing-token',
    ) == 'brand-token'

    monkeypatch.delenv('WM_TEST_BRAND_TOKEN')
    token_file = tmp_path / 'default-token'
    token_file.write_text('default-token', encoding='utf-8')
    assert load_token(
        env_names=('WM_TEST_MODEL_TOKEN', 'WM_TEST_BRAND_TOKEN'),
        default_file=token_file,
    ) == 'default-token'


def test_missing_or_empty_token_file_raises(tmp_path, monkeypatch):
    for name in DEFAULT_TOKEN_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError):
        load_token(default_file=tmp_path / 'missing-token')
    empty = tmp_path / 'empty-token'
    empty.write_text('\n', encoding='utf-8')
    with pytest.raises(RuntimeError):
        load_token(default_file=empty)


def test_loose_permissions_emit_warning_not_token(tmp_path, caplog):
    token_file = tmp_path / 'token'
    token_file.write_text('secret-token', encoding='utf-8')
    token_file.chmod(0o644)
    with caplog.at_level(logging.WARNING, logger='wondermeet_engineai_mqtt.common'):
        assert load_token(token_file=str(token_file)) == 'secret-token'
    assert '建议 chmod 600' in caplog.text
    assert 'secret-token' not in caplog.text
