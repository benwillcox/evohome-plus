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
- Show zone low-battery warnings and optionally notify you about Evohome faults.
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
integration entry, as do the zone sensors, fault notifications and
circulation-pump controls.

### Hot-water circulation pumps

Open **Settings > Devices & services > Evohome Plus > Configure** and choose
**Add hot water circulation pump**. Select the Evohome controller, hot-water
entity and pump relay switch, then set a name, run duration and start-to-start
interval. For example, run for 5 minutes every 60 minutes. The interval must
be longer than the run duration.

Choose the Evohome hot-water schedule or a custom daily window, which can cross
midnight. The pump runs only while hot water is on and the system is not Away.
A hot-water on/boost override bypasses a custom window. Each relay can belong
to one pump configuration.

Save the settings form to apply changes. Use the same screen to edit, disable
or remove pumps. Each pump has a status sensor. The first cycle starts
immediately when eligible, including after a restart. Manual switch changes
last until the next automatic event; a manually started pump may remain on
when hot water is off or the system is Away.

This feature is for convenience, not Legionella control. Consult qualified
professionals about the circulation strategy and installation. Home Assistant
cannot guarantee an off command reaches a disconnected relay or run its timer
during an outage. Configure an independent device-side maximum-on timer or
other suitable hardware safeguard.

### Zone temperature sensors

Evohome Plus creates a temperature sensor for each recognised zone, so you can
view its temperature history and long-term statistics in Home Assistant.
Existing template sensors are not changed, and their history is not transferred
to the new sensors.

### Zone heat-call sensors

Each recognised zone also gets a sensor that turns on when its current
temperature is below its target. This is an estimate of heating demand, not a
direct measurement of valve or boiler activity.

### Fault notifications and zone batteries

Evohome Plus provides a low-battery sensor for each recognised zone. The
companion cards can also show battery and fault warnings.

To receive fault alerts, open **Settings > Devices & services > Evohome Plus >
Configure** and choose your notification destinations. You can also show alerts
in Home Assistant's Notifications panel. Phones must first be set up with the
Home Assistant Companion app. Leave both options empty or off if you don't want
notifications.

Alerts cover faults reported by Evohome for controllers, zones and hot water,
including low batteries and communication faults. You'll also be notified
when a reported fault clears. Missing or unavailable data does not produce a
separate offline alert. Fault reporting and timing depend on Evohome.

Evohome generally identifies the zone rather than an individual device. If a
zone has several radiator valves, check the battery symbol on each valve.
Avoid selecting two notification destinations for the same phone, or running
another low-battery automation alongside this feature, unless you want
duplicate alerts.

### HR92 reset guard

The optional HR92 reset guard warns when a zone unexpectedly changes to a
20°C temporary override. Enable it under **Settings > Devices & services >
Evohome Plus > Configure** and select at least one notification destination.
It watches zones from the standard Evohome integration and uses the same
destinations as fault notifications.

Automatic schedule restoration is a separate option and is off by default. It
checks the zone again before attempting to clear the override and reports
whether Home Assistant confirms the zone has returned to its schedule.
**A deliberate physical adjustment to 20°C can look like a reset and may be
cleared if automatic restoration is enabled.** Detection and verification can
be delayed by Evohome's cloud updates.

Disable any existing HR92 reset guard blueprint automation to avoid duplicate
alerts or competing restoration attempts.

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
