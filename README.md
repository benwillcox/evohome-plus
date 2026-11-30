# Evohome Plus

Evohome Plus adds schedule actions to an existing Home Assistant Honeywell
Evohome integration. It does not replace the built-in integration or ask for
another set of credentials. Install
[Evohome Plus Cards](https://github.com/benwillcox/evohome-plus-cards) separately
for dashboard controls and the visual schedule editor.

- Read and write seven-day heating and hot-water schedules.
- Use the companion cards to edit schedules and control modes and zones.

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
Assistant.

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
