# Evohome Plus

Evohome Plus adds schedule actions to an existing Home Assistant Honeywell
Evohome integration. It does not replace the built-in integration or ask for
another set of credentials. Install
[Evohome Plus Cards](https://github.com/benwillcox/evohome-plus-cards) separately
for dashboard controls and the visual schedule editor.

- Read and write seven-day heating and hot-water schedules.
- Use the companion cards to edit schedules and control modes and zones.
- Set a shared frost-protection temperature for the zone cards' Off button.
- Automatically expose each zone's current temperature as a sensor for
  long-term statistics.
- Expose a binary sensor for each zone indicating when its temperature is
  below its target.
- Optionally cycle hot-water circulation pumps while their Evohome hot water
  is on and the system is not away.

Changes affect your real heating system. Record the current schedule before
experimenting and review changes before saving. Access relies on internal device
objects exposed by the existing integration, so compatibility can change with
Home Assistant or Evohome library updates.

## Requirements

- Home Assistant 2024.7 or later with the
  [Evohome integration](https://www.home-assistant.io/integrations/evohome/)
  and its climate or hot-water entities configured.
- The Home Assistant Marketplace (2026.11 and later) or HACS for managed
  installation. Manual installation is also possible.

<!-- ha-marketplace:exclude-start -->

## Install with Marketplace or HACS

1. Open **Settings > Marketplace** in Home Assistant, or open **HACS** on an
   older Home Assistant installation.
2. Add `https://github.com/benwillcox/evohome-plus` as a custom repository,
   choosing **Integration** as the category.
3. Find **Evohome Plus** and download it. Restart Home Assistant if prompted.
4. To use the dashboard cards, also add
   `https://github.com/benwillcox/evohome-plus-cards` as a custom repository,
   choosing **Dashboard**, and download **Evohome Plus Cards**.
5. Follow the setup and dashboard instructions below.

### Install manually

Copy `custom_components/evohome_plus` into
`/config/custom_components/evohome_plus` and restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Set up the integration

In **Settings > Devices & services**, choose **Add integration**, search for
**Evohome Plus**, and confirm setup. Your existing Evohome integration remains
responsible for connecting to Honeywell.

Alternatively, add `evohome_plus:` to `configuration.yaml` and restart Home
Assistant for schedule actions. The off-temperature setting requires the UI
integration entry, as do the zone sensors and circulation-pump controls.

### Hot-water circulation pumps

Open **Settings > Devices & services > Evohome Plus > Configure** to edit the
off temperature and existing pumps together. To add a pump, select
**Add circulation pump** and submit, fill in its details, then submit the
settings form to save. For each property, choose its Evohome system controller,
its Evohome hot-water entity, and the pump relay's `switch` entity.
Give it a name and set the run duration and start-to-start interval in whole
minutes (for example, 5 minutes every 60 minutes). The interval must exceed
the run time. Choose the **Evohome hot-water schedule** or a **custom daily
window** with start and end times in whole minutes; a custom window can cross
midnight. In either mode, hot water must be on and the controller must not be
Away. An on/boost override bypasses the custom window, but an off override
does not. Existing pump configurations continue to follow the hot-water
schedule. Add as many separate pumps as needed; a relay can belong to
only one pump configuration. Expand a pump's section to edit, disable, or mark
it for removal. Removal requires confirmation. Closing the dialog discards
unsaved changes. Removing or disabling a configuration attempts to stop an
automatic run.

Each pump also has a status sensor explaining whether it is running, waiting,
disabled, blocked by the hot-water or system state, or reporting a switch
error. Its attributes identify the selected entities.

If the pump does not run, find **[pump name] circulation pump status** in
**Developer tools > States**. The state shows the reason (`hot_water_off`,
`away`, `outside_schedule`, `source_unavailable`, `unknown`,
`relay_unavailable`, `switch_error`, `waiting`, `disabled`, or `running`).
Its attributes show the reported hot-water state and mode, system mode,
actual relay state, selected window, last command, last error, last check,
and next scheduled action. `running` means the integration requested a run;
compare `relay_state` to confirm that the switch actually reports `on`.
If Home Assistant accepted a command but the relay remains off, check the
switch integration, hardware, and any device-side auto-off timer. For further
detail enable debug logging for `custom_components.evohome_plus.pump` in
Home Assistant's logger configuration.

The first cycle starts immediately when enabled and eligible, including after
a Home Assistant restart or configuration change. Subsequent cycles start at
the selected interval. The integration turns off its automatic run at the end
of each cycle, but does not force the relay off between runs or while disabled.
Manual switch changes are respected until the next automatic event: a manual
off during a run lasts until the next scheduled cycle; a manual on between runs
is not turned off until the next cycle ends. A manually started relay can remain
on while hot water is off or the controller is Away. Automatic runs are stopped
if they become ineligible. Eligibility
requires the hot-water entity's `status.state_status.state` to be `On` and
the controller's `status.system_mode_status.mode` to be a recognised mode
other than Away. This includes scheduled-on periods and on overrides, not
simply the water-heater entity's `auto` mode. In custom-window mode, a
following-schedule state must also be within the daily window; the status
sensor reports `outside_schedule` otherwise. Check the attributes in
**Developer tools > States** for custom Evohome integrations. Unknown,
unavailable, or missing status stops cycling and triggers an attempt to stop an
active automatic run. Changes made at the controller may be delayed by Evohome's
cloud polling.

This feature is for convenience, not Legionella control. Confirm an appropriate
circulation strategy and electrical installation with qualified professionals.
Home Assistant cannot guarantee an off command reaches a disconnected relay,
or run its timer during an outage. After a restart it cannot distinguish a
manually started relay from one left on by a previous automatic run. Configure
an independent device-side maximum-on timer or other suitable hardware
safeguard. If a switch command
fails, the integration logs the error and retries while it remains loaded.
Home Assistant's recorded entity IDs should be updated in the pump settings
if the selected entities are renamed.

### Zone temperature sensors

Evohome Plus creates a temperature sensor for each recognised Evohome climate
zone, including zones that appear after startup. The sensor mirrors the
zone's current temperature and has a stable unique ID, temperature device
class, unit and measurement state class for long-term statistics. It uses
the existing climate entity and does not make additional cloud requests.
Sensors become unavailable when their source zone is unavailable.

Existing template sensors are not changed or removed. The new sensors start
their own history; they do not automatically inherit existing statistics.
Check dashboards and automations before removing any templates.

### Zone heat-call sensors

Each recognised zone also gets a binary sensor that is on when the current
temperature is below the target, and off when it is equal to or above it.
This matches a temperature-comparison template: it is an estimate, not a
direct measurement of valve or boiler demand. The sensor is unknown if either
temperature is missing or invalid, and unavailable if the climate entity is
unavailable. It uses the existing climate entity without additional cloud
requests. Existing templates are not removed automatically.
Each sensor's name and `source_entity_id` attribute identify its source
climate entity, including its `_2` suffix where applicable. Copies of the
same Evohome zone exposed by different integrations have separate heat-call
sensors. Existing heat-call entity IDs are retained when possible; if multiple
climate entities represent the same zone, check the source after upgrading.
Heat-call sensors require their source climate entities to be registered in
Home Assistant's entity registry.

### Zone off temperature

Open **Settings > Devices & services > Evohome Plus > Configure** to set the
shared off temperature. It defaults to **5°C** and accepts 5–10°C in 0.5°C
steps. Evohome Plus exposes the value as a sensor for the companion cards; do
not disable it. The setting does not change heating by itself.

With the updated cards, pressing **Off** sets that temperature as a permanent
zone override. This can still call for heat to maintain the temperature; it is
not a complete shutdown. Changing this setting changes what Off will do for
cards without a legacy YAML `min` value. Make sure the temperature is within
each zone's allowed range. Existing `input_number` helpers are not
automatically imported or deleted.

## Dashboard cards

Follow the [Evohome Plus Cards installation instructions](https://github.com/benwillcox/evohome-plus-cards)
to add the mode, zone and schedule cards. Marketplace normally registers the
dashboard resource automatically; YAML-managed resources require manual setup.
The [example dashboard](examples/sample-evohome-views.yaml) uses placeholder
entity IDs that you should replace with your own.

## Saving schedules

Each day needs one to six switchpoints. Duplicate times, invalid temperatures
and incomplete controller responses are rejected rather than silently changed.
Temperatures must be between 5°C and 35°C in 0.5°C steps; times are snapped to
ten-minute increments before checking for duplicates.
Reloading or switching zones warns before discarding unsaved edits.

After a write, the card reads the schedule back. If verification fails or the
returned schedule differs, the write may still have been applied. **Reload and
check the controller before retrying**, especially if the cloud is delayed.

## Actions

`evohome_plus.get_schedule` accepts `entity_id` and returns `entity_id`,
`is_dhw`, and `days`, a mapping of Monday through Sunday to switchpoints.
`evohome_plus.set_schedule` accepts `entity_id` and a `days` mapping containing
all seven days. Heating switchpoints use `time` and `temp`; hot-water
switchpoints use `time` and `state` (`On` or `Off`).

## Troubleshooting

- **Cards do not appear:** check the
  [cards troubleshooting guide](https://github.com/benwillcox/evohome-plus-cards#troubleshooting)
  and refresh the browser.
- **Entity unavailable or not found:** check the configured entity ID and
  ensure the underlying Evohome integration is connected.
- **Schedule read or write failed:** check the Home Assistant logs and the
  underlying Evohome connection. If a write or verification fails, reload and
  inspect the controller before retrying.
- **Cards show stale code after an update:** restart Home Assistant and
  hard-refresh the browser.

If you still need help, [open an issue](https://github.com/benwillcox/evohome-plus/issues).
