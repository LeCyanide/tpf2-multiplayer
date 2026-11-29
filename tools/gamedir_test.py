"""Self-check for gamedir.py: fake Steam root + second library in a temp dir."""
import os, sys, tempfile
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gamedir

with tempfile.TemporaryDirectory() as t:
    steam, lib = os.path.join(t, "Steam"), os.path.join(t, "Lib2")
    game = os.path.join(lib, "steamapps", "common", "Transport Fever 2")
    os.makedirs(os.path.join(steam, "steamapps")); os.makedirs(game)
    open(os.path.join(game, gamedir.EXE), "w").close()
    with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), "w") as f:
        f.write('"libraryfolders"\n{\n"0"\n{\n"path"\t\t"%s"\n}\n"1"\n{\n"path"\t\t"%s"\n}\n}\n'
                % (steam.replace("\\", "\\\\"), lib.replace("\\", "\\\\")))
    gamedir._steam_roots = lambda: [steam]
    os.environ.pop("TPF2_GAME_DIR", None)
    assert gamedir.game_dir() == game, gamedir.game_dir()
    assert gamedir.workshop_dir() == os.path.join(lib, "steamapps", "workshop", "content", gamedir.APPID)
    os.environ["TPF2_GAME_DIR"] = "override-dir"
    assert gamedir.game_dir() == "override-dir"
    del os.environ["TPF2_GAME_DIR"]
    gamedir._steam_roots = lambda: [os.path.join(t, "none")]
    try:
        gamedir.game_dir(); raise AssertionError("expected SystemExit")
    except SystemExit as e:
        assert "TPF2_GAME_DIR" in str(e)
print("gamedir ok")
