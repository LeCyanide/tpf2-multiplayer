# Desync investigation: playtest of 2026-11-30 (live join)

Status: **analysed from the host's logs only; root cause probable, not yet confirmed by a test.**
Written 2026-12-04. Mod version in the logs: **0.7.1.100**, which is `origin/dev`
(`63068f0`, 2026-11-29), not `main` (0.7.1.7). **All code references below are to `origin/dev`.**

Files in this folder:

| file | what |
|---|---|
| `README.md` | this report: findings, evidence, open questions, next steps |
| `log-excerpts.txt` | the log lines the findings rest on (host only, names and addresses removed) |
| [`../../../tools/desync_triage.py`](../../../tools/desync_triage.py) | prints the same key lines from any logs folder or zip: `python tools/desync_triage.py <folder-or-zip>` |

The raw logs are not in the repository: they contain IP addresses, the Windows user
folder and Steam ids. Ask the owner for them if `log-excerpts.txt` is not enough.

---

## 1. Summary

1. **The network was not the cause.** In about 1 h 40 min of play there were 3 `!! LATE` lines,
   all after the worlds had already split. There were 0 `NACK ... GAVE UP` and one gap hold of
   1 tick.
2. **Most probable cause: the joiner came in by *live join*.** The host's world kept running from
   memory and only the joiner loaded a save. That save was taken at game time 4818.4. The first
   difference showed up about 170 game units later: the company wallets at t=4992. People counts,
   vehicle positions (t≈8500), town buildings and edges followed. The host had the native
   order-canonicalisation patch installed (`[hotjoinorder] installed`). Even so, the worlds split.
   This matches what `docs/re/HOTJOIN_ORDER.md` already measured: a retained host world still
   diverges from a loaded one in a busy world after ~120-280 game units, and the last row of that
   table has no result.
3. **Separate bug found on the way:** on Windows, the mod re-reads the tail of its own inject file.
   This printed 10 `inject: unparsed line: <fragment>` lines in the session. It did not cause this
   desync, but in a large enough burst it can process a player's action twice. See section 5.

## 2. Session facts

| item | value | source |
|---|---|---|
| players | 2: host = letter `a` (company co1), joiner = letter `b` (company co3) | `identity a (peer b)`, `state_mp_company_map.txt` |
| mode | companies (separate money), 2 companies | `CM: companies restored ... mode companies` |
| transport | Steam, then the master's TCP pipe for the save; no direct TCP between the two | lobby log |
| map | big map (Big Maps plugin), ~140 MB save, 17-50 vehicles, ~2,700 people moving | stdout |
| host world loaded | 20:19 local (UTC+1), game time ~4782 | `BOOT: game script live` |
| join | **live join**; b loaded a hot-join save taken at **4818.4** and caught up | `[host] live join for ...`, `HIST: b loaded a save taken at 4818.4` |
| session end | ~22:02 local, game time ~15,000 | file times |
| verdicts | SYNC 91; DESYNC 177 = vehicle drift 94, town 4, hash 79; LAG 4; LATE 3; GAVE UP 0 | `desync_triage.py` |

Note on the log folders the owner sent: `20261203-194045-previous` holds this session (Nov 30).
A folder is named after the start that saved it, and it holds the run before that start. The two
Dec 3 folders are runs that never loaded a world. File times inside the zip are UTC, one hour
behind the log's local times.

## 3. Timeline (game time, host's view)

| t | event | excerpt section |
|---|---|---|
| 4782 | host loads the world alone (LOADGATE releases at once) | 2 |
| 4818.4 | host's hot-join save for b (the menu's autosave; the host keeps running) | 1, 2 |
| ~4915-4975 | b loads, catches up on the command history, both CMJOINs apply | 2, 3 |
| 4860-4944 | wallets agree, vehicle positions identical (17/17 at 0.00 m) | 3, 4 |
| **4992** | **first wallet gap**: co1 a=3,473,095 vs b=3,489,761 (−16,666 on a); co3 +25,000 on a | 4 |
| 4992-6288 | the gap grows in steps of ≈16,667 (co1) and 25,000 (co3) about every 48-60 units. Hashes still SYNC, positions still 0.00 m | 4 |
| 8064 | first `$$ PEOPLE` gap (2671 vs 2673) | (stdout 8089) |
| 8230 | host buys 5 clone trucks for line `a:165` "Ziegel Reigate" (= 179428), all strict, all applied | 5 |
| 8496 | first non-zero position drift (max 0.61 m), on the brick lines "Ziegel Reigate" / "Ziegel East Ham" | 6 |
| 8784 | **first `!! DESYNC (vehicle drift)`** (17.4 m) | 6 |
| 9576 | `!! DESYNC (town buildings)` 5228 vs 5232; still SYNC on the main hash | 6, 7 |
| 9648 | first main-hash mismatch: `e` (one edge more on a), `z`, `p`, `t`, `n`, `k` differ | 7 |
| 9792 | first hash `!! DESYNC` verdict; from here on every stamp is a DESYNC | 7 |
| 10303, 14867 | the only 3 `!! LATE` of the session, long after the split | 9 |

