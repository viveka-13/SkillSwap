import math
from typing import Any


INVALID_LOCATION_MESSAGE = "Location looks invalid. Please allow location access or choose your city."


def is_valid_location(lat: Any, lon: Any) -> bool:
    if lat is None or lon is None or isinstance(lat, bool) or isinstance(lon, bool):
        return False
    try:
        latitude = float(lat)
        longitude = float(lon)
    except (TypeError, ValueError):
        return False

    return (
        math.isfinite(latitude)
        and math.isfinite(longitude)
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
        and (latitude != 0 or longitude != 0)
    )
