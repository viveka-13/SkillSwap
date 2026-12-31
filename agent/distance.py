import math
import re


REMOTE_DISTANCE_THRESHOLD_KM = 100
DISTANCE_DECIMAL_THRESHOLD_KM = 10
REMOTE_DISTANCE_LABEL = "Remote (online only)"
_DISTANCE_IN_REASONING = re.compile(
    r"\b(?:about\s+)?([\d,]+(?:\.\d+)?)\s*km\s+away\b",
    re.IGNORECASE,
)


def format_distance(distance_km: float) -> str:
    if distance_km > REMOTE_DISTANCE_THRESHOLD_KM:
        return REMOTE_DISTANCE_LABEL
    decimals = 1 if distance_km < DISTANCE_DECIMAL_THRESHOLD_KM else 0
    scale = 10 if decimals else 1
    rounded_km = math.floor(distance_km * scale + 0.5) / scale
    return f"{rounded_km:.{decimals}f} km"


def sanitize_distance_reasoning(reasoning: str) -> str:
    def replace(match: re.Match[str]) -> str:
        distance = float(match.group(1).replace(",", ""))
        label = format_distance(distance)
        if label == REMOTE_DISTANCE_LABEL:
            return f"{label}."
        return f"About {label} away."

    return _DISTANCE_IN_REASONING.sub(replace, reasoning)
