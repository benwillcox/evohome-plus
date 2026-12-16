"""Send notifications to the destinations selected in Evohome Plus."""

from homeassistant.exceptions import HomeAssistantError

from .const import BATTERY_PERSISTENT, BATTERY_TARGETS

PERSISTENT = "persistent"


def notification_targets(entry):
    """Return configured notification destinations."""
    targets = list(entry.options.get(BATTERY_TARGETS, []))
    if entry.options.get(BATTERY_PERSISTENT, False):
        targets.append(PERSISTENT)
    return targets


async def send_notification(hass, target, title, message, notification_id):
    """Send one notification, raising an error if delivery fails."""
    if target == PERSISTENT:
        await hass.services.async_call(
            "persistent_notification", "create",
            {"title": title, "message": message, "notification_id": notification_id},
            blocking=True,
        )
    elif target.startswith("entity:"):
        entity_id = target.removeprefix("entity:")
        target_state = hass.states.get(entity_id)
        if target_state is None or target_state.state == "unavailable":
            raise HomeAssistantError(f"Notification entity {entity_id} is unavailable")
        await hass.services.async_call(
            "notify", "send_message",
            {"entity_id": entity_id, "title": title, "message": message},
            blocking=True,
        )
    elif target.startswith("service:"):
        service = target.removeprefix("service:")
        if not hass.services.has_service("notify", service):
            raise HomeAssistantError(f"Notification action notify.{service} is unavailable")
        await hass.services.async_call(
            "notify", service, {"title": title, "message": message}, blocking=True,
        )
    else:
        raise ValueError(f"Invalid notification target: {target}")
