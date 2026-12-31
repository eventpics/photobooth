"""Settings behind a PIN.

There is deliberately no master key. The software is downloadable, so a
universal key would sit in the ZIP and open every booth ever built. A forgotten
PIN is reset on the console instead, with set-pin.sh: whoever can open a shell
on the box already has it in hand, and needs no PIN for anything else either.
The setup script asks for the PIN, so no box keeps the default by accident.

The PIN is stored in plain text. For a four digit code the threat is a guest at
a party, not someone holding the config file - and if they hold the config file
they hold the whole box anyway. Being able to read it back is worth more here
than the illusion of protection.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from booth import palette
from booth.hardware.camera import LENS_DEFAULT
from booth.language import mark, plural, tr
from booth.session import MAX_COPIES


log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
LOCKOUT_S = 60


def _num(section, key, label, help_="", **kw):
    return {"section": section, "key": key, "label": label, "help": help_,
            "type": "number", **kw}


def _pct(section, key, label, help_="", **kw):
    """A fraction stored as 0..1 but shown as a percentage - nobody thinks in 0,15.

    `type` says what the value is and how it is stored; `widget` says what the
    finger gets. They are separate because the percentage has to be converted
    back to a fraction on the way into the configuration either way, and
    hanging that conversion on the choice of control would tie the two
    together for no reason.
    """
    return {"section": section, "key": key, "label": label, "help": help_,
            "type": "percent", "min": 0, "max": 100, "step": 5,
            "unit": "%", **kw}


def _slider(section, key, label, help_="", **kw):
    """A value you judge by looking at the picture, not by reading the number."""
    return {"section": section, "key": key, "label": label, "help": help_,
            "type": "slider", **kw}


def _choice(section, key, label, options, help_="", nested="", **kw):
    """A choice among fixed options.

    Not a text field: anyone typing here will mistype, and the keyboard covers
    exactly the explanation they need while they do it.
    """
    field = {"section": section, "key": key, "label": label, "help": help_,
             "type": "choice", "options": list(options), **kw}
    if nested:
        field["nested"] = nested
    return field


def _text(section, key, label, help_=""):
    return {"section": section, "key": key, "label": label, "help": help_, "type": "text"}


def _secret(section, key, label, help_=""):
    """A value that is shown but not given away.

    Only the first few characters go out, the rest as asterisks. If exactly
    that mask comes back, nobody typed anything and the stored value stays.
    """
    return {"section": section, "key": key, "label": label, "help": help_,
            "type": "secret"}


def _bool(section, key, label, help_="", **kw):
    return {"section": section, "key": key, "label": label, "help": help_,
            "type": "bool", **kw}


#: Only what a host actually decides. Anything that has one sensible answer is
#: no longer a setting: every picture is triggered by the guests, an unanswered
#: picture is kept, and whether a frame is drawn follows from the layout.
SCHEMA: dict[str, list[dict[str, Any]]] = {
    "Kamera": [
        # `normal` is where the value usually lies, in the units on screen.
        # The page marks it on the slider: a bare slider asks for a number
        # that nobody but a photographer knows.
        # In stops, the unit every camera uses for this, a quarter at a time.
        # On screen it is counted in steps from the normal one.
        _slider("camera", "exposure_bias_ev", mark("Helligkeit der Fotos"),
                mark("Wirkt sofort. Im Livebild siehst du, wie das Foto wird."),
                min=-2, max=1, step=0.25, default=-0.25, normal=(-0.25, -0.25),
                nested="controls"),
        _slider("camera", "exposure_time_us", mark("Belichtungszeit"),
                mark("Kurz friert Bewegung ein, lang macht das Foto heller."),
                min=1000, max=120000, step=500, unit="µs", log=True,
                normal=(4000, 17000), nested="controls"),
        _slider("camera", "analogue_gain", mark("Verstärkung"),
                mark("Mehr macht das Foto heller, aber auch körniger."),
                min=1, max=16, step=0.1, normal=(1, 8), nested="controls"),
        _slider("camera", "colour_gain_red", mark("Rot"), mark("Mehr wirkt wärmer."),
                min=0.5, max=4, step=0.05, nested="controls"),
        _slider("camera", "colour_gain_blue", mark("Blau"), mark("Mehr wirkt kühler."),
                min=0.5, max=4, step=0.05, nested="controls"),
        # Not in metres. The motor's scale is wrong by a factor of two on some
        # modules, and a host who reads "0,9 m" while the guests stand at two
        # corrects a setting that was right. The page counts it in steps from
        # what was measured.
        _slider("camera", "lens_position", mark("Schärfe"),
                mark("Näher heißt: näher an der Box. Das Einmessen findet die richtige Stelle."),
                min=0, max=2, step=0.05, nudge=0.1, default=LENS_DEFAULT,
                normal=(LENS_DEFAULT, LENS_DEFAULT), nested="controls"),
        _choice("camera", "noise_reduction", mark("Körnung glätten"), [
            ("fast", mark("Wenig (normal)")),
            ("high", mark("Stark, Haut wird weich")),
            ("minimal", mark("Fast gar nicht")),
            ("off", mark("Aus")),
        ], mark("Normal ist „Wenig“: Etwas Korn sieht man auf einem Abzug kaum, weichgezeichnete "
                "Gesichter schon."), nested="controls",
           # What the camera does when nothing is stored, see
           # hardware/camera.py. Without it the field stood there empty.
           default="fast"),
    ],
    "Ablauf": [
        # In the order the guests go through them: the page shows them as a
        # row of steps, each with what is normal under it.
        _num("booth", "countdown_s", mark("Countdown"),
             mark("So lange zählt die Box vor jedem Bild herunter."),
             min=1, max=15, unit="s", normal=5),
        _num("booth", "await_s", mark("Nächstes Bild"),
             mark("Nur bei einer Serie: So lange wartet die Box, bis jemand das nächste Bild "
                  "auslöst. Danach verwirft sie die Serie."),
             min=10, max=300, step=5, unit="s", normal=120),
        _num("booth", "review_s", mark("Behalten oder löschen"),
             mark("So lange steht die Frage da. Ohne Antwort behält die Box das Bild."),
             min=5, max=180, step=5, unit="s", normal=60),
        _num("booth", "done_s", mark("Fertiges Bild"),
             mark("So lange bleibt es stehen, zum Drucken und für das Handy. Danach kommt die "
                  "Startseite."),
             min=5, max=180, step=5, unit="s", normal=60),
    ],
    "Bilder und Druck": [
        _bool("booth", "printing_enabled", mark("Drucken erlauben"),
              mark("Nach jedem Bild fragt die Box „Ausdrucken?“, sobald ein Drucker angesteckt "
                   "ist.")),
        # Buttons and not a slider: four values, all of them in view.
        _num("booth", "print_max_copies", mark("Ausdrucke je Bild"),
             mark("So oft darf ein Gast dasselbe Bild höchstens drucken."),
             min=1, max=MAX_COPIES, default=MAX_COPIES, widget="segments"),
        _bool("booth", "gallery_enabled", mark("Letzte Bilder auf der Startseite"),
              mark("Neben dem Livebild, zum Nachdrucken. Jeder an der Box sieht damit auch die "
                   "Bilder der anderen.")),
        # Six at most: seven would be 968 pixels tall and would hit the bar
        # at the top. Six a side is twelve - divisible by three and by four,
        # so every series is shown complete.
        _num("booth", "gallery_count", mark("Bilder je Seite"),
             mark("So viele stehen links und so viele rechts vom Livebild."),
             min=1, max=6, default=6, widget="segments"),
    ],
    "EventPics-Galerie": [
        _bool("eventpics", "enabled", mark("Bilder in die Galerie laden"),
              mark("Sobald die Gäste ein Bild behalten, geht es von selbst hoch.")),
        _secret("eventpics", "api_key", mark("API-Schlüssel"),
                mark("Aus deinem EventPics-Konto. Sichtbar bleiben nur die ersten vier Zeichen.")),
        _bool("eventpics", "upload_shots", mark("Auch die Einzelaufnahmen laden"),
              mark("Sonst kommt nur das fertige Blatt in die Galerie.")),
    ],
    "Licht": [
        _choice("light", "kind", mark("Art der Leuchte"), [
            ("godox", mark("Godox über Bluetooth")),
            ("dmx", mark("Scheinwerfer am DMX-Bus")),
            ("pwm", mark("Selbstgebaute 12-V-Fläche am MOSFET")),
            ("none", mark("Keine Steuerung, die Leuchte brennt durch")),
        ], mark("Woran die Box die Helligkeit regelt. Die Einzelheiten zu DMX und Bluetooth stehen "
                "unter Erweitert.")),
        # Sliders, not number pads: brightness is judged by looking at the
        # live picture beside it, never by reading a figure. Both sit on the
        # same page as the camera preview for exactly that reason.
        # Step of one, not the five the other percentages use: between 20 and
        # 25 per cent there is a visible difference in the picture, and the
        # live view next to the slider is what the value is judged by. Minus
        # and plus take five at a time.
        _pct("gpio", "light_idle_duty", mark("Licht vor dem Foto"),
             mark("Brennt dauerhaft. Die Gäste können es oben rechts selbst verstellen."),
             widget="slider", step=1, nudge=5, normal=(0, 30)),
        _pct("gpio", "light_capture_duty", mark("Licht beim Foto"),
             mark("Geht nur für den Moment der Aufnahme an."),
             widget="slider", step=1, nudge=5),
        _bool("gpio", "light_auto_search", mark("Licht beim Foto selbst suchen"),
              mark("Beim Einmessen stellt die Box das Licht so, dass Bewegung nicht verwischt. "
                   "Geht aus, sobald du es selbst verstellst."), default=True),
        # Buttons and a number pad rather than a slider: here one exact value
        # matters, 4000 and not somewhere between 3900 and 4100, and a finger
        # does not hit that on a slider.
        _num("light", "cct", mark("Farbtemperatur"),
             mark("Normal für drinnen sind 3000 bis 4500 K. 5600 K ist Tageslicht und wirkt am "
                  "Abend kalt."),
             min=2800, max=6500, step=100, unit="K"),
    ],
}

#: The caption band grows with the type, but only until it takes 45 % of the
#: sheet. Past that the setting would have no visible effect at all.
CAPTION_MM_MIN, CAPTION_MM_MAX = 2.0, 16.0

#: Rarely touched, hidden until someone asks for it.
ADVANCED: dict[str, list[dict[str, Any]]] = {
    mark("Anschlüsse"): [
        _num("gpio", "light_pin", mark("Licht (PWM)"), mark("GPIO-Nummer, Vorgabe 18"),
             min=0, max=27),
        _num("gpio", "shutter_pin", mark("Auslöseknopf"), mark("GPIO-Nummer, Vorgabe 17"),
             min=0, max=27),
        _num("gpio", "light_pwm_frequency", mark("PWM-Frequenz"),
             mark("Zu niedrig gibt Streifen im Bild, zu hoch kommt das MOSFET-Modul nicht mehr mit "
                  "und das Dimmen wird unbrauchbar. 2000 ist gemessen gut."),
             min=1, max=20000, step=10, unit="Hz"),
        _num("gpio", "light_ramp_ms", mark("Vorlaufzeit des Lichts"),
             mark("So lange vor dem Auslösen geht das Aufnahmelicht an. Kurz ist angenehmer für "
                  "die Gäste und spart Wärme. Eine Godox bekommt immer mindestens 700 ms, so lange "
                  "braucht sie bis zur vollen Helligkeit."),
             min=100, max=2000, step=50, unit="ms"),
    ],
    mark("Licht"): [
        _text("light", "dmx_port", mark("DMX-Anschluss"),
              mark("Nur bei dmx. /dev/ttyUSB0 für einen USB-Adapter, /dev/serial0 für einen MAX485 "
                   "am Stiftleistenstecker.")),
        _num("light", "dmx_channel", mark("DMX-Kanal"),
             mark("Nur bei dmx. Der Kanal, auf dem der Dimmer des Scheinwerfers liegt."),
             min=1, max=512),
        _text("light", "address", mark("Bluetooth-Adresse"),
              mark("Nur bei godox. Steht nach dem Einrichten im Protokoll, Form "
                   "AA:BB:CC:DD:EE:FF.")),
        _text("light", "mesh_state", mark("Mesh-Schlüsseldatei"),
              mark("Nur bei godox. Leer lassen für godox-mesh-state.json neben der Software.")),
    ],
    mark("USB-Stick"): [
        _bool("usb", "require_marker", mark("Nur den eigenen Stick beschreiben"),
              mark("Verhindert, dass der Stick eines Gastes den ganzen Abend bekommt")),
    ],
}


def all_fields() -> dict[str, dict[str, Any]]:
    out = {}
    for groups in (SCHEMA, ADVANCED):
        for group in groups.values():
            for field in group:
                out[f"{field['section']}.{field['key']}"] = field
    return out


_PIN_RE = re.compile(r"^\d{4}$")


class AdminAuth:
    """PIN check with a lockout. A forgotten PIN is reset with set-pin.sh."""

    #: What every booth starts with. It is in the public source code, so the
    #: welcome screen does not let anybody keep it.
    DEFAULT_PIN = "1234"

    def __init__(self, config) -> None:
        self.config = config
        self._failures = 0
        self._locked_until = 0.0

    # -- pin ---------------------------------------------------------------
    @property
    def pin(self) -> str:
        return str(self.config.section("booth").get("pin", self.DEFAULT_PIN))

    def set_pin(self, new: str) -> dict[str, Any]:
        if not _PIN_RE.match(new or ""):
            return {"ok": False, "error": tr("Die PIN muss aus genau vier Ziffern bestehen")}
        self.config.section("booth")["pin"] = new
        self.config.save()
        log.info("Admin PIN changed")
        return {"ok": True}

    def locked_for(self) -> float:
        return max(0.0, round(self._locked_until - time.monotonic(), 1))

    def login(self, pin: str) -> dict[str, Any]:
        if self.locked_for() > 0:
            return {"ok": False, "error": tr("Gesperrt, noch {n} Sekunden",
                                             n=round(self.locked_for()))}
        if pin != self.pin:
            self._failures += 1
            if self._failures >= MAX_ATTEMPTS:
                self._locked_until = time.monotonic() + LOCKOUT_S
                self._failures = 0
                return {"ok": False, "error": tr("Zu viele Versuche, {n} Sekunden gesperrt",
                                                 n=LOCKOUT_S)}
            left = MAX_ATTEMPTS - self._failures
            return {"ok": False, "error": plural(left, "Falsche PIN, noch {n} Versuch",
                                                 "Falsche PIN, noch {n} Versuche")}
        self._failures = 0
        return {"ok": True}


def eventpics_info(config) -> dict[str, Any]:
    """What the interface needs to know about the gallery - minus the key."""
    from .eventpics import maskieren  # noqa: PLC0415

    cfg = config.section("eventpics")
    schluessel = str(cfg.get("api_key", "")).strip()
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "configured": bool(schluessel and str(cfg.get("link_id", "")).strip()),
        "api_key_masked": maskieren(schluessel),
        "link_id": str(cfg.get("link_id", "")),
        "album_id": str(cfg.get("album_id", "")),
        "event_title": str(cfg.get("event_title", "")),
    }


def _scenes():
    from .scenes import build_scenes  # noqa: PLC0415

    return build_scenes()


def _entries(booth_cfg: dict[str, Any]):
    """The guests' menu, however this box happens to store it."""
    from .choices import from_config, migrate  # noqa: PLC0415

    eintraege = from_config(booth_cfg.get("guest_choices"))
    if eintraege:
        return eintraege
    return migrate(list(booth_cfg.get("enabled_layouts") or []),
                   str(booth_cfg.get("background_style") or ""))


