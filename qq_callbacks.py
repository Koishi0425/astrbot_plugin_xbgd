"""Receive this guide's QQ keyboard callbacks on the existing botpy clients."""

from collections.abc import Awaitable, Callable, Iterable
from inspect import isawaitable
from typing import Any

_INTERACTION_INTENT = 1 << 26
_HANDLER = "on_interaction_create"
_MISSING = object()
_ClickHandler = Callable[[Any, Any], Awaitable[None]]


class _PageListener:
    """Chain one botpy instance handler without replacing unrelated callbacks."""

    def __init__(self, client: Any, handle: _ClickHandler, armed: bool):
        """Remember both instance and inherited handlers so they can be restored.

        Args:
            client: Official QQ botpy client.
            handle: Plugin callback for a guide button.
            armed: Whether the interaction intent was set before gateway startup.
        """
        self.client = client
        self.handle: _ClickHandler | None = handle
        self.armed = armed
        self.previous = getattr(client, _HANDLER, None)
        self.previous_local = vars(client).get(_HANDLER, _MISSING)

    async def __call__(self, interaction: Any) -> None:
        """Dispatch a guide click or let the previous listener handle the event.

        Args:
            interaction: Parsed botpy interaction.
        """
        resolved = getattr(getattr(interaction, "data", None), "resolved", None)
        data = getattr(resolved, "button_data", None)
        if (
            self.handle is not None
            and getattr(interaction, "type", None) == 11
            and isinstance(data, str)
            and data.startswith("xbgd:page:")
        ):
            await self.handle(self.client, interaction)
        elif self.previous is not None:
            result = self.previous(interaction)
            if isawaitable(result):
                await result

    def detach(self) -> None:
        """Disable this listener even if another plugin subsequently wrapped it."""
        self.handle = None
        if getattr(self.client, _HANDLER, None) is self:
            if self.previous_local is _MISSING:
                delattr(self.client, _HANDLER)
            else:
                setattr(self.client, _HANDLER, self.previous_local)


class QQCallbacks:
    """Manage callback listeners across plugin reloads and QQ platform restarts."""

    def __init__(self, handle: _ClickHandler):
        """Create a registry for the plugin's page handler.

        Args:
            handle: Coroutine receiving the botpy client and its button interaction.
        """
        self._handle = handle
        self._listeners: dict[int, _PageListener] = {}
        self._closed = False

    def bind(self, client: Any, platform_name: str) -> bool:
        """Attach the handler if this transport can receive interaction events.

        Args:
            client: Official QQ client attached to an adapter or incoming event.
            platform_name: AstrBot platform type for the client.

        Returns:
            Whether callback buttons can be sent on this client. Webhook delivery
            also requires the interaction event subscription on QQ's dashboard.
        """
        if (
            self._closed
            or platform_name not in {"qq_official", "qq_official_webhook"}
            or not callable(getattr(client, "ws_dispatch", None))
        ):
            return False
        listener = self._listeners.get(id(client))
        armed = listener is not None and listener.armed
        if platform_name == "qq_official":
            intents = getattr(client, "intents", None)
            if not isinstance(intents, int):
                return False
            if getattr(client, "_connection", _MISSING) is None:
                # botpy snapshots this mask into each shard when it starts.
                client.intents = intents | _INTERACTION_INTENT
                armed = True
            else:
                sessions = [
                    getattr(ws, "_session", {})
                    for ws in getattr(client, "_active_websockets", ())
                ]
                if sessions:
                    if not all(
                        s.get("intent", 0) & _INTERACTION_INTENT for s in sessions
                    ):
                        return False
                elif not (armed and intents & _INTERACTION_INTENT):
                    # A running socket cannot acquire additional intents in place.
                    return False
        if listener is not None and getattr(client, _HANDLER, None) is listener:
            listener.armed = armed
            return True
        if listener is not None:
            listener.detach()
        listener = _PageListener(client, self._handle, armed)
        setattr(client, _HANDLER, listener)
        self._listeners[id(client)] = listener
        return True

    def sync(self, platforms: Iterable[Any]) -> None:
        """Register existing and newly created clients and release removed ones.

        Args:
            platforms: Active AstrBot platform instances.
        """
        live = set()
        for platform in platforms:
            name = platform.meta().name
            if name in {"qq_official", "qq_official_webhook"}:
                client = platform.client
                live.add(id(client))
                self.bind(client, name)
        for key in self._listeners.keys() - live:
            self._listeners.pop(key).detach()

    def close(self) -> None:
        """Unregister callbacks when AstrBot unloads this plugin."""
        self._closed = True
        for listener in self._listeners.values():
            listener.detach()
        self._listeners.clear()
