# Ice economy QA example

Run this only on an authorized, idle, disposable local copy of Yuri's Revenge with a supported single-player launcher. Follow the repository setup instructions to install the Python package and build the Control DLL. Supply your own game and map. Keep the run directory outside the game and the source tree.

Prepare the **Heck Freezes Over** skirmish as spawnmap.ini. In spawn.ini set the following values alongside your usual offline settings.

```ini
[Settings]
Scenario=spawnmap.ini
UIMapName=Heck Freezes Over
PlayerCount=1
AIPlayers=0
IsSpectator=False
Credits=10000
TechLevel=10
Crates=False

[SpawnLocations]
Multi1=0
```

From the repository root in PowerShell, replace the two paths with your own. The output directory must be new.

```powershell
python examples/ice/record.py --game D:\QA\IceCopy --out D:\QA\Runs\Ice01 --qa-copy --speed 1
```

The required `--qa-copy` flag confirms you have checked that the game is an independent copy with no shared writable files. The script cannot establish that from a directory name. It checks the map label and starting slot, requires one human, zero AI and no spectator, and uses the standard live Session launch and restoration checks. It sets Allied side 0 and UnitCount 0. Speed is the raw GameSpeed INI value. The script starts a new game and never attaches to one.

## What the scenario measures

- The opening expects an Allied MCV within four cells of (39, 82). Building goals are fixed, including refineries near (29, 88) and (42, 74). Placement uses the nearest legal unshrouded cell returned by the grid.
- Miners search for visible ore around (28, 92) and (44, 72). The gems and gold labels describe expected patches. The script does not verify mineral type.
- Three dogs start with waypoints toward (29, 92) then (33, 109), (55, 101), and (54, 65) respectively. They then favor passable cells near unexplored edges. Oil derrick locations come from visible neutral objects. Engineers use remembered locations and the script checks ownership to count captures.

Review `decisions.json` for survey counts and dispatches, `states.ndjson` for sampled state and `visible-cells.json` for cumulative explored cells. The Session launcher starts the recorder automatically. Look for game.mp4 and report.json after exit. The published clip was edited from the original run. This example adds explicit safety checks and consolidates that run’s scripts. Timing and results vary. Keep all evidence private.

The main loop stops at its survey goal or around frame 17900, followed by closing shots. The launcher timeout is 510 seconds. Slow settings, changed rules, blocked routes or an unexpected start can interrupt the run. A passing Session alone does not establish full coverage or capture of every derrick. Check the final survey and restoration result.
