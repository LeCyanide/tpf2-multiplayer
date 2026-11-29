"""Where Transport Fever 2 is installed (stdlib only; read-only).

game_dir()     -> the folder holding TransportFever2.exe
workshop_dir() -> <library>/steamapps/workshop/content/1066780 (may not exist)
Order: env TPF2_GAME_DIR, then every Steam library (registry + libraryfolders.vdf).
Raises SystemExit with a clear message when the game is not found.
"""
import os
import re
import sys

APPID = "1066780"
EXE = "TransportFever2.exe"


def _steam_roots():
    out = []
    try:
        import winreg
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    out.append(winreg.QueryValueEx(k, val)[0])
            except OSError:
                pass
    except ImportError:
        pass
    out.append(r"C:\Program Files (x86)\Steam")
    return out


def _libraries(root):
    libs = [root]
    for vdf in (os.path.join(root, "steamapps", "libraryfolders.vdf"),
                os.path.join(root, "config", "libraryfolders.vdf")):
        try:
            with open(vdf, encoding="utf-8", errors="replace") as f:
                libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
    return libs


def _find(env=None):
    env = os.environ if env is None else env
    g = env.get("TPF2_GAME_DIR")
    if g:
        return g
    for root in _steam_roots():
        for lib in _libraries(root):
            g = os.path.join(lib, "steamapps", "common", "Transport Fever 2")
            if os.path.isfile(os.path.join(g, EXE)):
                return g
    raise SystemExit("Transport Fever 2 not found: set TPF2_GAME_DIR to its folder "
                     "(the one containing TransportFever2.exe).")


def game_dir():
    return _find()


def workshop_dir():
    # <lib>/steamapps/common/Transport Fever 2 -> <lib>/steamapps/workshop/content/<appid>
    steamapps = os.path.dirname(os.path.dirname(game_dir()))
    return os.path.join(steamapps, "workshop", "content", APPID)
