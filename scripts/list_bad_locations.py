import sqlite3
from pathlib import Path


DATABASE_PATH = Path(__file__).resolve().parents[1] / "data" / "hyperlocal.db"


def main() -> None:
    database_uri = f"{DATABASE_PATH.as_uri()}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        rows = connection.execute(
            """
            SELECT id, name, city, lat, lon
            FROM Users
            WHERE lat IS NULL OR lon IS NULL
               OR lat < -90 OR lat > 90
               OR lon < -180 OR lon > 180
               OR (lat = 0 AND lon = 0)
            ORDER BY name, id
            """
        ).fetchall()

    if not rows:
        print("No accounts with missing or invalid coordinates.")
        return

    print("Accounts with missing or invalid coordinates:")
    for user_id, name, city, lat, lon in rows:
        print(f"id={user_id} name={name!r} city={city!r} lat={lat!r} lon={lon!r}")


if __name__ == "__main__":
    main()
