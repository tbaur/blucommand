"""
Tests for keychain module.
"""
import os
import shlex
import pytest
import subprocess
import sys
import tempfile
from unittest.mock import patch, MagicMock

from blucommand.keychain import (
    MAX_SECURITY_LINE_BYTES, _security_line, get_api_key, set_api_key, delete_api_key, has_api_key, is_macos
)

TRICKY = ["plain_token-123", "has space", 'quote"inside', "back\\slash", "single'quote", "dollar$HOME"]


@pytest.fixture
def on_macos():
    """Run the Keychain code path on any OS. The tests mock subprocess.run."""
    with patch('blucommand.keychain.is_macos', return_value=True):
        yield


class TestKeychain:
    """Test Keychain functions."""
    
    @pytest.mark.parametrize("platform, expected", [("darwin", True), ("linux", False)])
    def test_is_macos(self, platform, expected):
        """Test macOS detection."""
        with patch.object(sys, 'platform', platform):
            assert is_macos() is expected
    
    @pytest.mark.usefixtures("on_macos")
    def test_get_api_key_success(self):
        """Test retrieving API key from Keychain."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "test-api-key-12345\n"
        
        with patch('subprocess.run', return_value=mock_result):
            key = get_api_key()
            assert key == "test-api-key-12345"
    
    @pytest.mark.usefixtures("on_macos")
    def test_get_api_key_not_found(self):
        """Test retrieving API key when not in Keychain."""
        mock_result = MagicMock()
        mock_result.returncode = 44  # Item not found
        mock_result.stdout = ""
        
        with patch('subprocess.run', return_value=mock_result):
            key = get_api_key()
            assert key is None
    
    @pytest.mark.usefixtures("on_macos")
    def test_set_api_key_success(self):
        """Test storing API key in Keychain."""
        # Mock delete (returns 0 or 44)
        mock_delete = MagicMock()
        mock_delete.returncode = 0
        
        # Mock add (returns 0 for success)
        mock_add = MagicMock()
        mock_add.returncode = 0
        mock_add.stderr = None
        
        with patch('subprocess.run') as mock_run:
            mock_run.side_effect = [mock_delete, mock_add]
            result = set_api_key("test-api-key-12345")
            assert result is True

        # Every account on the Mac can read the process list.
        for call in mock_run.call_args_list:
            assert not any("test-api-key-12345" in arg for arg in call.args[0])
        add = mock_run.call_args_list[1]
        assert add.args[0] == ["security", "-i"]
        words = shlex.split(add.kwargs["input"].decode("utf-8"))
        assert words[0] == "add-generic-password"
        assert words[words.index("-w") + 1] == "test-api-key-12345"

    @pytest.mark.usefixtures("on_macos")
    @pytest.mark.parametrize("value", ["two\nlines", "x" * 5000])
    def test_set_api_key_refuses_a_key_it_cannot_send_and_keeps_the_old_one(self, value):
        """A line break cannot be quoted, and `security -i` cuts a long line."""
        with patch('subprocess.run') as mock_run:
            assert set_api_key(value) is False
        # No security command ran at all, so the stored key was not deleted.
        mock_run.assert_not_called()

    def test_security_line_refuses_a_line_that_security_would_cut(self):
        with pytest.raises(ValueError):
            _security_line(["-w", "x" * MAX_SECURITY_LINE_BYTES])

    @pytest.mark.parametrize("value", TRICKY)
    def test_security_line_quotes_every_argument(self, value):
        line = _security_line(["add-generic-password", "-w", value])
        assert line.endswith("\n")
        assert shlex.split(line) == ["add-generic-password", "-w", value]

    @pytest.mark.skipif(sys.platform != "darwin", reason="needs the macOS security tool")
    def test_security_reads_the_quoted_line(self):
        # A throwaway keychain. `security -i` falls back to the login keychain
        # when the path does not exist, so the file is checked first.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.keychain-db")
            subprocess.run(["security", "create-keychain", "-p", "test-pass", path], check=True, capture_output=True)
            try:
                assert os.path.exists(path)
                subprocess.run(["security", "unlock-keychain", "-p", "test-pass", path], check=True, capture_output=True)
                for value in [*TRICKY, "x" * 3500]:
                    line = _security_line(
                        ["add-generic-password", "-a", "test", "-s", "round-trip", "-U", "-w", value, path]
                    )
                    added = subprocess.run(["security", "-i"], input=line, capture_output=True, text=True)
                    assert added.returncode == 0, added.stderr
                    read = subprocess.run(
                        ["security", "find-generic-password", "-a", "test", "-s", "round-trip", "-w", path],
                        capture_output=True, text=True, check=True,
                    )
                    assert read.stdout.rstrip("\n") == value
            finally:
                subprocess.run(["security", "delete-keychain", path], capture_output=True)
    
    @pytest.mark.usefixtures("on_macos")
    def test_set_api_key_empty(self):
        """Test that empty API key is rejected."""
        result = set_api_key("")
        assert result is False
    
    @pytest.mark.usefixtures("on_macos")
    def test_delete_api_key_success(self):
        """Test deleting API key from Keychain."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stderr = None
        
        with patch('subprocess.run', return_value=mock_result):
            result = delete_api_key()
            assert result is True
    
    @pytest.mark.usefixtures("on_macos")
    def test_delete_api_key_not_found(self):
        """Test deleting API key when not in Keychain."""
        mock_result = MagicMock()
        mock_result.returncode = 44  # Item not found
        mock_result.stderr = None
        
        with patch('subprocess.run', return_value=mock_result):
            result = delete_api_key()
            assert result is True  # Should return True even if not found
    
    @pytest.mark.usefixtures("on_macos")
    def test_has_api_key_true(self):
        """Test checking if API key exists."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        
        with patch('subprocess.run', return_value=mock_result):
            result = has_api_key()
            assert result is True
    
    @pytest.mark.usefixtures("on_macos")
    def test_has_api_key_false(self):
        """Test checking if API key doesn't exist."""
        mock_result = MagicMock()
        mock_result.returncode = 44  # Item not found
        
        with patch('subprocess.run', return_value=mock_result):
            result = has_api_key()
            assert result is False
    
    def test_get_api_key_non_macos(self):
        """Test that Keychain functions return None on non-macOS."""
        with patch('blucommand.keychain.is_macos', return_value=False):
            assert get_api_key() is None
            assert set_api_key("test") is False
            assert delete_api_key() is False
            assert has_api_key() is False
    
    @pytest.mark.usefixtures("on_macos")
    def test_get_api_key_timeout(self):
        """Test handling of Keychain timeout."""
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired("security", 5)):
            key = get_api_key()
            assert key is None
    
    @pytest.mark.usefixtures("on_macos")
    def test_get_api_key_command_not_found(self):
        """Test handling when security command is not found."""
        with patch('subprocess.run', side_effect=FileNotFoundError()):
            key = get_api_key()
            assert key is None