What the timeline says:

- **The divergence starts in hidden state, not in a command.** Between the last agreeing wallet
  check (4944) and the first gap (4992), the host's log shows only CMJOIN, speed votes and
  `LUPDATE` on a line with no vehicles (section 3). None of these moves money between companies.
- **It shows up in stages**, which is what a person/cargo-simulation split looks like:
  - money first (deliveries are paid differently);
  - then the people count;
  - then vehicles on cargo lines, when loading times start to differ: the drift grows gradually,
    0.6 → 2 → 5 → 9 → 17 m, rather than jumping;
  - then towns, and an edge, most likely a town street.
- **The edge difference at 9648 is probably a consequence, not the cause.** b's track builds
  (ROADP 294-299, with track splits) ran in that window, so they are the first thing to rule out
  with b's log. But the town lane had already differed at 9576.

## 4. Root-cause hypotheses

| # | hypothesis | for | against / unknown | how to settle it |
|---|---|---|---|---|
| **H1** | **Live join leaves the host's in-memory world ordered differently from the joiner's loaded world, and the person/cargo simulation reads that order (HOTJOIN_ORDER.md). The native sorts do not cover everything in a busy world yet.** | Live join is on by default since 0.7 (`netpunch/lobby.py` `_live_join_on`, default on except native Linux). The split starts ~170 units after the join with no command in between. The staging (money → people → vehicles → towns) is typical. HOTJOIN_ORDER.md's own busy-world runs split at ~120 and ~280 units, and its last row is unfinished. | Not proven with a controlled run on this save. b's logs are missing. | **Test A** (section 6): same save, same two players, frozen join (`tpf2mp_live_join.txt` = `0` on the host). The detector should stay at SYNC with wallets agreeing for > 2,000 game units. Then the reverse: live join again; it should split. |
| H2 | An off-stamp action by the originator: `LUPDATE ... (no vehicles: applied here now, the others at the stamp)`. The host applies a line edit at the click and the peers apply it at the stamp. 18 such lines in the session; 4 of them are just before t=4992 (line a:221). | It is the only kind of command in the 4944-4992 window that applies at different steps on the two games. | The line had no vehicles, so it should not change money. The code says the deferral is deliberate. | Test B: in a fresh session where everyone loaded together, edit a vehicle-less line repeatedly and watch `$$ COMPANY WALLETS` / `$$ PEOPLE`. Also read `lines.lua` on dev for what "platforms assigned here" changes. |
| H3 | A company-money asymmetry in companies mode (costs moved "to me" on each game, where "me" differs per game) | The money gap appears first and is not zero-sum (a's world holds ~8,300 more in total at t=4992). | No `CM: cost` line in the 4944-4992 window. Positions and people diverge too, which money alone would not cause. | b's log: compare the `CM: cost` lines on both sides around t=4992. |
| H4 | Network | (none) | 3 LATE, all after the split; 0 GAVE UP | Ruled out for this session. |

## 5. Separate bug: the inject file's tail is re-read on Windows

**Symptom:** `inject: unparsed line: <fragment>`, 12 times in this session by Grok's recount of the full log (the
first count of 10 came from `tools/desync_triage.py`, which prints only the first 10). The fragments are tails
of lines already processed, for example `UYLINE 179428` (from `VBUYLINE 179428`) and
`NE 183308 178206 0` (from `VLINE 183308 178206 0`). Each one follows a burst of several actions.

**Cause (from the code and the file, not run in a test):**

- `CM.readFrom` (`mod/mp_lockstep_1/res/scripts/mp/io.lua:39` on dev) opens the file with
  `io.open(path, "r")`. On Windows that is MSVC **text mode**, which turns `\r\n` into `\n` while
  reading.
- The slice writes the inject file with `\r\n`. The host's `lockstep_inject_a.txt` has 1,090 lines
  and every one ends in `\r`.
- `f:seek` works in bytes on disk, but `#data` counts the characters after `\r` removal. So
  `offset + #data` falls short by one byte per line read.
- The next poll therefore starts N bytes early (N = lines in the previous chunk) and re-reads the
  last N bytes. That matches the fragment lengths: `UYLINE 179428\r\n` is 15 bytes after a
  15-line burst (5 clone buys × 3 records); `NE 183308 178206 0\r\n` is 20 bytes.

