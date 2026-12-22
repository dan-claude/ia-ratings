from ..db import Database


class SettingsRepository:
    """Settings of one place (the main contest or a watch party): one row per key, the value stored as text.
    Bound to the party it was built for."""

    def __init__(self, db: Database, party_id: int):
        self.db = db
        self.party_id = int(party_id)

    def for_party(self, party_id: int) -> "SettingsRepository":
        return SettingsRepository(self.db, party_id)

    def all(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.db.fetchall(
            "SELECT key, value FROM settings WHERE party_id = ?", (self.party_id,))}

    def set_many(self, values: dict[str, str]) -> None:
        conn = self.db.connect()
        try:
            with conn:
                for key, value in values.items():
                    conn.execute("INSERT INTO settings (party_id, key, value) VALUES (?, ?, ?) "
                                 "ON CONFLICT(party_id, key) DO UPDATE SET value = excluded.value",
                                 (self.party_id, key, value))
        finally:
            conn.close()

    def delete(self, key: str) -> None:
        conn = self.db.connect()
        try:
            with conn:
                conn.execute("DELETE FROM settings WHERE party_id = ? AND key = ?", (self.party_id, key))
        finally:
            conn.close()
