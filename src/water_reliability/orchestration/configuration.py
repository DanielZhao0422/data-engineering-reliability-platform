"""Local runtime settings with explicit offline and live activation boundaries."""

import os
from dataclasses import dataclass
from pathlib import Path

from ..config import load_settings
from ..raw_storage import read_bounded, require_linux_storage
from ..transport import HttpsTransport
from ..warehouse.archived import ROSTER_RUN
from ..warehouse.artifacts import WarehouseError, approved_roster


@dataclass(frozen=True)
class Runtime:
    mode: str
    raw: Path
    evidence: Path
    roster_path: Path
    archive_root: Path
    settings_path: Path = Path("config/pilot.toml")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        mode = env.get("WATER_ORCHESTRATION_MODE", "disabled")
        schedule = env.get("WATER_SCHEDULE_ENABLED", "0")
        authorized = env.get("WATER_LIVE_AUTHORIZED", "0")
        if mode not in {"disabled", "archive", "live"} or schedule not in {"0", "1"}:
            raise WarehouseError("invalid_orchestration_configuration")
        if mode == "live" and (schedule != "1" or authorized != "1"):
            raise WarehouseError("live_acquisition_disabled")
        if mode != "live" and (schedule != "0" or authorized != "0"):
            raise WarehouseError("invalid_orchestration_configuration")
        archive = Path(env.get("WATER_ARCHIVE_ROOT", "/inputs"))
        return cls(
            mode,
            Path(env.get("WATER_RAW_ROOT", "/opt/airflow/gate/raw")),
            Path(env.get("WATER_EVIDENCE_ROOT", "/opt/airflow/gate/evidence")),
            Path(
                env.get(
                    "WATER_ROSTER_PATH", str(archive / "runs" / ROSTER_RUN / "roster-evidence.json")
                )
            ),
            archive,
        )

    def inputs(self):
        return load_settings(self.settings_path), approved_roster(
            self.roster_path, self.settings_path
        )

    def transport(self, settings):
        if self.mode != "live":
            raise WarehouseError("live_acquisition_disabled")
        require_linux_storage(self.raw)
        key_path = Path("/run/water-live/usgs-api-key")
        if key_path.is_symlink() or key_path.stat().st_mode & 0o077:
            raise WarehouseError("invalid_private_key_file")
        key = read_bounded(key_path, 256).decode().strip()
        if not key:
            raise WarehouseError("registered_key_required")
        return HttpsTransport(settings.connect_timeout_seconds, settings.read_timeout_seconds, key)
