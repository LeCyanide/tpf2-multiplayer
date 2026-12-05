"""Byte offsets for the inject reader, on Lua 5.2.

CM.readFrom (mod/.../mp/io.lua) used to open the inject file in text mode and
advance its saved offset by #data. On Windows that translation turns CRLF
into LF, so the offset lands one byte short per line and the next poll
re-reads the tail of the burst. A 15-line burst replayed "UYLINE 179428"
from "VBUYLINE 179428"; a 20-line burst replayed "NE 183308 178206 0" from
"VLINE 183308 178206 0" (playtest of 2026-11-30). When the line count reaches
the last line's bytes plus CRLF, that whole line is executed again.

This loads the real io.lua and inject.lua. Linux Lua (and lupa here) does not
translate CRLF in text mode, so a naive test of io.open(..., "r") would pass
even with the old offset math. The harness therefore emulates that translation
itself: an open without "b" returns LF-translated data while seek stays on the
file's bytes. The fixed reader opens "rb", so it never takes that path. A
revert to "r" makes the second poll see the tail again and this test fails.

    python tools/inject_crlf_offset_test.py
"""
import os
import re
import sys
import tempfile

import lupa.lua52 as lupa

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MP = os.path.join(REPO, "mod", "mp_lockstep_1", "res", "scripts", "mp")
IO_SRC = open(os.path.join(MP, "io.lua"), encoding="utf-8").read()
INJ_SRC = open(os.path.join(MP, "inject.lua"), encoding="utf-8").read()

fails = []

# Playtest fragments. Lengths are what make a burst of that many CRLF lines
# re-read exactly this tail under the old text-mode offset.
VBUYLINE = "VBUYLINE 179428"          # 15 bytes of content; 15-line tail
VLINE = "VLINE 183308 178206 0"       # 21 bytes of content; 20-line tail


def check(name, cond, extra=""):
    if not isinstance(extra, str):
        extra = str(extra)
    print(("ok   " if cond else "FAIL ") + name + (("  (" + extra + ")") if extra and not cond else ""))
    if not cond:
        fails.append(name)


def setdates(start, n):
    lines = [f"SETDATE {start + i}" for i in range(n)]
    width = len(lines[0])
    assert len({len(s) for s in lines}) == 1, "padding lines must be one width"
    return lines, width


def encode(lines, ending):
    return b"".join(s.encode("ascii") + ending for s in lines)


def text_mode_tail(payload):
    """Bytes the next poll would re-read if the offset advanced by translated length.

    Only a prefix that ends on LF is consumed. Each CRLF in it makes #data one
    byte short of the file, and the next seek starts that many bytes earlier.
    """
    cut = payload.rfind(b"\n")
    if cut < 0:
        return b""
    consumed = payload[:cut + 1]
    short = consumed.count(b"\r\n")
    if short <= 0:
        return b""
    return consumed[-short:]


def split_lines(data):
    return re.findall(r"[^\r\n]+", data)


def problem_lines(logs):
    hits = [ln for ln in logs.splitlines()
            if "unparsed" in ln or "UYLINE" in ln or "NE 183308" in ln or "dispatch error" in ln]
    return "\n".join(hits) if hits else logs[-200:]


def runtime(path):
    L = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = L.globals()
    g.IO_SRC = IO_SRC
    g.INJ_SRC = INJ_SRC
    g.INJECT = path.replace("\\", "/")
    return L.execute(r'''
local realOpen = io.open
-- Windows text mode, emulated because this Lua does not translate CRLF.
-- seek reports the file's bytes (fseek of a raw offset; ftell at SEEK_END
-- with an empty buffer is the byte size). read("*a") turns each CRLF into LF,
-- which is the length CM.readFrom used to add to the offset. "rb" is the real
-- file, untranslated.
io.open = function(path, mode)
  mode = mode or "r"
  if mode:find("b", 1, true) or mode:find("[wa]", 1) then
    return realOpen(path, mode)
  end
  local f, err = realOpen(path, "rb")
  if not f then return nil, err end
  return {
    close = function() return f:close() end,
    seek = function(_, whence, off) return f:seek(whence or "cur", off) end,
    read = function(_, fmt)
      if fmt ~= "*a" and fmt ~= "*all" then
        error("text-mode emulation only implements *a, got " .. tostring(fmt))
      end
      local raw = f:read("*a") or ""
      return (raw:gsub("\r\n", "\n"))
    end,
  }
end

local seen, vlines, logs = {}, {}, {}
local function sink()
  return setmetatable({}, { __index = function() return sink() end, __call = function() return nil end })
end
api = sink()
game = sink()
local K = { INJECT_FILE = INJECT, INSTANCE = "a", PEER = "b" }
local CM = { peerSeen = true, injectOffset = 0, ticks = 0, actionsHeld = {}, actionsOff = false }
function CM.gameTime() return 100 end
function CM.scheduleLocal(op, args)
  local v = ""
  if op == "SETDATE" then v = args.jdn
  elseif op == "CALSPEED" then v = args.ms end
  seen[#seen + 1] = op .. " " .. tostring(v)
end
function CM.deferVehCap(e)
  vlines[#vlines + 1] = string.format("%s %s %s %s", tostring(e.kind), tostring(e.id), tostring(e.line), tostring(e.stop))
end
local log = function(s) logs[#logs + 1] = s end
assert(load(IO_SRC, "@io.lua"))()(CM, K, log)
assert(load(INJ_SRC, "@inject.lua"))()(CM, K, log)
local H = { CM = CM }
function H.poll() CM.pollInject() end
function H.readAt(off)
  local data, newOff = CM.readFrom(INJECT, off)
  return data or "", newOff
end
function H.textRead()
  local f = io.open(INJECT, "r")
  local size = f:seek("end")
  f:seek("set", 0)
  local data = f:read("*a") or ""
  f:close()
  return data, size
end
function H.seen() return table.concat(seen, "\n") end
function H.vlines() return table.concat(vlines, "\n") end
function H.logs() return table.concat(logs, "\n") end
function H.offset() return CM.injectOffset end
return H
''')


