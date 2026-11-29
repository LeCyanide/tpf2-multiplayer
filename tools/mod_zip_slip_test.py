"""Zip-slip protection for a received mod, through both unpackers.

install_mod_zip and install_mod_zips used to each carry a copy of the path
check. They now share _zip_entries_safe. These cases lock that check: a `..`
component, a Windows-style backslash, a drive prefix (which realpath on Linux
would otherwise allow), an absolute path, and a symlink inside the unpack
directory (which the textual check would otherwise allow).

    python tools/mod_zip_slip_test.py
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "netpunch"))

import modshare  # noqa: E402


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(zipfile.ZipInfo(name), data)
    return buf.getvalue()


_SAFE = [
    ("mod.lua", b"function data() return {} end"),
    ("res/scripts/x.lua", b"return 1"),
]


class ZipSlip(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.mods = os.path.join(self.root, "mods")
        os.makedirs(self.mods)
        self._real_target = modshare.install_target
        modshare.install_target = lambda mid, ver: os.path.join(
            self.mods, modshare.mod_folder_name(mid, ver))

    def tearDown(self):
        modshare.install_target = self._real_target
        shutil.rmtree(self.root, ignore_errors=True)

    def _assert_refused(self, data):
        target = modshare.install_target("slipmod", 1)
        status, path = modshare.install_mod_zip(data, "slipmod", 1)
        self.assertEqual(status, "failed")
        self.assertIsNone(path)
        batch = modshare.install_mod_zips([(data, "slipmod", 1)], threads=2)
        self.assertEqual(batch[modshare.mod_folder_name("slipmod", 1)], ("failed", None))
        self.assertFalse(os.path.exists(target))
        self.assertFalse(os.path.exists(target + ".mp_incoming"))
        self.assertFalse(os.path.exists(os.path.join(self.mods, "evil.lua")))
        for dirpath, _dirs, files in os.walk(self.root):
            for fn in files:
                with open(os.path.join(dirpath, fn), "rb") as f:
                    self.assertNotIn(b"pwned", f.read())

    def test_safe_zip_installs_through_both_unpackers(self):
        data = _zip(_SAFE)
        status, path = modshare.install_mod_zip(data, "slipmod", 1)
        self.assertEqual(status, "installed")
        with open(os.path.join(path, "res", "scripts", "x.lua"), "rb") as f:
            self.assertEqual(f.read(), b"return 1")
        shutil.rmtree(path)
        batch = modshare.install_mod_zips([(data, "slipmod", 1)], threads=2)
        status, path = batch[modshare.mod_folder_name("slipmod", 1)]
        self.assertEqual(status, "installed")
        self.assertTrue(os.path.isfile(os.path.join(path, "mod.lua")))

    def test_dotdot_is_refused(self):
        self._assert_refused(_zip([("mod.lua", b"ok"), ("../evil.lua", b"pwned")]))
        self._assert_refused(_zip([("mod.lua", b"ok"), ("foo/../../evil.lua", b"pwned")]))

    def test_backslash_dotdot_is_refused(self):
        # A zip built on Windows separates with backslash. Without rewriting
        # those to '/', the `..` component check does not see them.
        self._assert_refused(_zip([("mod.lua", b"ok"), ("..\\evil.lua", b"pwned")]))

    def test_absolute_and_drive_prefix_are_refused(self):
        absolute = os.path.join(self.root, "escaped.lua")
        self._assert_refused(_zip([("mod.lua", b"ok"), (absolute, b"pwned")]))
        # On Linux realpath would keep `C:/evil.lua` under the unpack dir
        # (`C:` is just a directory name). The textual check has to refuse it.
        self._assert_refused(_zip([("mod.lua", b"ok"), ("C:/evil.lua", b"pwned")]))

    def test_symlink_escape_is_refused_by_the_realpath_check(self):
        # `link/evil.lua` has no `..`, no drive prefix and is not absolute.
        # realpath is what notices that `link` points outside the unpack dir.
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        tmp = os.path.join(self.root, "tmp")
        os.makedirs(tmp)
        try:
            os.symlink(outside, os.path.join(tmp, "link"))
        except OSError as e:          # Windows without Developer Mode or admin
            self.skipTest(f"cannot make a symlink here: {e}")
        data = _zip([("mod.lua", b"ok"), ("link/evil.lua", b"pwned")])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            with self.assertRaises(ValueError) as raised:
                modshare._zip_entries_safe(z, tmp)
        self.assertIn("escapes", str(raised.exception))
        self.assertFalse(os.path.exists(os.path.join(outside, "evil.lua")))


if __name__ == "__main__":
    unittest.main()
