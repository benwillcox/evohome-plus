"""UI setup for Evohome Plus."""

from homeassistant import config_entries


class EvohomePlusConfigFlow(config_entries.ConfigFlow, domain="evohome_plus"):
    """Create one configuration entry without requesting additional credentials."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Confirm the integration setup."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="Evohome Plus", data={})
        return self.async_show_form(step_id="user")
