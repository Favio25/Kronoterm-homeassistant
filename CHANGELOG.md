# Changelog

## Unreleased

## 2026-12-24 - v1.7.6

### Added
- Expose Cloud calculated target temperatures (`circle_calc_temp`) as `*_current_setpoint` sensors for installed loops 1–4, DHW, reservoir, and pool, filtering out OFF zones and `500 °C` sentinels (#77).
- Add Modbus buffer/reservoir temperature sensor on register `2131` (created only when a dedicated sensor is connected) and prefer `2131` with fallback to `2101` in `KronotermModbusReservoirClimate` (#79).
- Add missing `working_function` (register `2001`) enum states `start` (`6`) and `protection` (`8`) across both TT3000 and TT4000 register maps, `register_map.py`, and all translations (#80).
- Add mocked Home Assistant runtime verification scripts for Modbus and DHW Cloud platforms in CI.
- Document the Heat Pump Hydraulic Card `kronoterm` preset in `README.md` (PR #66, thanks to @vednolacni).

### Fixed
- Config flow & options hardening: keep Cloud credentials solely in `entry.data` (migrating and stripping legacy `entry.options` credentials), mask password fields, reuse Home Assistant's client session safely, skip re-auth when only the polling interval changes, and check duplicate accounts on reauth and reconfigure.
- Cloud auth & polling hardening: serialize concurrent 401/403 re-logins, replace deprecated `aiohttp.BasicAuth` for `aiohttp` 4.0 compatibility, fall back to the previous hour at hour boundaries for measured inverter power, raise `UpdateFailed` on total Cloud outages, and skip polling uninstalled optional zone pages after startup info loads.
- Coordinator lifecycle & diagnostics: record `Last Successful Update` and `Response Time` health metrics directly inside `_async_update_data`, cancel scheduled refreshes in `ModbusCoordinator.async_shutdown()`, and detach per-entry Cloud HTTP sessions on unload or init failure.
- Energy & climate accuracy: return `None` instead of `0.0` when daily energy payloads are missing or malformed (preventing false `TOTAL_INCREASING` resets); report `HVACMode.OFF` on Cloud DHW, Reservoir, Pool, and Water Cloud climate entities when disabled; migrate climate and number entities to Home Assistant `2026.12` native temperature/unit properties with backwards-compatible shims; preserve `0`/`0.0` temperatures and remove duplicate refreshes after writes.
- Modbus hardening: move batch post-processing outside the batch read loop, fix `Value32` batch spanning, auto-reconnect on dropped connections, inherit `CoordinatorEntity` on Modbus switches, add HP offset writes (`2040`/`2041`) and TT3000 Loop 4 mode routing, and map `"Alarm"` → `"error"`.
- Entity cleanup, translations & docs: match mode-specific entities by `unique_id` suffix in `entity_cleanup.py` while preserving user-disabled entities; sync `strings.json` and `en`/`de`/`it`/`sl` translations to 100% key parity (including all TT3000 read-only sensors); remove dead code and the case-colliding `images/dashboard.png`; update overstated entity counts in `README.md` (#73).

## 1.7.5

### Fixed
- Read Cloud temperatures, system pressure, statuses, pumps and loop modes from
  the regular Cloud pages. The raw register list (TopPage 5 / Subpage 3), which
  the cloud now refuses with "Access denied!", is only used for values the pages
  lack. Running loops are no longer shown as off without it (#81).
- Restore active thermostat readings, the pressure alarm threshold, operating
  regime, fault notices, run hours and activation counters from Cloud pages.
- Use measured inverter watts from the hourly timeline when register 2129 is
  missing on supported units. Ignore samples older than three minutes at refresh.
  Leave unsupported readings unavailable. No COP or thermal output estimates.
- Thanks to @aljazkosir for the Cloud page mapping and loop mode fix in #82.

## 2026-11-25 - v1.7.4

### Fixed
- Use PyModbus's default RTU framing during Modbus setup and startup so recent
  PyModbus versions can initialize the serial client (#74).
- Read the measured Cloud reservoir temperature when available. Missing or
  invalid readings, including 500°C, appear as unknown (#71).

## 2026-10-26 - v1.7.3

### Added
- Modbus options allow automatic thermal scaling or a manual 0.1/1.0 multiplier.
  Downloaded diagnostics expose scaling status and confirmation progress.
- Add an Acknowledge Alarm button for main Cloud heat pumps (#62).

### Fixed
- Automatically select and persist the Modbus thermal energy multiplier (0.1
  or 1.0) after three consecutive energy-ratio matches within 5% of SCOP (#63).
  Thermal energy stays unavailable until selection succeeds; a saved selection
  is retained across restarts and counter resets.
- Cloud heating system pressure now reads measured pressure from register 2326
  instead of the pressure alarm setting at 2325 (#67).
- Name Modbus register 2325 `system_pressure_setting`, keeping its identity
  distinct from the measured pressure at register 2326 (#67).
- Stop the automatic nightly Cloud energy import from overwriting midnight
  recorder statistics, which could cause consumption spikes and double counting
  (#64). Yesterday's finalized energy sensors still refresh. Existing damaged
  statistics are not automatically repaired.

## 2026-08-05 - v1.7.2

### Added
- Swimming-pool circuit support on both Cloud API and Modbus. The pool is
  auto-detected and exposed as a climate entity (current temperature, target
  setpoint, and Off/Normal/Schedule preset) plus eco/comfort offset numbers,
  matching the existing heating loops and DHW. Pool setpoint, mode, and offset
  changes are written back over both transports.

### Fixed
- Modbus COP and SCOP values now normalize dynamically across common controller
  encodings instead of relying on one hardcoded scale, fixing SCOP values shown
  ten times too low on some heat pumps.
- Implausible one-off Modbus temperature spikes, such as outside temperature
  readings above the sane heat-pump range, are ignored so they do not pollute
  Home Assistant graphs or statistics.

## 2026-07-23 - v1.7.1

### Fixed
- Reimport Energy Statistics now stops after a year of empty Cloud history,
  removes synthetic leading zero days, batches recorder writes, preserves the
  historical-to-live cumulative handover in both hourly and five-minute
  statistics, waits for the recorder to commit, and remains idempotent when
  pressed repeatedly.
- Home Assistant validation now recognizes the recorder dependency and all
  setup and reconfiguration steps use the supported translation structure.

## 2026-07-22 - v1.7.0

### Added
- Redacted Home Assistant diagnostics for Cloud and Modbus entries.
- Disabled-by-default diagnostic sensors for connection status, transport, profile, last successful update, and response time.
- Five Cloud sensors exposing Kronoterm's finalized energy totals for yesterday without rewriting historical entity states.
- Offline regression tests and a GitHub Actions test workflow.

### Fixed
- Cloud daily-energy and calculated-power entity IDs are now scoped to their config entry, preventing collisions between accounts. Existing entity IDs are preserved by config-entry migration.
- New Cloud and Modbus setup flows reject duplicate endpoints/accounts without storing usernames in unique IDs.
- Options now match the configured transport: Modbus exposes only its polling interval, while Cloud credentials are validated before saving. Option changes reload the entry immediately.
- Cloud authentication failures can start Home Assistant's reauthentication flow.
- Modbus TCP validation now uses the same fixed-transaction-ID normalization and documented-address conversion as runtime polling.
- Daily Cloud energy sensors now explicitly declare the energy device class.
- Cloud request retries now cover transient client, timeout, and server failures with bounded exponential backoff and jitter.
- Cloud write and diagnostics logging no longer exposes response payloads or submitted values.
- Generated Python bytecode is no longer tracked in release sources.

## 2026-07-22 - v1.6.9

### Fixed
- SCOP now uses the controller's three-decimal scale (`5413` -> `5.413`) in Cloud and Modbus modes.
- Electrical and thermal lifetime energy counters now combine both unsigned 16-bit words, use the correct labels, and apply the thermal counter's 0.1 kWh scale.
- Explicit scales in the JSON register map are now honored for unitless values such as COP and SCOP.
- Modbus TCP responses from Kronoterm controllers with a fixed transaction ID are normalized to the serialized pymodbus request ID, preventing polling from stalling after startup.
- SCOP retains three decimal places in Home Assistant state values.

## 2026-03-17 — v1.6.4

### Added
- **TT3000 support**: Auto-detect Modbus register set (extended vs TT3000) and load matching JSON map
- TT3000 register map file (`kronoterm_tt3000.json`)
- TT3000 loop temperature mapping (buffer tank + loop temps, no thermostat)
- TT3000: passive cooling temperature register (2108)
- TT3000: missing registers from PDF (status/commands/ops/temps)
- BasicAuth handshake retry logic: 3 retry attempts with exponential backoff (1.5s, 3s) for transient connection failures
- Missing coordinator method: `async_set_additional_source()` for additional_source switch
- Modbus switch optimistic updates: instant UI feedback after write (updates both `value` and `raw` in coordinator data)

### Fixed
- **Modbus power sensor calculation**: Register 2129 (`current_heating_cooling_power`) now reads directly from Modbus register; calculation from capacity/COP only applies to cloud integration
- TT3000: loop 4 operation mode uses register 2074
- TT3000: hide switches for registers not present (antilegionella 2301, DHW circulation 2328)
- TT3000: reservoir write uses register 2032
- NoneType errors in entity setup: double guards in `binary_sensor.py` and `number.py`
- Cloud main temperature offset: use correct `param_name="main_temp"` and `page=-1`
- DHW climate HVAC modes: all three DHW climate classes now correctly show only `[HEAT, OFF]` modes

### Changed
- Merged upstream PR #47: added new `working_function` states (`6: "start"`, `8: "protection"`)
- BasicAuth retry logs at DEBUG level (reduced noise)

## 2026-03-14 — v1.6.3

### Added
- Energy statistics maintenance:
  - Daily auto re-import of **yesterday’s** energy statistics
  - **Reimport Energy Statistics** button (rebuilds full history)
- Modbus RTU support (transport selection + serial config flow)

### Fixed
- Energy statistics import pipeline:
  - Use **30‑day daily totals** from Kronoterm consumption API
  - Import **chronologically** with monotonic cumulative sums
  - Avoid duplicate-day imports across overlapping windows
  - Robust handling of timestamps/metadata for recorder statistics
- Operational mode select (cloud + modbus) and read fallback
- Restored cloud heatpump on/off shortcut
- Disabled DHW external source temperature sensor

## 2026-03-09 — v1.6.2

### Added
- Auto-detect cloud login method (legacy vs web login)
- Web-session login fallback with browser-like headers
- Cloud consumption fetch: hardened logging and debug controls

### Fixed
- Modbus client strict/transaction checks disabled for compatibility
- Daily energy sensors now report **TOTAL** state_class
- State_class auditing based on units
- Legacy handshake JSON validation and error severity cleanup
- Consumption log index error and stability fixes

## 2026-03-04 — v1.6.1

### Added
- Display precision for setpoint sensors
- Loop setpoint registers used as Modbus target temp
- HVAC mode mapping to global regime + system regime select
- Cooling/auto HVAC modes enabled by default

### Fixed
- COP/SCOP scaling, units, and state_class cleanup
- Modbus HVAC mode logic (global regime OFF → HVAC OFF)
- Preset labels normalized (ON/OFF/AUTO)
- DHW HVAC modes restricted to HEAT
- Reverted invalid 500°C Modbus climate handling

## 2026-02-22 — v1.5.1

### Fixed
- Reverted consumption request parameter change (compatibility)

## 2026-02-16 — v1.5.0

### Added
- Cloud + Modbus entity unification
- Climate **OFF** mode and auto-entity cleanup
- DHW support: climates, shortcuts, presets, sensors, and offsets
- Modbus number entities for register control (min/max temp, party mode)
- Presets for Modbus DHW/reservoir climates
- Multi-instance support (Cloud + Modbus simultaneously)
- Updated translations (SL/DE/IT to 100%)

### Fixed
- Cloud/Modbus binary sensor issues
- Cloud temperature scaling and JSON parsing for DHW/reservoir
- Unique ID conflicts for multi-instance setups
- Enum mapping alignment with Cloud API
- HP load sensor visibility (read/write measurement register)

### Changed
- License switched to **MIT**
- README updates and cleanup of old documentation artifacts

## 2026-02-04 — v1.4.0

### Fixed
- Cloud API temperature/pressure scaling
- operation_regime enum mapping

## 2026-02-04 — v1.3.0

### Added
- Major refactor: clean architecture and production optimizations
- v1.2.0 entity ID compatibility retained
- Register system consolidation; writes migrated to JSON

### Changed
- Repository cleanup (removed temporary docs/test files)
- README documentation overhaul

## 2025-11-24 — v1.2.0

### Added
- Dashboard refresh and updated imagery
- Quick‑start guide and progress summary docs
- Comprehensive README expansion (usage and setup)
- Session summary/reference notes

## 2025-11-24 — v1.1.9

### Added
- Additional properties in `hacs.json`

## 2025-10-21 — v1.1.8

### Changed
- Metadata refresh and content cleanup

## 2025-04-19 — v1.1.7

### Changed
- Manifest updates

## 2025-04-08 — v1.1.6

### Added
- HACS + hassfest CI workflows (`validate_hacs`, `hassfest`)
- `hacs.json` metadata alignment

## 2025-03-30 — v1.1.5

### Changed
- Packaging refresh / uploads

## 2025-03-30 — v1.1.4

### Changed
- Manifest update

## 2025-03-29

### Added
- DHW switch functionality (PR #7)

## 2025-03-07 — v1.1.3

### Changed
- Manifest update

## 2025-02-14 — v1.1.2

### Changed
- Packaging refresh / uploads

## 2025-02-05 — v1.1.1

### Changed
- Packaging refresh / uploads

## 2025-02-04 — v1.1.0

### Added
- README updates and initial metadata polish

## 2025-01-14 — v1.0.3 / v1.0.2 / v1.0.1

### Fixed
- Early bug fixes and sensor updates (`sensor.py`)
- Packaging/cleanup adjustments

## 2025-01-13 — v1.0.0

### Added
- Initial public release
