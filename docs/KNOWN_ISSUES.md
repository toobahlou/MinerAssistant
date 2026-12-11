# Known issues

## A Powerwall reading under 0.0001 kW stops all eleven Avalon counters

- **Where:** `packages/avalon_display.yaml`, the acc sensors' variables block (`[s_kw, 0] | max` and its siblings).
- **Cause:** a number below 1e-4 renders as `5e-05`, which Home Assistant keeps as text, so the sums fail. The error
  text depends on the reading (run on Home Assistant 2026.11.3, 0.00005 kW):
  - solar: `'>' not supported between instances of 'int' and 'str'`
  - battery and grid: `bad operand type for abs(): 'str'`
  - load, only while mining: `can only concatenate str (not "float") to str`
- **Seen:** on a throwaway Home Assistant only, with solar at 0.00005 kW and commits `05dd234` + `1c4f6cc` applied.
  Not seen in the box log for 06/12.
- **Likelihood:** thought to be unreachable. Public Home Assistant core (`dev` branch, not checked against the box's
  version) reads Powerwall power rounded to 3 decimals of a kW, so the smallest non-zero value would be 0.001.
- **Not covered by:** `1c4f6cc`, which floats the 11 rates and 3 source shares but not the readings.
  `tests/avalon-counters/float_door.py` does not exercise this case.
- **If it shows up:** cast the readings with `| float(0)` before they are compared, passed to `abs` or added, and add the case to `float_door.py`.

## A garbage rate or share now under-counts without any log line

- **Where:** the `| float(0)` casts added in `05dd234` and `1c4f6cc` (11 `dt_h * r_*` rates, 3 `p_kw * sh_*` shares).
- **Effect:** a value that is not a number now counts as 0. Before the casts it raised a template error. The casts are
  right for the `9.8e-05` text fault, but a later bug that feeds a counter other text will under-count quietly and leave
  nothing in the log.
- **Seen:** not seen. This comes from the code review of `874b550..1c4f6cc`; no test produces it.
- **If a counter reads low:** check the rates and shares for non-numeric values first. The log will not point there.
