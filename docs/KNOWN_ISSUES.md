# Known issues

## A Powerwall reading under 0.0001 kW stops all eleven Avalon counters

- **Where:** `packages/avalon_display.yaml`, the acc sensors' variables block (`[s_kw, 0] | max` and its siblings).
- **Cause:** a number below 1e-4 renders as `5e-05`, which Home Assistant keeps as text, so the comparison fails with
  `'>' not supported between instances of 'int' and 'str'`.
- **Seen:** on a throwaway Home Assistant only, with solar at 0.00005 kW and commits `05dd234` + `1c4f6cc` applied.
  Not seen in the box log for 06/12.
- **Likelihood:** thought to be unreachable. Public Home Assistant core (`dev` branch, not checked against the box's
  version) reads Powerwall power rounded to 3 decimals of a kW, so the smallest non-zero value would be 0.001.
- **Not covered by:** `1c4f6cc`, which floats the 11 rates and 3 source shares but not the readings.
  `tests/avalon-counters/float_door.py` does not exercise this case.
- **If it shows up:** cast the readings with `| float(0)` before they are compared, and add the case to `float_door.py`.
