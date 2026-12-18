"""Display-only units and practical increments for Studio numeric controls.

Native parameter bounds and values remain unchanged; conversion happens only
at the UI boundary. Keep small increments for discrete and precision controls.
"""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class NumberDisplay:
    factor: float
    suffix: str
    minimum: float
    maximum: float
    step: float
    decimals: int

    def display(self, native):
        return round(float(native) * self.factor, self.decimals)

    def native(self, displayed):
        return round(float(displayed) / self.factor, 12)


def _places(value):
    return max(0, -Decimal(str(round(float(value), 10))).normalize().as_tuple().exponent)


def number_display(spec, feature="", value=None):
    key = spec["key"]
    low, high = float(spec["min"]), float(spec["max"])
    default = float(spec["default"] if value is None else value)
    raw_step = float(spec.get("step") or .01)
    unit = spec.get("unit") or ""
    discrete = (spec.get("type") == "enum" or key in {"reverse", "easing", "seed", "scope", "points", "blend_mode"}
                or key == "direction" and low == 0 and high <= 3)
    ratio = (not discrete and not unit and (
        (-2 <= low < high <= 2 and key not in {"start", "end", "lifetime", "fade"})
        or key in {"scale", "startScale", "middleScale", "endScale", "peakTime", "speed", "softness"}
        and high <= 10 or feature == "Animations" and key == "duration"))
    whole_percent = (unit == "%" or key in {"pictureSize", "size_variance", "density"} and high >= 40
                     or feature == "Canvas Effects" and key == "softness")
    factor = 100. if ratio else 1.
    suffix = "%" if ratio or whole_percent else unit
    if not suffix:
        if key in {"rotation", "angle", "motion_angle"} or key == "direction" and not discrete:
            suffix = "°"
        elif key in {"durationSeconds", "start", "end", "lifetime"}:
            suffix = "s"
        elif feature == "Typography" and key == "size":
            suffix = "px"
    width = (high - low) * factor
    step = raw_step * factor
    if not discrete:
        if suffix == "%" and width >= 20:
            step = max(step, 10.)
        elif suffix == "°":
            step = max(step, 10.)
        elif suffix == "px" and width >= 30:
            step = max(step, 10.)
        elif suffix == "K":
            step = max(step, 100.)
        elif suffix == "EV" or suffix == "s":
            step = max(step, .1)
        elif not suffix and low.is_integer() and high.is_integer() and width >= 100:
            step = max(step, 10.)
    step = min(step, width) if width > 0 else step
    # Retain precision where the original values genuinely need it, e.g. tiny
    # particles or saved non-round values. No four trailing zeros everywhere.
    decimals = min(6, max(_places(low*factor), _places(high*factor),
                          min(3, _places(default*factor)), _places(step)))
    return NumberDisplay(factor, suffix, low*factor, high*factor, step, decimals)
