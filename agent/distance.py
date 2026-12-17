import math


REMOTE_DISTANCE_THRESHOLD_KM = 100
DISTANCE_DECIMAL_THRESHOLD_KM = 10
REMOTE_DISTANCE_LABEL = "Remote (online only)"


def format_distance(distance_km: float) -> str:
    if distance_km > REMOTE_DISTANCE_THRESHOLD_KM:
        return REMOTE_DISTANCE_LABEL
    decimals = 1 if distance_km < DISTANCE_DECIMAL_THRESHOLD_KM else 0
    scale = 10 if decimals else 1
    rounded_km = math.floor(distance_km * scale + 0.5) / scale
    return f"{rounded_km:.{decimals}f} km"
