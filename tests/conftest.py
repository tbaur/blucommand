"""Pytest configuration and fixtures."""
import json
import os
import shutil
import tempfile
from unittest.mock import Mock, patch

import pytest

# constants.py builds the config, cache and log paths from ~ when it is
# imported, and creates the cache directory. Point HOME at a temp directory
# before anything imports blucommand, so the tests never read or write the
# real ~/.config/blucommand. Do not import blucommand above this line.
_REAL_HOME = os.environ.get("HOME")
_TEST_HOME = tempfile.mkdtemp(prefix="blucommand-test-home-")
os.environ["HOME"] = _TEST_HOME


def pytest_unconfigure(config):
    """Remove the temp HOME and put the real one back."""
    shutil.rmtree(_TEST_HOME)
    if _REAL_HOME is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _REAL_HOME


@pytest.fixture(autouse=True)
def no_real_keychain():
    """Keep the real macOS Keychain out of reach.

    Tests that cover the Keychain code use the on_macos fixture in
    test_keychain.py, which patches is_macos back to True. Those tests mock
    subprocess.run themselves.
    """
    with patch("blucommand.keychain.is_macos", return_value=False):
        yield


@pytest.fixture
def temp_config_dir():
    """Create a temporary directory for testing."""
    temp_dir = tempfile.mkdtemp()
    
    # Create cache subdirectory
    cache_dir = os.path.join(temp_dir, "cache")
    os.makedirs(cache_dir, exist_ok=True)
    
    yield temp_dir
    
    shutil.rmtree(temp_dir)


@pytest.fixture
def mock_config():
    """Create a mock configuration."""
    config = Mock()
    config.get = Mock(return_value="default_value")
    config.data = {
        'BLUOS_SERVICE': '_musc._tcp',
        'DISCOVERY_TIMEOUT': '5',
        'CACHE_TTL': '300',
        'DEFAULT_SAFE_VOL': '14',
        'UNIFI_ENABLED': 'false'
    }
    return config


@pytest.fixture
def sample_config_file(temp_config_dir):
    """Create a sample config file."""
    config_file = os.path.join(temp_config_dir, "config.json")
    config_data = {
        "BLUOS_SERVICE": "_musc._tcp",
        "DISCOVERY_TIMEOUT": "5",
        "CACHE_TTL": "300",
        "DEFAULT_SAFE_VOL": "14",
        "UNIFI_ENABLED": "false",
        "UNIFI_CONTROLLER": "",
        "UNIFI_API_KEY": "",
        "UNIFI_SITE": "default"
    }
    
    with open(config_file, 'w') as f:
        json.dump(config_data, f)
    
    return config_file


@pytest.fixture
def sample_cache_file(temp_config_dir):
    """Create a sample cache file."""
    cache_file = os.path.join(temp_config_dir, "cache", "discovery.json")
    cache_data = {
        'ts': 1000000.0,
        'ips': ['192.168.1.1', '192.168.1.2']
    }
    
    with open(cache_file, 'w') as f:
        json.dump(cache_data, f)
    
    return cache_file
