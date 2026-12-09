"""
The test suite must not touch the real ~/.config/blucommand or the macOS Keychain.
"""
import os
import sys
import tempfile
from unittest.mock import patch

from blucommand import config, constants, controller, keychain


def _is_under(path, root):
    return os.path.realpath(path).startswith(os.path.realpath(root) + os.sep)


def test_home_is_a_temp_dir():
    assert _is_under(os.environ["HOME"], tempfile.gettempdir())


def test_config_cache_and_log_paths_are_in_the_test_home():
    paths = [
        constants.BASE_DIR,
        constants.CONFIG_FILE,
        constants.CONFIG_FILE_JSON,
        constants.CACHE_FILE,
        constants.UNIFI_CACHE_FILE,
        constants.LOG_FILE,
        config.CONFIG_FILE,
        config.CONFIG_FILE_JSON,
        controller.CACHE_FILE,
        controller.UNIFI_CACHE_FILE,
    ]
    for path in paths:
        assert _is_under(path, os.environ["HOME"]), path


def test_keychain_is_not_called_by_default():
    # Pretend to be macOS, so the test also fails on Linux if the
    # no_real_keychain fixture goes away.
    with patch.object(sys, "platform", "darwin"), patch("subprocess.run") as run:
        assert keychain.get_api_key() is None
        assert keychain.has_api_key() is False
    run.assert_not_called()
