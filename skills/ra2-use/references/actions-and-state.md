# Actions, state and fault fields

## Write a fixed Plan

Save the following example as `scenario.json` in UTF-8 without a BOM. It records the opening state, takes a screenshot and ends the run. Each row in `steps` starts with a relative logic frame followed by the values in the last column of the [Action table](#30-action-types). Each entry in `checks` specifies a name, a literal substring to find in `events.log`, a minimum number of matching lines and an optional maximum.

```json
{
  "steps": [[0,"state","start"],[30,"dump","first"],[90,"end"]],
  "checks": [["Opening funds snapshot","qa state=start money=",1,1]]
}
```

Use 1–512 rows with strictly increasing integer frame numbers in `0..18000`. The final row must contain the only `end`. The compiled `plan.txt` has five columns, `FRAME VERB ARG X Y`. Use `-` for an absent string argument and `0` for unused numbers. Keep the original files in the Evidence directory. The Plan stops at the first failed Action.

This example checks only the opening log entry. To test an order, allow time for it to take effect, then record the result with `state`. Inspect the subsequent state or a `dump` screenshot. For example, to confirm building placement, check the type and cell coordinates in `qa own=`.

## Export and replay

1. **Export offline.** Wait for the original Session to exit and check its summary. Set `$run` to the original Evidence directory. Create a new `$plan` in the user’s chosen workspace outside the game directory.

   ```powershell
   $plan = Join-Path (Get-Location).Path ("plan-" + [guid]::NewGuid())
   ra2-use session --run $run export $plan
   ```

   Confirm that the command exits with code 0 and creates both `scenario.json` and `plan.txt`. Export keeps only Actions that ran, uses `at` as the relative frame and appends `end` if needed. The initial `checks` list is empty. Use `--skip-failed` only when explicitly asked to omit failed Actions. Report any omissions and preserve the original Session.
2. **Replay if needed.** Follow [Start a run](../SKILL.md#start-a-run) to reconfirm launch authorization and repeat the preflight checks. Check the map, starting settings and object IDs. Use a fresh output path for `$replay`.

   ```powershell
   $replay = Join-Path (Get-Location).Path ("replay-" + [guid]::NewGuid())
   ra2-use run --game $game --plan (Join-Path $plan 'scenario.json') --out $replay
   ```

   Wait for the process to exit. Follow [Offline review](../SKILL.md#offline-review) to inspect the replay’s `report.json`, then run `ra2-use verify $replay`.

## 30 Action types

Append the request in the first column to `ra2-use session --run $run`. The optional arguments in `action VERB [ARG [X [Y]]]` default to `- 0 0`. Supply `-` explicitly when passing coordinates without a string argument. The examples use stock types and hypothetical IDs, positions and keys. Use [read-only queries](#read-only-queries) and screenshots to get the correct values for the current run before executing any Action.

| Session request | Requirements and effect | JSON values after the frame number |
| --- | --- | --- |
| `action select AMCV` | Select owned objects of the given type. | `"select","AMCV"` |
| `action select-id "11,12"` | Replace the selection with the specified owned objects. | `"select-id","11,12"` |
| `action select-add 13` | Add an owned object to the selection. | `"select-add","13"` |
| `action move - 340 200` | Move the virtual pointer to the given pixel coordinates. | `"move",340,200` |
| `action click - 340 200` | Move the pointer and left-click, including on the sidebar or custom UI. | `"click",340,200` |
| `action hover AMCV 2 -1` | Offset from an owned object of this type by the given number of cells and hover over the projected screen position. | `"hover","AMCV",2,-1` |
| `action map AMCV 2 -1` | Apply the same offset and left-click the projected position. | `"map","AMCV",2,-1` |
| `key CTRL+F1` | Press the hotkey and release it on the next logic frame. | `"key","CTRL+F1"` |
| `action camera - 60 70` or `action camera 11` | Move the camera to a map cell or an owned object. Wait for the viewport to refresh before taking a screenshot. | `"camera",60,70` or `"camera","11"` |
| `action move-to - 60 70` | Order the selected owned units to move to the cell. | `"move-to",60,70` |
| `action attack-id 55` | Order the current selection to attack a target in `visible`. | `"attack-id","55"` |
| `action deploy` | Deploy the selected owned objects. | `"deploy"` |
| `action stop` | Stop the selected units’ current mission. | `"stop"` |
| `action guard` | Order the selected units to guard. | `"guard"` |
| `action scatter` | Order the selected units to scatter. | `"scatter"` |
| `action attack-move - 60 70` | Order an attack move to the map cell. | `"attack-move",60,70` |
| `action group-set - 2` | Assign the selected owned units to control group 2. | `"group-set",2` |
| `action group-select - 2` | Select the surviving owned units in that group. | `"group-select",2` |
| `action produce GAPOWR` | Start production of a type available in the sidebar. | `"produce","GAPOWR"` |
| `action suspend GAPOWR` | Pause production of the specified type. | `"suspend","GAPOWR"` |
| `action abandon GAPOWR` | Cancel production or discard a ready item. | `"abandon","GAPOWR"` |
| `action place GAPOWR 60 70` | Place a ready building with the top-left corner of its foundation at the given cell. | `"place","GAPOWR",60,70` |
| `action primary 21` | Set an owned factory as the primary factory. | `"primary","21"` |
| `action repair 21` | Toggle repairs on an owned building. | `"repair","21"` |
| `action toggle-power 21` | Toggle power on an owned building that supports shutdown. | `"toggle-power","21"` |
| `action sell 21` | Sell an eligible owned building. | `"sell","21"` |
| `action fire-sw LightningStormSpecial 60 70` | Fire a ready superweapon at the specified cell. | `"fire-sw","LightningStormSpecial",60,70` |
| `action state start` | Write a labeled battlefield snapshot to the Trace. | `"state","start"` |
| `screenshot before` | Run `dump` to write a description and request `step-before.png`. | `"dump","before"` |
| `end` | End operations and signal the launcher to finish the run. | `"end"` |

- **IDs** must be positive decimal integer strings up to `2147483647`, without leading zeros. A selection list contains 1–8 distinct comma-separated IDs and at most 24 characters in total. Put the integer group number `0..9` in X and set Y to 0.
- **Types** accept 1–24 ASCII letters, digits, `_`, `-` or `.`. Labels follow the same rules except that periods are forbidden. Neither may consist solely of `-`. Screenshot labels must be globally unique, ignoring case.
- **Pixel coordinates** use the game client area, with `0 ≤ X < panel.viewWidth` and `32 ≤ Y < panel.viewHeight`. Scale screenshot coordinates to the client dimensions. The Plan compiler also caps each axis at 8192. Use `move` for the pointer and `move-to` for units.
- **Map cells** range from `0..511` on each axis. The relative offsets for `hover` and `map` are limited to `-512..512` per axis in a Plan. The projected position must be on the map and inside the current viewport. Use `camera` first for off-screen targets.
- **Keys** accept uppercase `A..Z`, `0..9`, `F1..F12`, `ESC`, `TAB`, `ENTER`, `SPACE` or `RIGHT` (right-click at the current pointer position after `move` or `hover`). Add optional modifiers in `CTRL+SHIFT+ALT+KEY` order or press `CTRL`, `SHIFT` or `ALT` alone. Use `key` so the CLI fills X with the combined key code.

## Responses and common reason codes

Live Session requests return JSON. The `protocol` version is 1. The fields `id`, `request` and `frame` give the request number, request type and actual logic frame. Check `session` (`waiting` / `playing` / `finished`), `result`, `singlePlayer`, `inputAllowed` and `panelDisabled`. Action responses also echo `verb,arg,x,y`. Executed Actions include `ran=true`, `index`, `at` and `trace`. If you see `traceDropped`, consult the full `events.log`.

- `status=ok` means the request succeeded. After an order is accepted, use a command such as `wait 500` to wait until **absolute** logic frame 500, then query `state` to confirm the effect. Choose the target based on the current `frame`. The `screenshot` field gives the expected path. Confirm that the PNG has been written before reading it.
- `status=failed` means the Action ran and failed. For `bad-action`, check columns and types. For `outside-view` / `projection-failed`, check coordinates. For `unknown-id`, `not-owned`, `not-selectable`, `selection-failed` or `no-selection`, check ownership and selection. For `own-target` or `not-visible`, check the target. For `not-buildable`, `not-producing` or `not-ready`, check the sidebar, queue or cooldown. The engine rejected the Action if the reason is `refused`. The interface is unavailable if the reason is `unsupported`.
- `status=refused` means the request did not run. Check `reason` for codes such as `malformed`, `busy`, `not-single-player`, `panel-disabled`, `session-ended` or `game-exiting`. Grid queries can also return `not-ready`. You can continue querying while the Session is running. See [Troubleshooting](troubleshooting.md) for process exit codes.

## Read-only queries

`state` returns the `actions` count, the `state` object and `panel`. Outside single-player mode, only metadata such as eligibility checks is reported. Queries using `state`, `grid` and `wait` are excluded from Action exports. Use `action state LABEL` to record state for replay. Older records may lack mission, power, viewport and superweapon fields.

| Path | Meaning |
| --- | --- |
| `state.frame`, `state.money` | Logic frame and available funds |
| `state.owned[]` | `id,type,x,y,health,strength,selected` give the ID for this run, type, cell coordinates, current and maximum health, and selection flag. `mission` is the mission name. `targetId` is 0 for unknown or unseen targets. `veterancy` is `rookie/veteran/elite`. `ammo=-1` means unlimited ammunition. `group=-1` means ungrouped. |
| `state.selected[]` | Selected IDs known to the player. Cross-check against `owned` before issuing orders. |
| `state.visible[]` | `id,type,x,y,health,strength,side` with `ally/enemy/neutral` for the relationship. Disguised objects expose only their apparent identity and scaled health. |
| `state.build[]` | `type` and `state` (`available/producing/ready`) |
| `state.power` | `produced,consumed,low` give power output, consumption and a low-power flag. |
| `state.viewport` | `width,height` give the tactical area dimensions in pixels. Each of `topLeft,bottomRight,center` is an `{x,y}` map cell. |
| `state.superweapons[]` | `type,left,recharge,ready` give the type, remaining frames, total recharge frames and readiness flag. |
| `panel` | `viewWidth,viewHeight`, `aiming,draws,targetId,targetX,targetY,texts[{x,y,text}]`. Third-party custom UI may omit text or aiming data. Check screenshots as well. |

Use `grid 60 70 4 [--type GAPOWR]` to query a center cell and radius in `1..12`. The `grid` object contains `x,y,radius`, optional `type` and rows of `cells` forming a square with side length twice the radius plus one. Shrouded, unseen or out-of-bounds cells return only `{"x":60,"y":70,"shrouded":true}`. Visible cells also include `height`, `land`, `passable` and `ore` (0 means no ore). **The `passable` flag only indicates that the terrain allows tracked vehicles.** It gives no guarantee of an empty cell, a viable route or access for other movement types. The response includes `placeable` only when you supply a ready building type. The engine rechecks the foundation and proximity before placement.

## Fault report

The `fault` field in `report.json` records diagnostics for in-game exceptions. In this example, `frame` is the last known logic frame and `action.frame` is the actual frame of the most recent Action. The `due/elapsed` values give the scheduled relative frame and the number of frames elapsed. Unknown values may be `null`. The sequence of Actions alone cannot establish the cause of a crash.

```json
{
  "code":"0xC0000005", "address":"0x6123ABCD", "module":"Example.dll",
  "offset":"0xABCD", "location":"Example.dll+0xABCD", "frame":430,
  "action":{"frame":428,"verb":"key","arg":"F1","due":178,"elapsed":178},
  "source":"Syringe.log"
}
```
