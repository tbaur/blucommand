#!/usr/bin/env python3
"""
Smoke Test for Blucommand
====================================
Quick validation that all commands execute without crashing.
Uses mocked devices to avoid requiring actual hardware.

Copyright 2025 tbaur

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""
import argparse
import atexit
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.parse
from io import StringIO
from pathlib import Path
from typing import Callable, Iterator, Optional
from unittest.mock import patch, MagicMock

# blucommand builds its config, cache and log paths from ~ when it is
# imported. Point HOME at a temp directory first, so a smoke run never reads
# or writes the real ~/.config/blucommand.
_SMOKE_HOME = tempfile.mkdtemp(prefix="blucommand-smoke-home-")
os.environ["HOME"] = _SMOKE_HOME
atexit.register(shutil.rmtree, _SMOKE_HOME, ignore_errors=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blucommand.controller import BluOSController
from blucommand.cli import BluOSCLI
from blucommand.models import PlayerStatus
from blucommand.network import Network

# Canned BluOS replies, keyed by the path the CLI requests. The smoke test
# never reaches the network: network_guard() serves these instead and fails
# the run if anything opens a real socket or starts a subprocess.
_CANNED_REPLIES = {
    "/Volume": b'<volume db="-20" mute="0">50</volume>',
    "/Pause": b"<state>pause</state>",
    "/SyncStatus": b'<SyncStatus name="Zone One" mac="02:00:00:00:00:01" />',
    "/Status": b"<status><state>play</state></status>",
    "/diagnostics": b"<dl><dt>Uptime:</dt><dd>1h2m3s</dd></dl>",
    "/reboot": b"",
}


def _canned_request(
    url: str,
    method: str = "GET",
    data: Optional[bytes] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: Optional[float] = None,
) -> bytes:
    path = urllib.parse.urlsplit(url).path
    for prefix, reply in _CANNED_REPLIES.items():
        if path.startswith(prefix):
            return reply
    return b""


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    """Drop the terminal color codes, so checks can match the visible text."""
    return _ANSI.sub("", text)


# Every blocked attempt is recorded here. main() fails the run if the list is
# not empty, even when the code under test swallowed the exception.
_BLOCKED: list[str] = []


def _refusal(what: str) -> Callable[..., object]:
    def refuse(*args: object, **kwargs: object) -> object:
        _BLOCKED.append(what)
        raise RuntimeError(f"the smoke test tried to use {what}")
    return refuse


@contextlib.contextmanager
def network_guard() -> Iterator[None]:
    """Serve canned replies and refuse real sockets, subprocesses and the Keychain."""
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(Network, "_do_request", side_effect=_canned_request))
        for name in ("create_connection", "getaddrinfo"):
            stack.enter_context(patch.object(socket, name, _refusal(f"socket.{name}")))
        for name in ("connect", "connect_ex", "sendto", "sendmsg"):
            stack.enter_context(patch.object(socket.socket, name, _refusal(f"socket.{name}")))
        for name in ("run", "Popen"):
            stack.enter_context(patch.object(subprocess, name, _refusal(f"subprocess.{name}")))
        stack.enter_context(patch.object(os, "system", _refusal("os.system")))
        stack.enter_context(patch("blucommand.keychain.is_macos", return_value=False))
        stack.enter_context(patch("blucommand.cli.is_macos", return_value=False))
        yield


class SmokeTest:
    """Smoke test runner for all Blucommand commands."""
    
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.errors: list[tuple[str, str]] = []
    
    def test(self, name: str, func: Callable[[], None]) -> None:
        """Run a test and track results."""
        try:
            func()
            self.passed += 1
            print(f"✅ {name}")
        except Exception as e:
            self.failed += 1
            message = f"{type(e).__name__}: {e}"
            self.errors.append((name, message))
            print(f"❌ {name}: {message}")
    
    def setup_mock_controller(self, grouped: bool = False) -> BluOSController:
        """Create a controller with two mocked players. ``grouped`` puts Zone Two under Zone One."""
        controller = BluOSController()
        
        # Mock device info
        mock_status1 = PlayerStatus(
            ip='192.0.2.10',
            name='Zone One',
            model='Node',
            brand='BluOS',
            status='online',
            state='play',
            volume=50,
            service='Spotify',
            track='Test Track',
            artist='Test Artist',
            album='Test Album'
        )
        
        mock_status2 = PlayerStatus(
            ip='192.0.2.11',
            name='Zone Two',
            model='Pulse',
            brand='BluOS',
            status='online',
            state='pause',
            volume=30,
            service='Library',
            track='Another Track',
            artist='Another Artist',
            album='Another Album'
        )
        
        if grouped:
            mock_status1.slaves = [mock_status2.endpoint]
            mock_status2.master = mock_status1.endpoint

        # The real controller keeps ip:port endpoints. Callers pass either form.
        controller.ips = [mock_status1.endpoint, mock_status2.endpoint]
        statuses = {mock_status1.endpoint: mock_status1, mock_status2.endpoint: mock_status2}

        def device_info(ip: str, include_uptime: bool = False) -> PlayerStatus:
            key = ip if ":" in ip else f"{ip}:{mock_status1.port}"
            return statuses.get(key, PlayerStatus(ip=ip.split(":")[0]))

        # Replace the controller's device calls with mocks. setattr is the
        # usual way to stub methods on an instance; mypy rejects assigning
        # over a method directly.
        stubs: dict[str, MagicMock] = {
            'get_device_info': MagicMock(side_effect=device_info),
            'play': MagicMock(return_value=True),
            'pause_device': MagicMock(return_value=True),
            'stop': MagicMock(return_value=True),
            'skip': MagicMock(return_value=True),
            'previous': MagicMock(return_value=True),
            'get_queue': MagicMock(return_value={'items': [], 'count': 0}),
            'clear_queue': MagicMock(return_value=True),
            'move_queue_item': MagicMock(return_value=True),
            'get_inputs': MagicMock(return_value=[{'name': 'Bluetooth', 'type': 'bluetooth', 'selected': True}]),
            'set_input': MagicMock(return_value=True),
            'get_bluetooth_mode': MagicMock(return_value='Automatic'),
            'set_bluetooth_mode': MagicMock(return_value=True),
            'get_presets': MagicMock(return_value=[{'id': '1', 'name': 'Preset 1', 'image': ''}]),
            'play_preset': MagicMock(return_value=True),
            'add_sync_slave': MagicMock(return_value=True),
            'remove_sync_slave': MagicMock(return_value=True),
            'sync_unifi': MagicMock(return_value='SUCCESS:2'),
        }
        for name, stub in stubs.items():
            setattr(controller, name, stub)
        
        return controller
    
    def test_discover(self) -> None:
        """Test discover command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        # Capture output
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.discover()
            output = _plain(fake_out.getvalue())
            assert 'Zone One' in output and 'Zone Two' in output, output
    
    def test_status_all(self) -> None:
        """Test status command (all devices)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.status(pattern=None, json_mode=False)
            output = _plain(fake_out.getvalue())
            assert 'Zone One' in output and 'Zone Two' in output, output
    
    def test_status_filtered(self) -> None:
        """Test status command (filtered)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            # 'One' would match both, because "Zone" contains "one".
            cli.status(pattern='Two', json_mode=False)
            output = _plain(fake_out.getvalue())
            assert 'Zone Two' in output and 'Zone One' not in output, output
    
    def test_status_json(self) -> None:
        """Test status command (JSON mode)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.status(pattern=None, json_mode=True)
            output = _plain(fake_out.getvalue())
            names = sorted(d['name'] for d in json.loads(output))
            assert names == ['Zone One', 'Zone Two'], output
    
    def test_volume_list(self) -> None:
        """Test volume command (list volumes)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = None
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert 'VOL 50%' in output and 'VOL 30%' in output, output
    
    def test_volume_set(self) -> None:
        """Test volume command (set volume)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = '50'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert output.count('VOL 50%') == 2, output
    
    def test_volume_increment(self) -> None:
        """Test volume command (increment)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = '+10'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert 'VOL 60%' in output and 'VOL 40%' in output, output
    
    def test_volume_decrement(self) -> None:
        """Test volume command (decrement)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = '-5'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert 'VOL 45%' in output and 'VOL 25%' in output, output
    
    def test_volume_mute(self) -> None:
        """Test volume command (mute)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = 'mute'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert output.count('UNMUTED') == 0 and output.count('MUTED') == 2, output
    
    def test_volume_unmute(self) -> None:
        """Test volume command (unmute)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = 'unmute'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert output.count('UNMUTED') == 2, output
    
    def test_volume_reset(self) -> None:
        """Test volume command (reset)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.cmd = 'reset'
        args.target = 'all'  # Use 'all' instead of None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.volume(args)
            output = _plain(fake_out.getvalue())
            assert output.count('RESET') == 2, output
    
    def test_play(self) -> None:
        """Test play command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.play(args)
            output = _plain(fake_out.getvalue())
            assert output.count('PLAYING') == 2, output
    
    def test_pause(self) -> None:
        """Test pause command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.pause(args)
            output = _plain(fake_out.getvalue())
            assert output.count('PAUSED') == 2, output
    
    def test_stop(self) -> None:
        """Test stop command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.stop(args)
            output = _plain(fake_out.getvalue())
            assert output.count('STOPPED') == 2, output
    
    def test_skip(self) -> None:
        """Test skip command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.skip(args)
            output = _plain(fake_out.getvalue())
            assert output.count('SKIPPED') == 2, output
    
    def test_previous(self) -> None:
        """Test previous command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.previous(args)
            output = _plain(fake_out.getvalue())
            assert output.count('PREVIOUS') == 2, output
    
    def test_toggle(self) -> None:
        """Test toggle command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.toggle(args)
            output = _plain(fake_out.getvalue())
            assert output.count('[OK]') == 2, output
    
    def test_queue_show(self) -> None:
        """Test queue command (show)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'show'
        args.parts = []
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.queue(args)
            output = _plain(fake_out.getvalue())
            assert output.count('Total: 0 items') == 2, output
    
    def test_queue_clear(self) -> None:
        """Test queue command (clear)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'clear'
        args.parts = []
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.queue(args)
            output = _plain(fake_out.getvalue())
            assert output.count('CLEARED') == 2, output
    
    def test_queue_move(self) -> None:
        """Test queue command (move)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'move'
        args.parts = ['1', '0']
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.queue(args)
            output = _plain(fake_out.getvalue())
            assert output.count('MOVED') == 2, output
    
    def test_inputs_list(self) -> None:
        """Test inputs command (list)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.input = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.inputs(args)
            output = _plain(fake_out.getvalue())
            assert output.count('Bluetooth') == 2, output
    
    def test_inputs_set(self) -> None:
        """Test inputs command (set input)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.input = 'Bluetooth'
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.inputs(args)
            output = _plain(fake_out.getvalue())
            assert output.count('[SET]') == 2, output
    
    def test_bluetooth_get(self) -> None:
        """Test bluetooth command (get mode)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.mode = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.bluetooth(args)
            output = _plain(fake_out.getvalue())
            assert output.count('Automatic') == 2, output
    
    def test_bluetooth_set(self) -> None:
        """Test bluetooth command (set mode)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.mode = 'auto'
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.bluetooth(args)
            output = _plain(fake_out.getvalue())
            assert output.count('[SET]') == 2, output
    
    def test_presets_list(self) -> None:
        """Test presets command (list)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.preset_id = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.presets(args)
            output = _plain(fake_out.getvalue())
            assert output.count('Preset 1') == 2, output
    
    def test_presets_play(self) -> None:
        """Test presets command (play preset)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        args.preset_id = 1
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.presets(args)
            output = _plain(fake_out.getvalue())
            assert output.count('[PLAYING]') == 2, output
    
    def test_sync_create(self) -> None:
        """Test sync command (create)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'create'
        args.master = 'Zone One'
        args.slaves = 'Zone Two'
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.sync(args)
            output = _plain(fake_out.getvalue())
            assert 'ADDED' in output, output
    
    def test_sync_break(self) -> None:
        """Test sync command (break)."""
        controller = self.setup_mock_controller(grouped=True)
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'break'
        args.master = None
        args.slaves = None
        args.target = 'Zone One'
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.sync(args)
            output = _plain(fake_out.getvalue())
            assert 'BROKEN' in output, output
    
    def test_sync_list(self) -> None:
        """Test sync command (list)."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.action = 'list'
        args.master = None
        args.slaves = None
        args.target = None
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.sync(args)
            output = _plain(fake_out.getvalue())
            assert 'Standalone' in output, output
    
    def test_reboot(self) -> None:
        """Test reboot command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        args = argparse.Namespace()
        args.target = None
        
        # network_guard() answers the reboot request; nothing is sent.
        with patch('sys.stdout', new=StringIO()) as fake_out, \
             patch('builtins.input', return_value='y'):
            cli.reboot(args)
            output = _plain(fake_out.getvalue())
            assert output.count('Sent') == 2, output
    
    def test_diagnose(self) -> None:
        """Test diagnose command."""
        controller = self.setup_mock_controller()
        cli = BluOSCLI(controller)
        
        with patch('sys.stdout', new=StringIO()) as fake_out:
            cli.diagnose('Zone One')
            output = _plain(fake_out.getvalue())
            assert 'Sys Uptime' in output and '1h2m3s' in output, output
    
    def test_help(self) -> None:
        """Test help command."""
        with patch('sys.stdout', new=StringIO()) as fake_out:
            BluOSCLI.print_help()
            output = _plain(fake_out.getvalue())
            assert 'Blucommand' in output
            assert 'Usage:' in output
            assert 'discover' in output
    
    def run_all(self) -> bool:
        """Run all smoke tests."""
        print("🔥 Running Smoke Tests for Blucommand\n")
        print("=" * 60)
        
        # Discovery and Status
        self.test("discover", self.test_discover)
        self.test("status (all)", self.test_status_all)
        self.test("status (filtered)", self.test_status_filtered)
        self.test("status (JSON)", self.test_status_json)
        
        # Volume Control
        self.test("volume (list)", self.test_volume_list)
        self.test("volume (set)", self.test_volume_set)
        self.test("volume (increment)", self.test_volume_increment)
        self.test("volume (decrement)", self.test_volume_decrement)
        self.test("volume (mute)", self.test_volume_mute)
        self.test("volume (unmute)", self.test_volume_unmute)
        self.test("volume (reset)", self.test_volume_reset)
        
        # Playback Control
        self.test("play", self.test_play)
        self.test("pause", self.test_pause)
        self.test("stop", self.test_stop)
        self.test("skip", self.test_skip)
        self.test("previous", self.test_previous)
        self.test("toggle", self.test_toggle)
        
        # Queue Management
        self.test("queue (show)", self.test_queue_show)
        self.test("queue (clear)", self.test_queue_clear)
        self.test("queue (move)", self.test_queue_move)
        
        # Input Management
        self.test("inputs (list)", self.test_inputs_list)
        self.test("inputs (set)", self.test_inputs_set)
        
        # Bluetooth
        self.test("bluetooth (get)", self.test_bluetooth_get)
        self.test("bluetooth (set)", self.test_bluetooth_set)
        
        # Presets
        self.test("presets (list)", self.test_presets_list)
        self.test("presets (play)", self.test_presets_play)
        
        # Sync Groups
        self.test("sync (create)", self.test_sync_create)
        self.test("sync (break)", self.test_sync_break)
        self.test("sync (list)", self.test_sync_list)
        
        # System
        self.test("reboot", self.test_reboot)
        self.test("diagnose", self.test_diagnose)
        
        # Help
        self.test("help", self.test_help)
        
        # Summary
        print("\n" + "=" * 60)
        print(f"\n✅ Passed: {self.passed}")
        print(f"❌ Failed: {self.failed}")
        
        if self.errors:
            print("\nErrors:")
            for name, error in self.errors:
                print(f"  - {name}: {error}")
        
        return self.failed == 0


def main() -> None:
    """Main entry point."""
    tester = SmokeTest()
    with network_guard():
        success = tester.run_all()
    if _BLOCKED:
        print(f"\n❌ Blocked network or program use: {', '.join(sorted(set(_BLOCKED)))}")
        success = False
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