def _in_words(table: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """The fields in the language of the booth. The groups keep their names: they are keys."""
    return {group: [{**field, "label": tr(field["label"]), "help": tr(field.get("help", "")),
                     **({"options": [(value, tr(name)) for value, name in field["options"]]}
                        if "options" in field else {})}
                    for field in fields] for group, fields in table.items()}


def read_settings(config) -> dict[str, Any]:
    """Everything the settings area shows, in display units.

    Per cent instead of 0..1, the key masked. The web page and the native
    interface read the same thing.
    """
    values: dict[str, Any] = {}
    for path, field in all_fields().items():
        section = config.section(field["section"])
        if field.get("nested"):
            section = section.get(field["nested"], {})
        # With the default, not bare: a configuration written before a
        # setting existed has no entry for it, and a slider handed None has
        # nothing to show. Upgrading should not mean editing JSON by hand.
        raw = section.get(field["key"], field.get("default"))
        if field["type"] == "percent" and raw is not None:
            raw = round(float(raw) * 100)
        elif field["type"] == "secret":
            from .eventpics import maskieren  # noqa: PLC0415
            raw = maskieren(str(raw or ""))
        elif field["type"] == "number" and raw is not None:
            # A limit may have been lowered since the value was stored, and a
            # row of four buttons cannot show a six.
            raw = max(field.get("min", raw), min(field.get("max", raw), raw))
        values[path] = raw
    from .captions import capitals_tall  # noqa: PLC0415
    from .layouts import build_layouts  # noqa: PLC0415
    from .overlays import BACKGROUNDS, FONTS, GROUPS  # noqa: PLC0415
    booth_cfg = config.section("booth")
    tall = capitals_tall(str(booth_cfg.get("event_title", "")),
                         str(booth_cfg.get("event_subtitle", "")))
    return {
        "schema": _in_words(SCHEMA),
        "advanced": _in_words(ADVANCED),
        "values": values,
        "event": {"title": booth_cfg.get("event_title", ""),
                  "subtitle": booth_cfg.get("event_subtitle", "")},
        "layouts": [lay.to_dict() for lay in
                    build_layouts(float(booth_cfg.get("caption_size_mm", 4.5)), tall).values()],
        # Several formats may be on at once: the guests switch between them
        # on the start screen. The first one in the list is what the booth
        # starts with.
        # What the guests may pick, as entries. Resolved, so the page always
        # gets a list even on a box whose config still holds only the two
        # old settings.
        "guest_choices": [c.to_dict() for c in _entries(booth_cfg)],
        # Scenes stand beside the designs in the catalogue: both are a
        # finished template, and the tap on either means the same thing.
        "scenes": [{**s.to_dict(), "colour": s.background_colour, "groups": s.groups,
                    "order": s.order} for s in _scenes().values()],
        "active_layouts": list(booth_cfg.get("enabled_layouts") or []),
        "active_layout": (booth_cfg.get("enabled_layouts") or [None])[0],
        "backgrounds": [{"id": k, "name": tr(v["name"]),
                         "base": "#%02X%02X%02X" % v["base"],
                         "groups": list(v.get("groups") or ["Schlicht"]),
                         # Artwork needs a rendered thumbnail; a flat colour
                         # does not, the swatch simply shows the colour.
                         "art": bool(v.get("art"))}
                        for k, v in BACKGROUNDS.items()],
        "groups": list(GROUPS),
        "active_background": booth_cfg.get("background_style", "creme"),
        "eventpics": eventpics_info(config),
        "fonts": [{"id": k, "name": tr(v["name"])} for k, v in FONTS.items()],
        "caption": {"font": booth_cfg.get("caption_font", "serif"),
                    "colour": booth_cfg.get("caption_colour", ""),
                    "size_mm": booth_cfg.get("caption_size_mm", 4.5),
                    "align": booth_cfg.get("caption_align", "center")},
    }


def apply_settings(config, camera, payload: dict[str, Any]) -> dict[str, Any]:
    """Take over changed settings and save them.

    One unusable value does not take the whole save down: it lands in
    "rejected", everything else is applied.
    """
    known = all_fields()
    changed: list[str] = []
    rejected: list[str] = []
    for path, raw in (payload.get("values") or {}).items():
        field = known.get(path)
        if field is None:
            continue
        # One unusable value must not take the whole save down with it -
        # the host would lose every other change they just made.
        try:
            if field["type"] == "secret":
                from .eventpics import maskieren  # noqa: PLC0415
                text = str(raw or "").strip()
                alt_wert = str(config.section(field["section"]).get(field["key"], ""))
                # The mask handed back means nothing was typed.
                if not text or text == maskieren(alt_wert):
                    continue
                value: Any = text
            elif field["type"] == "bool":
                value = bool(raw)
            elif field["type"] in ("number", "percent", "slider"):
                if raw is None or raw == "":
                    raise ValueError("empty")
                value = float(raw)
                if field.get("min") is not None:
                    value = max(float(field["min"]), value)
                if field.get("max") is not None:
                    value = min(float(field["max"]), value)
                if value == int(value) and float(field.get("step", 1)) >= 1:
                    value = int(value)
                if field["type"] == "percent":
                    value = round(value / 100.0, 3)
            elif field["type"] == "choice":
                value = str(raw if raw is not None else "")
                if value not in [wert for wert, _ in field["options"]]:
                    raise ValueError(f"{value!r} is not one of the options")
            else:
                value = str(raw if raw is not None else "")
        except (TypeError, ValueError):
            rejected.append(path)
            continue
        section = config.section(field["section"])
        if field.get("nested"):
            section = section.setdefault(field["nested"], {})
        if section.get(field["key"]) != value:
            section[field["key"]] = value
            changed.append(path)
    ep = payload.get("eventpics")
    if isinstance(ep, dict):
        ep_cfg = config.section("eventpics")
        for schluessel in ("link_id", "album_id", "event_title"):
            if schluessel in ep:
                wert = str(ep[schluessel])[:120]
                if ep_cfg.get(schluessel) != wert:
                    ep_cfg[schluessel] = wert
                    changed.append(f"eventpics.{schluessel}")

    farben = payload.get("theme")
    if isinstance(farben, dict):
        theme_cfg = config.section("theme")
        for key, raw in farben.items():
            if key == "scheme":
                wert = str(raw or "")
                if wert not in palette.SCHEMES:
                    rejected.append("theme.scheme")
                    continue
            elif key in palette.ROLES:
                # Empty is valid and means "use the scheme's value again" -
                # that is the way back, without a button of its own.
                wert = str(raw or "").strip()
                if wert and not palette.is_colour(wert):
                    rejected.append(f"theme.{key}")
                    continue
            else:
                continue
            if theme_cfg.get(key) != wert:
                theme_cfg[key] = wert
                changed.append(f"theme.{key}")

    booth_cfg = config.section("booth")

    def put(key: str, value: Any) -> None:
        """Write only what really differs, so the log names actual changes
        and the card is not rewritten for every keystroke."""
        if booth_cfg.get(key) != value:
            booth_cfg[key] = value
            changed.append(f"booth.{key}")

    if "active_layout" in payload:
        put("enabled_layouts", [str(payload["active_layout"])])
    if "guest_choices" in payload:
        # Written through the model, so a typo in the screen cannot put an
        # unknown design or arrangement into the file.
        from .choices import from_config as _lies  # noqa: PLC0415

        eintraege = _lies(payload["guest_choices"])
        if eintraege:
            put("guest_choices", [c.to_dict() for c in eintraege])
    if "active_layouts" in payload:
        gewaehlt = [str(x) for x in (payload["active_layouts"] or []) if str(x)]
        # Never all of them off: the booth would have nothing to take.
        if gewaehlt:
            put("enabled_layouts", gewaehlt)
    if "active_background" in payload:
        put("background_style", str(payload["active_background"]))
    for key, target in (("event_title", "title"), ("event_subtitle", "subtitle")):
        if target in (payload.get("event") or {}):
            put(key, str(payload["event"][target]))
    for key, target, cast in (("caption_font", "font", str),
                              ("caption_colour", "colour", str),
                              ("caption_align", "align", str),
                              ("caption_size_mm", "size_mm", float)):
        if target in (payload.get("caption") or {}):
            value = cast(payload["caption"][target])
            if key == "caption_size_mm":
                # Above 16 mm the band hits its ceiling and nothing more
                # happens - a setting that does nothing must not be storable.
                value = round(max(CAPTION_MM_MIN, min(CAPTION_MM_MAX, value)), 1)
            put(key, value)
    if changed:
        config.save()
    # Camera values only take effect once they are pushed to the sensor.
    if any(p.startswith("camera.") for p in changed):
        camera.apply_controls(config.section("camera").get("controls", {}))
    log.info("Settings changed: %s", ", ".join(changed) or "nothing")
    if rejected:
        log.warning("Settings rejected: %s", ", ".join(rejected))
    return {"ok": True, "changed": changed, "rejected": rejected}
