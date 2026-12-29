"""Settings, all from environment variables."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _flag(name: str, default: str = "") -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    source: Path = field(default_factory=lambda: Path(os.environ.get("SOURCE_DIR", "/photos")))
    # Photos that are put in here are moved into the library. See `import_folder` for where it is if nothing is chosen.
    inbox: Path | None = field(default_factory=lambda: Path(chosen) if (chosen := os.environ.get("IMPORT_DIR", "").strip()) else None)
    data: Path = field(default_factory=lambda: Path(os.environ.get("DATA_DIR", "/data")))
    default_source: str = field(default_factory=lambda: os.environ.get("DEFAULT_SOURCE", "sc"))
    scan_minutes: int = field(default_factory=lambda: int(os.environ.get("SCAN_MINUTES", "60")))
    trust_exif_dates: bool = field(default_factory=lambda: _flag("TRUST_EXIF_DATES"))

    # A Nominatim search, which can also be your own, or "off" to look nothing up online.
    address_lookup: str = field(default_factory=lambda: os.environ.get("ADDRESS_LOOKUP", "").strip()
                                or "https://nominatim.openstreetmap.org/search")

    # The map to put pins on, as the address of its tiles, or "off".
    map_tiles: str = field(default_factory=lambda: os.environ.get("MAP_TILES", "").strip()
                           or "https://tile.openstreetmap.org/{z}/{x}/{y}.png")

    # With a key for Google's Maps JavaScript API, that map is used instead.
    google_maps_key: str = field(default_factory=lambda: os.environ.get("GOOGLE_MAPS_KEY", "").strip())

    # A key from the Claude Console, to let the owner ask Claude about a photo, such as where it was taken. It never leaves the server.
    anthropic_api_key: str = field(default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY", "").strip(), repr=False)
    claude_model: str = field(default_factory=lambda: os.environ.get("CLAUDE_MODEL", "").strip() or "claude-opus-5-6")

    # A mail server, to email a link to those who forgot their password, and the address where people open PhotoCollab.
    # The address is never taken from a request, because that could lead people who click the link to another site.
    smtp_host: str = field(default_factory=lambda: os.environ.get("SMTP_HOST", "").strip())
    smtp_port: int = field(default_factory=lambda: int(os.environ.get("SMTP_PORT", "").strip() or 587))
    smtp_user: str = field(default_factory=lambda: os.environ.get("SMTP_USER", "").strip())
    smtp_password: str = field(default_factory=lambda: os.environ.get("SMTP_PASSWORD", "").strip(), repr=False)
    smtp_from: str = field(default_factory=lambda: os.environ.get("SMTP_FROM", "").strip())
    app_address: str = field(default_factory=lambda: os.environ.get("APP_ADDRESS", "").strip())

    find_faces: bool = field(default_factory=lambda: _flag("FIND_FACES", "true"))
    find_contents: bool = field(default_factory=lambda: _flag("FIND_CONTENTS", "true"))
    models: Path = field(default_factory=lambda: Path(os.environ.get("MODELS_DIR", Path(__file__).parent.parent / "models")))

    @property
    def library(self) -> Path:
        return self.data / "library"

    @property
    def import_folder(self) -> Path:
        """The folder that was chosen, or the one connected to /import in the compose file, or else one inside the data folder."""
        return self.inbox or (Path("/import") if Path("/import").is_dir() else self.data / "import")

    @property
    def cache(self) -> Path:
        return self.data / "cache"

    @property
    def backups(self) -> Path:
        return self.data / "backups"

    @property
    def database(self) -> Path:
        return self.data / "photocollab.db"