def new_file():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "lockstep_inject_a.txt")
    open(path, "wb").close()
    return path


def append(path, blob):
    with open(path, "ab") as f:
        f.write(blob)


def size(path):
    return os.path.getsize(path)


def main():
    # Geometry of the old bug, independent of Lua. These are the bursts the
    # playtest hit, plus one sized so the re-read is a whole command.
    width = len("SETDATE 10001")
    full, got = setdates(10001, width + 2)
    check("SETDATE padding is one width", got == width, f"{got} vs {width}")
    check("full-line burst: line count is the last line plus CRLF",
          len(full) == width + 2 and len(full) == len(full[0]) + 2, f"n={len(full)} width={width}")
    full_raw = encode(full, b"\r\n")
    check("full-line burst: old text mode re-reads the whole last line",
          text_mode_tail(full_raw) == (full[-1] + "\r\n").encode("ascii"),
          text_mode_tail(full_raw))

    buy_pad, _ = setdates(11001, 14)
    buy_lines = buy_pad + [VBUYLINE]
    check("VBUYLINE burst is 15 lines", len(buy_lines) == 15 and len(VBUYLINE) == 15)
    check("VBUYLINE burst: old text mode re-reads UYLINE 179428",
          text_mode_tail(encode(buy_lines, b"\r\n")) == b"UYLINE 179428\r\n")

    vpad, _ = setdates(12001, 19)
    vlines = vpad + [VLINE]
    check("VLINE burst is 20 lines", len(vlines) == 20 and len(VLINE) == 21)
    check("VLINE burst: old text mode re-reads NE 183308 178206 0",
          text_mode_tail(encode(vlines, b"\r\n")) == b"NE 183308 178206 0\r\n")

    lf_raw = encode(full, b"\n")
    check("LF burst: text mode has nothing to re-read", text_mode_tail(lf_raw) == b"")

    # The emulator really does translate, and the real reader does not.
    path = new_file()
    append(path, full_raw)
    H = runtime(path)
    text, text_size = H.textRead()
    check("emulator: text read is one byte short per CRLF",
          text == full_raw.replace(b"\r\n", b"\n").decode("ascii") and int(text_size) == len(full_raw),
          f"len {len(text)} size {text_size} file {len(full_raw)}")
    data, off = H.readAt(0)
    check("readFrom keeps the CR and the byte length",
          "\r\n" in data and split_lines(data) == full and int(off) == len(full_raw),
          f"off {off} file {len(full_raw)} head {data[:40]!r}")
    again, off2 = H.readAt(off)
    check("readFrom at the byte end returns nothing", again == "" and int(off2) == len(full_raw))

    # Two successive CRLF appends. The second read is exactly the second append.
    second, _ = setdates(20001, len(full))
    second_raw = encode(second, b"\r\n")
    append(path, second_raw)
    data2, off3 = H.readAt(off)
    check("second CRLF append is read exactly once, with no tail of the first",
          split_lines(data2) == second and int(off3) == len(full_raw) + len(second_raw),
          f"lines {len(split_lines(data2))} off {off3}")
    check("second read does not contain the previous last line",
          full[-1] not in split_lines(data2))

    # Same bytes, LF. Offsets still match the file.
    path = new_file()
    H = runtime(path)
    append(path, lf_raw)
    data, off = H.readAt(0)
    check("LF burst: one read, byte offset",
          split_lines(data) == full and "\r" not in data and int(off) == len(lf_raw))
    append(path, encode(second, b"\n"))
    data2, off2 = H.readAt(off)
    check("second LF append is exactly the new lines",
          split_lines(data2) == second and int(off2) == size(path))

    # Partial trailing line (writer mid-append), then the rest of it plus a new line.
    path = new_file()
    H = runtime(path)
    partial = b"SETDATE 30001"
    append(path, full_raw + partial)
    data, off = H.readAt(0)
    check("partial tail is not consumed",
          split_lines(data) == full and int(off) == len(full_raw) and int(off) < size(path),
          f"off {off} size {size(path)}")
    rest = b"\r\n" + encode(["SETDATE 30002"], b"\r\n")
    append(path, rest)
    data2, off2 = H.readAt(off)
    check("completed partial line and the line after it are read once",
          split_lines(data2) == ["SETDATE 30001", "SETDATE 30002"] and int(off2) == size(path),
          split_lines(data2))

    # eventsOffset starts at -1 ("seek to end"). Same reader, so a CRLF file
    # primed that way must land on the byte size and then see only new lines.
    data, off = H.readAt(-1)
    check("negative offset primes to the byte size and reads nothing",
          data == "" and int(off) == size(path))
    newer = encode(["SETDATE 30003"], b"\r\n")
    append(path, newer)
    data2, off2 = H.readAt(off)
    check("after priming, only the new CRLF line is read",
          split_lines(data2) == ["SETDATE 30003"] and int(off2) == size(path))

    # pollInject: every command once, including an idle poll between the appends
    # (that idle poll is where the old offset re-ran the last line).
    def drive(first, second_lines, ending, label):
        path = new_file()
        H = runtime(path)
        append(path, encode(first, ending))
        H.poll()
        mid = H.seen()
        H.poll()
        idle = H.seen()
        append(path, encode(second_lines, ending))
        H.poll()
        final = H.seen()
        logs = H.logs()
        scheduled = [ln for ln in first + second_lines if ln.startswith("SETDATE ")]
        want = "\n".join(scheduled)
        check(f"{label}: each SETDATE scheduled once", final == want, final[-180:])
        gained = [ln for ln in idle.splitlines() if ln not in mid.splitlines()] if idle != mid else []
        check(f"{label}: idle poll added nothing",
              idle == mid and mid.count("\n") + (1 if mid else 0) == len([ln for ln in first if ln.startswith("SETDATE ")]),
              "idle gained: " + ", ".join(gained))
        check(f"{label}: no unparsed fragment", "unparsed" not in logs and "UYLINE" not in logs and "NE 183308" not in logs, problem_lines(logs))
        check(f"{label}: offset is the byte size", int(H.offset()) == size(path), f"{H.offset()} vs {size(path)}")
        check(f"{label}: no dispatch error", "dispatch error" not in logs, problem_lines(logs))
        return H

    drive(full, second, b"\r\n", "CRLF full line")
    drive(full, second, b"\n", "LF full line")

    path = new_file()
    H = runtime(path)
    append(path, encode(buy_lines, b"\r\n"))
    H.poll()
    H.poll()
    append(path, encode(second, b"\r\n"))
    H.poll()
    dates = [ln for ln in buy_lines + second if ln.startswith("SETDATE ")]
    check("CRLF VBUYLINE burst: commands once, fragment not reparsed",
          H.seen() == "\n".join(dates) and "unparsed" not in H.logs() and "UYLINE" not in H.logs(),
          problem_lines(H.logs()))
    check("CRLF VBUYLINE burst: offset is the byte size", int(H.offset()) == size(path))

    path = new_file()
    H = runtime(path)
    append(path, encode(vlines, b"\r\n"))
    H.poll()
    idle_v = H.vlines()
    H.poll()
    append(path, encode(setdates(13001, 4)[0], b"\r\n"))
    H.poll()
    check("CRLF VLINE burst: the line assign is deferred once",
          H.vlines() == "VLINE 183308 178206 0" and idle_v == H.vlines(), H.vlines())
    check("CRLF VLINE burst: no NE fragment",
          "unparsed" not in H.logs() and "NE 183308" not in H.logs(), problem_lines(H.logs()))
    check("CRLF VLINE burst: offset is the byte size", int(H.offset()) == size(path))

    # Partial line through the real poll, after a burst large enough that the
    # old offset would re-run the last complete command on the idle poll.
    path = new_file()
    H = runtime(path)
    partial_cmd = "SETDATE 31003"
    append(path, encode(full, b"\r\n") + partial_cmd.encode("ascii"))
    H.poll()
    mid = H.seen()
    check("poll leaves a partial SETDATE unscheduled", mid == "\n".join(full), mid)
    H.poll()
    check("idle poll after a partial tail does not re-run the last command", H.seen() == mid, H.seen())
    held = int(H.offset())
    append(path, b"\r\n" + encode(["SETDATE 31004"], b"\r\n"))
    H.poll()
    H.poll()
    want = "\n".join(full + [partial_cmd, "SETDATE 31004"])
    check("poll runs the completed line once and not the partial early",
          H.seen() == want and int(H.offset()) == size(path) and int(H.offset()) > held,
          H.seen())

    print(f"\n{len(fails)} failed" if fails else "\nall passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
