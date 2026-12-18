from ..db import Database


class SettingsRepository:
    """Site-wide settings the admin can change: one row per key, the value stored as text."""

    def __init__(self, db: Database):
        self.db = db

    def all(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.db.fetchall("SELECT key, value FROM settings")}

    def set_many(self, values: dict[str, str]) -> None:
        conn = self.db.connect()
        try:
            with conn:
                for key, value in values.items():
                    conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        finally:
            conn.close()
