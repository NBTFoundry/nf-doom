#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the nbt-doom host binary and its .nbt package."""

import fcntl
import os
from pathlib import Path
import re
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = Path(os.environ.get("NBT_BUILD_DIR", "build"))
MGR_DIR = Path(os.environ.get("NBT_MGR_DIR", Path(__file__).resolve().parents[2] / "manager"))
HOST_BIN = BUILD_DIR / "nbt-doom-host"


class NbtDoomIntegrationTest(unittest.TestCase):
    def test_check_mode_ready_and_lease(self):
        self.assertTrue(HOST_BIN.exists(), f"missing {HOST_BIN}")
        with tempfile.TemporaryDirectory() as td:
            lease_path = Path(td) / "lease"
            lease_fd = os.open(lease_path, os.O_CREAT | os.O_RDWR, 0o600)
            rfd, wfd = os.pipe()
            proc = None
            try:
                os.set_inheritable(lease_fd, True)
                os.set_inheritable(wfd, True)
                env = dict(os.environ)
                env["NBT_LAUNCH"] = "check"
                env["NBT_DATA_DIR"] = td
                proc = subprocess.Popen(
                    [str(HOST_BIN), "--ready-fd", str(wfd), "--lease-fd", str(lease_fd)],
                    pass_fds=(wfd, lease_fd),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                os.close(wfd)
                wfd = -1
                readable, _, _ = select.select([rfd], [], [], 5.0)
                first = os.read(rfd, 16) if readable else b""
                self.assertTrue(first.startswith(b"R"), f"expected initial R, got {first!r}")
                # Check mode must keep lease and emit heartbeats until SIGTERM.
                time.sleep(1.3)
                self.assertIsNone(proc.poll(), "check mode exited early before manager stop")
                readable2, _, _ = select.select([rfd], [], [], 2.0)
                more = os.read(rfd, 16) if readable2 else b""
                self.assertTrue((first + more).count(b"R") >= 2, f"missing heartbeat: {(first + more)!r}")
                proc.terminate()
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err.decode(errors="replace"))
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if wfd >= 0:
                    os.close(wfd)
                os.close(rfd)
                os.close(lease_fd)

    def test_exclusive_lease_conflict_fails(self):
        with tempfile.TemporaryDirectory() as td:
            lease_path = Path(td) / "lease"
            lease_fd = os.open(lease_path, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.lockf(lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rfd, wfd = os.pipe()
            try:
                os.set_inheritable(lease_fd, True)
                os.set_inheritable(wfd, True)
                env = dict(os.environ)
                env["NBT_LAUNCH"] = "check"
                proc = subprocess.run(
                    [str(HOST_BIN), "--ready-fd", str(wfd), "--lease-fd", str(lease_fd)],
                    pass_fds=(wfd, lease_fd),
                    env=env,
                    capture_output=True,
                    timeout=10,
                )
                os.close(wfd)
                wfd = -1
                ready = os.read(rfd, 16)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(ready, b"")
            finally:
                if wfd >= 0:
                    os.close(wfd)
                os.close(rfd)
                os.close(lease_fd)

    def test_invalid_ready_fd_rejected(self):
        proc = subprocess.run(
            [str(HOST_BIN), "--ready-fd", "2", "--lease-fd", "4"],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 2)

    def _run_xvfb_launch(self, sound_on):
        r_disp, w_disp = os.pipe()
        os.set_inheritable(w_disp, True)
        xvfb = subprocess.Popen(
            ["Xvfb", "-displayfd", str(w_disp), "-screen", "0", "800x480x24"],
            pass_fds=(w_disp,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        os.close(w_disp)
        try:
            disp = os.read(r_disp, 32).decode().strip()
        finally:
            os.close(r_disp)
        self.assertTrue(disp.isdigit(), f"unexpected Xvfb display: {disp!r}")

        with tempfile.TemporaryDirectory() as td:
            lease_path = Path(td) / "lease"
            lease_fd = os.open(lease_path, os.O_CREAT | os.O_RDWR, 0o600)
            rfd, wfd = os.pipe()
            pad_host, pad_child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
            pad_host.setblocking(False)
            pad_child.setblocking(False)
            os.set_inheritable(pad_child.fileno(), True)
            proc = None
            try:
                os.set_inheritable(lease_fd, True)
                os.set_inheritable(wfd, True)
                env = dict(os.environ)
                env["DISPLAY"] = f":{disp}"
                env["NBT_LAUNCH"] = "user"
                env["NBT_DATA_DIR"] = td
                env["NBT_NO_AUDIO"] = "1"
                env["NBT_SETTING_SOUND"] = "on" if sound_on else "off"
                env["NBT_SETTING_DEBUG_LOG"] = "on"
                env["NBT_BRIDGE_CAPS"] = "gamepad"
                env["NBT_GAMEPAD_FD"] = str(pad_child.fileno())
                env["LIBGL_ALWAYS_SOFTWARE"] = "1"
                # Neutral state + Menu tap over the live gamepad socket.
                pad_host.send(struct.pack("<IIBBhhhhHH", 1, 0, 1, 0, 0, 0, 0, 0, 0, 0))
                pad_host.send(struct.pack("<IIBBhhhhHH", 2, 0x0080, 1, 0, 0, 0, 0, 0, 0, 0))
                pad_host.send(struct.pack("<IIBBhhhhHH", 3, 0, 1, 0, 0, 0, 0, 0, 0, 0))
                proc = subprocess.Popen(
                    [
                        str(HOST_BIN),
                        "--ready-fd",
                        str(wfd),
                        "--lease-fd",
                        str(lease_fd),
                    ],
                    pass_fds=(wfd, lease_fd, pad_child.fileno()),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                os.close(wfd)
                wfd = -1
                pad_child.close()
                readable, _, _ = select.select([rfd], [], [], 10.0)
                ready = os.read(rfd, 16) if readable else b""
                self.assertEqual(ready, b"R", "failed to signal ready under Xvfb")

                # Allow Doom either to run frames (when doom1.wad is embedded)
                # or exit cleanly via I_Error on missing IWAD.
                time.sleep(0.8)
                has_wad = (Path(__file__).resolve().parent.parent / "assets" / "doom1.wad").exists()
                rc = proc.poll()
                if has_wad and rc is not None:
                    out, err = proc.communicate(timeout=5)
                    self.fail(
                        f"Doom exited early ({rc}) despite embedded doom1.wad:\n"
                        f"{err.decode(errors='replace')}"
                    )
                if rc is None:
                    proc.terminate()
                    out, err = proc.communicate(timeout=10)
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"clean SIGTERM exit failed: {err.decode(errors='replace')}",
                    )
                    # Doom logs to stderr only: the manager keeps it as the app's log.
                    self.assertFalse((Path(td) / "doom.log").exists())
                    log_text = err.decode(errors="replace")
                    if sound_on:
                        self.assertIn("I_InitSound rate=", log_text)
                    else:
                        self.assertIn("I_InitSound skipped (nosound)", log_text)
                    self.assertIn("[doom][dbg]", log_text)
                    self.assertRegex(log_text, r"gamepad_fd=\d+")
                    self.assertNotIn("gamepad_fd=-1", log_text)
                    self.assertIn("stage: running", log_text)
                    self.assertIn("I_SafeExit rc=0", log_text)
                else:
                    out, err = proc.communicate(timeout=5)
                    self.assertNotEqual(rc, 0)
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if wfd >= 0:
                    os.close(wfd)
                os.close(rfd)
                os.close(lease_fd)
                pad_host.close()
                if pad_child.fileno() >= 0:
                    pad_child.close()
                xvfb.terminate()
                xvfb.wait(timeout=5)
                if xvfb.stderr:
                    xvfb.stderr.close()

    def test_xvfb_egl_initialization_and_launch(self):
        if shutil.which("Xvfb") is None:
            self.skipTest("Xvfb unavailable")
        self._run_xvfb_launch(sound_on=False)
        self._run_xvfb_launch(sound_on=True)

    def _cpu_frame_sizes(self, show_fps):
        """Frame sizes the desktop's CPU-only window (NBT_VIDEO_CPU, the
        original NBT's path) showed in about two seconds of the demo loop."""
        r_disp, w_disp = os.pipe()
        os.set_inheritable(w_disp, True)
        xvfb = subprocess.Popen(
            ["Xvfb", "-displayfd", str(w_disp), "-screen", "0", "1280x480x24"],
            pass_fds=(w_disp,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(w_disp)
        proc = None
        try:
            disp = os.read(r_disp, 32).decode().strip()
            os.close(r_disp)
            with tempfile.TemporaryDirectory() as td:
                env = dict(os.environ)
                env.update(
                    DISPLAY=f":{disp}",
                    NBT_LAUNCH="user",
                    NBT_DATA_DIR=td,
                    NBT_NO_AUDIO="1",
                    NBT_SETTING_SOUND="off",
                    NBT_SETTING_SHOW_FPS="on" if show_fps else "off",
                    NBT_VIDEO_CPU="1280x480",
                    NBT_VIDEO_CPU_LOG="1",
                )
                proc = subprocess.Popen(
                    [str(HOST_BIN)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
                )
                time.sleep(2.0)
                self.assertIsNone(proc.poll(), "Doom exited early in the CPU window")
                proc.terminate()
                _, err = proc.communicate(timeout=10)
                log = err.decode(errors="replace")
                self.assertIn("video: frames drawn by the CPU, 640x240", log)
                # Frame 1 is the window's own black one, at its opening.
                return re.findall(r"video: cpu frame (?!1 )\d+ (\d+x\d+) sum", log)
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            xvfb.terminate()
            xvfb.wait(timeout=5)

    def test_cpu_window_frames_and_fps_badge(self):
        """The original NBT's path: PrBoom+'s 640x240 frames go to the display
        as they are (shown at x2, no copy); with Show FPS the counter goes over
        them, in a 1280x480 frame (Window::present_over)."""
        if shutil.which("Xvfb") is None:
            self.skipTest("Xvfb unavailable")
        if not (ROOT / "assets" / "doom1.wad").exists():
            self.skipTest("no doom1.wad to play the demo loop")
        plain = self._cpu_frame_sizes(show_fps=False)
        self.assertGreater(len(plain), 10)
        self.assertEqual(set(plain), {"640x240"})
        badge = self._cpu_frame_sizes(show_fps=True)
        self.assertGreater(len(badge), 10)
        self.assertIn("1280x480", set(badge))
        self.assertTrue(set(badge) <= {"640x240", "1280x480"}, set(badge))

    def test_package_and_verify(self):
        """The package carries the guest (bridge 1.7, runner): a stand-in
        guest with the SDK's NBT ABI note, packed from release/package.args."""
        package_py = MGR_DIR / "tools" / "package.py"
        verify_bin = MGR_DIR / "build" / "nbt-verify"
        if not package_py.exists() or not verify_bin.exists():
            self.skipTest("the manager's tools/package.py or build/nbt-verify is missing")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            priv = td_path / "app.key"
            pub = td_path / "app.pub"
            out_nbt = td_path / "doom-1.0.0.nbt"
            guest = td_path / "stand-in.guest"
            note = struct.pack("<III", 4, 12, 1) + b"NBT\0" + struct.pack("<III", 1, 1, 2)
            elf = bytearray(52)
            elf[:7] = b"\x7fELF\x01\x01\x01"
            struct.pack_into("<HHI", elf, 16, 2, 40, 1)
            struct.pack_into("<I", elf, 28, 52)
            struct.pack_into("<HHH", elf, 40, 52, 32, 1)
            phdr = struct.pack("<IIIIIIII", 4, 84, 0, 0, len(note), len(note), 4, 4)
            guest.write_bytes(bytes(elf) + phdr + note)
            subprocess.run(
                ["openssl", "genrsa", "-out", str(priv), "3072"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["openssl", "rsa", "-in", str(priv), "-pubout", "-out", str(pub)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "python3",
                    str(package_py),
                    "@" + str(ROOT / "release" / "package.args"),
                    "--version",
                    "1.0.0",
                    "--sequence",
                    "1",
                    "--key",
                    str(priv),
                    "--output",
                    str(out_nbt),
                    str(guest),
                ],
                check=True,
                capture_output=True,
            )
            v = subprocess.run(
                [str(verify_bin), str(out_nbt), str(pub), "doom", "nbt_6.5_armv7"],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("app=doom\n", v.stdout)
            self.assertIn("bridge=1.7\n", v.stdout)
            self.assertIn("bridge-uses=show,controller,runner\n", v.stdout)
            self.assertIn("bridge-optional=status,live-settings,gamepad\n", v.stdout)
            self.assertNotIn("bridge-most", v.stdout)
            raw = out_nbt.read_bytes()
            mlen = int.from_bytes(raw[8:12], "big")
            manifest = raw[24 : 24 + mlen].decode("ascii")
            self.assertNotIn("setting=aspect|", manifest)
            self.assertIn("setting=debug_log|Debug log|off|off,on\n", manifest)
            # What the phone app shows before an install: upstream's version, project
            # and licence, then text.
            self.assertRegex(manifest, r"\nproperty=PrBoom\+\|[0-9.]+\n")
            self.assertIn("property=Project|PrBoom+ (https://github.com/coelckers/prboom-plus)\n", manifest)
            self.assertIn("property=Licence|GPL-2.0-or-later\n", manifest)
            self.assertIn("\ntext=\n", manifest)


if __name__ == "__main__":
    unittest.main()