**Impact:** while N is less than the length of the chunk's last line, the fragment fails to parse
and is dropped (what happened here). **When a burst has more lines than its last line has bytes,
the whole last line is processed a second time.** That ships a player's action twice. It is
consistent on every machine, so it is not a desync, but it can buy a vehicle or assign a line
twice.

The events file (`tpf2_events_<letter>.txt`, written by the bridge) uses `\n` only and is not
affected.

**Status (2026-12-07): fixed on dev** by [#4](https://github.com/LeCyanide/tpf2-multiplayer/pull/4),
merge `054c538`. `CM.readFrom` now opens with `"rb"`. `tools/inject_crlf_offset_test.py` emulates
Windows text mode: it passes with `"rb"` and fails 8 checks with `"r"`. It has not been run on a
Windows CRT or in a game. By Grok's recount, none of the 12 fragments reached the full re-run threshold (closest:
15 lines against 17 bytes, 20 against 23), and the first came at t=5137, after the split at t=4992,
so this bug did not cause the desync.

**Fix (as proposed):** open with `"rb"` in `CM.readFrom`. The callers already split on `[^\r\n]+`, and the
backwards newline scan in `readFrom` still works with `\r\n`. Add a test that writes a CRLF file in
two appends and checks that the second read returns exactly the second append. If a `tools/*_test.py`
harness already loads `io.lua`, use it.

## 6. Next steps

In order. Each step says what counts as done.

1. **Give players a working setup now.** For the next playtests the host should create
   `%LOCALAPPDATA%\tpf2mp\data\tpf2mp_live_join.txt` containing `0`, or everyone should be in the
   lobby before START GAME. Check the lobby log for `frozen join for '<name>'`, not `live join`.
   This is not a fix: a frozen join pauses everyone and reloads.
2. **Test A (confirms H1).** Run two sessions on one save:
   - frozen join, then play normally for > 2,000 game units;
   - live join, same play.

   Done when the frozen run keeps SYNC with no `$$ COMPANY WALLETS` gap and the live run splits,
   with **both players' logs** kept. If the frozen run also splits, H1 is wrong: go to H2/H3 with
   both logs.
3. **Get the joiner's logs** for this kind of session (`%LOCALAPPDATA%\tpf2mp\logs\`, the run that
   played). Without them, hypotheses 2 and 3 and the edge at t=9648 cannot be checked.
4. **Decide the live-join default.** If Test A confirms H1, there are two options:
   - turn live join off by default on Windows too (one line in `netpunch/lobby.py` `_live_join_on`;
     update `docs/PLAYING.md` / release notes);
   - or continue the HOTJOIN_ORDER.md work on the batch that still diverges.

   The person-sim dump probe described there is the tool for that. This is the owner's call:
   live join was turned on deliberately ("get rid of the forced pausing", 2026-09-22).
5. ~~**Fix the inject re-read** (section 5).~~ Done on dev by #4 (2026-12-07); confirm in the next
   playtest that no `inject: unparsed line` appears.
6. **Optional diagnostics:** when a lane first differs, have both games log the differing items,
   not just the hashes: for `k`, every company's balance changes since the last stamp; for `n`,
   people per town. The first gap would then name its cause instead of needing both logs.

## 7. How to triage the next report quickly

```bash
python tools/desync_triage.py path/to/logs.zip
```

1. Pick the folder that has lockstep lines. The script says "never had a session world" for the
   others.
2. Look at **how players joined**. A `live join` followed by a wallet/people gap within a few
   hundred units, with no command explaining it, is this case again.
3. Compare **first wallet gap / first drift / first DESYNC** with the join time.
4. If there is a `LATE` or `GAVE UP` **before** the first DESYNC, the network is involved. That
   does not apply to this case.
5. For a hash mismatch, read the `EXEC` lines between the last `SYNC` and the first `~~ LAG`. The
   script prints both line numbers.

## 8. Code and docs to read first (origin/dev)

- `netpunch/lobby.py`:
  - `_live_join_on` (~line 477): the default and the `tpf2mp_live_join.txt` switch;
  - the join branch (~line 4966-4990): live vs frozen join;
  - `emit_roster` `join_freeze`.
- `docs/re/HOTJOIN_ORDER.md`: what a retained world holds in a different order, the native
  sorts, and the unfinished busy-world rows.
- `docs/RESYNC.md`, section "Frozen joins": why every member used to reload.
- `mod/mp_lockstep_1/res/scripts/mp/net.lua` ~line 718-745: `$$ COMPANY WALLETS` / `$$ PEOPLE`
  comparison.
- `mod/mp_lockstep_1/res/scripts/mp/hash.lua`: hash lanes `v c e z p t n k`, VPOS drift.
- `mod/mp_lockstep_1/res/scripts/mp/io.lua:39` `CM.readFrom` and `inject.lua:106`
  `CM.pollInject`: the inject re-read bug.
