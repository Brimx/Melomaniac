"""Bandeja nativa de Linux mediante StatusNotifierItem y DBusMenu."""
import asyncio

from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus
from dbus_next.constants import PropertyAccess
from dbus_next.service import ServiceInterface, dbus_property, method, signal

_READ = PropertyAccess.READ
_WATCHER = "org.kde.StatusNotifierWatcher"
_MENU = "/Menu"


class Item(ServiceInterface):
    def __init__(self, tray):
        super().__init__("org.kde.StatusNotifierItem")
        self.tray = tray

    @dbus_property(access=_READ)
    def Category(self) -> "s":
        return "ApplicationStatus"

    @dbus_property(access=_READ)
    def Id(self) -> "s":
        return "melomaniac"

    @dbus_property(access=_READ)
    def Title(self) -> "s":
        return "Melomaniac"

    @dbus_property(access=_READ)
    def Status(self) -> "s":
        return "Active"

    @dbus_property(access=_READ)
    def Menu(self) -> "o":
        return _MENU

    @dbus_property(access=_READ)
    def IconName(self) -> "s":
        return str(self.tray.icon_path)

    @method()
    def Activate(self, x: "i", y: "i"):
        self.tray.select("open")


class Menu(ServiceInterface):
    def __init__(self, tray):
        super().__init__("com.canonical.dbusmenu")
        self.tray = tray
        self.revision = 1
        self.ids = ("root", "track", "open", "downloads", "playpause", "prev", "next", "sync", "pause", "quit")

    @dbus_property(access=_READ)
    def Version(self) -> "u":
        return 3

    @signal()
    def LayoutUpdated(self, revision, parent) -> "ui":
        return [revision, parent]

    def refresh(self):
        self.revision += 1
        self.LayoutUpdated(self.revision, 0)

    @method()
    def GetLayout(self, parent: "i", depth: "i", properties: "as") -> "u(ia{sv}av)":
        children = []
        for action, label in self.tray.actions():
            props = {"label": Variant("s", label)}
            if action == "track":
                props["enabled"] = Variant("b", False)
            children.append(Variant("(ia{sv}av)", [self.ids.index(action), props, []]))
        return [self.revision, [parent, {"children-display": Variant("s", "submenu")}, children]]

    @method()
    def AboutToShow(self, item: "i") -> "b":
        return False

    @method()
    def Event(self, item: "i", event: "s", data: "v", timestamp: "u"):
        if event == "clicked" and 0 < item < len(self.ids):
            self.tray.select(self.ids[item])


async def run(tray):
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    bus = await MessageBus().connect()
    try:
        menu = Menu(tray)
        tray.stop = lambda: loop.call_soon_threadsafe(stopped.set)
        tray.refresh = lambda: loop.call_soon_threadsafe(menu.refresh)
        bus.export("/StatusNotifierItem", Item(tray))
        bus.export(_MENU, menu)

        def registration():
            return Message(
                destination=_WATCHER, path="/StatusNotifierWatcher", interface=_WATCHER,
                member="RegisterStatusNotifierItem", signature="s", body=[bus.unique_name],
            )

        def on_message(message):
            # La barra puede arrancar después del residente o reiniciarse.
            if (message.message_type == MessageType.SIGNAL and message.member == "NameOwnerChanged"
                    and message.body[0] == _WATCHER and message.body[2]):
                bus.send(registration())

        bus.add_message_handler(on_message)
        await bus.call(Message(
            destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus", member="AddMatch", signature="s",
            body=[f"type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='{_WATCHER}'"],
        ))
        response = await bus.call(registration())
        if response.message_type == MessageType.ERROR and not tray.background:
            raise RuntimeError("StatusNotifierWatcher unavailable")
        def send_notice(message):
            loop.call_soon_threadsafe(bus.send, Message(
                destination="org.freedesktop.Notifications", path="/org/freedesktop/Notifications",
                interface="org.freedesktop.Notifications", member="Notify", signature="susssasa{sv}i",
                body=["Melomaniac", 0, str(tray.icon_path), "Melomaniac", message, [], {}, -1],
            ))

        tray._send_notice = send_notice
        tray.ready()
        await stopped.wait()
    finally:
        bus.disconnect()
