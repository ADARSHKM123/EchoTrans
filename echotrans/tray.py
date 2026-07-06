"""System tray icon (pystray) — the only UI EchoTrans has.

Icon color: grey = idle, green = recording, red-crossed = disabled.
The icon is drawn with Pillow at runtime, so there is no image asset to
bundle. (If you later switch to an .ico file, remember PyInstaller needs it
added as a data file.)
"""
from __future__ import annotations

import logging

import pystray
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

_GREY = (110, 118, 129, 255)
_GREEN = (63, 185, 80, 255)
_RED = (248, 81, 73, 255)


def _mic_icon(color, disabled: bool = False) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([24, 8, 40, 36], radius=8, fill=color)      # capsule
    d.arc([16, 22, 48, 48], start=0, end=180, fill=color, width=4)  # cradle
    d.line([32, 48, 32, 56], fill=color, width=4)                   # stem
    d.line([22, 56, 42, 56], fill=color, width=4)                   # base
    if disabled:
        d.line([10, 54, 54, 10], fill=_RED, width=6)
    return img


class Tray:
    """`app` is the EchoTransApp; the tray only flips its public toggles."""

    def __init__(self, app):
        self.app = app
        self._icons = {
            "idle": _mic_icon(_GREY),
            "recording": _mic_icon(_GREEN),
            "disabled": _mic_icon(_GREY, disabled=True),
        }
        self.icon = pystray.Icon(
            "EchoTrans", icon=self._icons["idle"],
            title="EchoTrans — local dictation", menu=self._menu(),
        )

    def _menu(self) -> pystray.Menu:
        app = self.app
        def model_item(name: str) -> pystray.MenuItem:
            # closures, not default-arg lambdas: pystray rejects extra params
            return pystray.MenuItem(
                name,
                lambda icon, item: app.switch_stt_model(name),
                checked=lambda item: app.stt_model_name == name,
                radio=True,
            )

        model_items = [model_item(n) for n in app.cfg.stt.model_choices]
        return pystray.Menu(
            pystray.MenuItem(
                "Enabled",
                lambda _icon, _item: app.set_enabled(not app.enabled),
                checked=lambda _item: app.enabled,
            ),
            pystray.MenuItem(
                "Hands-free mode",
                lambda _icon, _item: app.request_toggle_handsfree(),
                checked=lambda _item: app.handsfree,
            ),
            pystray.MenuItem(
                "LLM cleanup",
                lambda _icon, _item: app.toggle_cleanup(),
                checked=lambda _item: app.cfg.cleanup.enabled,
            ),
            pystray.MenuItem("Whisper model", pystray.Menu(*model_items)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda _icon, _item: app.quit()),
        )

    def set_state(self, state: str) -> None:
        """state: idle | recording | disabled"""
        self.icon.icon = self._icons[state]

    def notify(self, msg: str) -> None:
        try:
            self.icon.notify(msg, "EchoTrans")
        except Exception:  # not all platforms support notifications
            log.info("notify: %s", msg)

    def run(self) -> None:
        """Blocks; call on the main thread."""
        self.icon.run()

    def stop(self) -> None:
        self.icon.stop()
