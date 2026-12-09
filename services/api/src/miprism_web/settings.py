import os
from dataclasses import dataclass
from urllib.parse import urlsplit

POLICY = "community-policy-v1"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
ASSESSMENT = "gap-v1"
MAX_UPLOAD = 16 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_TASKS = 10_000
MAX_RUNS = 20_000
MAX_EXPORT = 10_000


@dataclass(frozen=True)
class Settings:
    database_url: str
    origin: str
    secret: bytes
    github_client_id: str = ""
    github_client_secret: str = ""
    admin_id: int = 139349441
    dev_auth: bool = False
    uploads_enabled: bool = True

    @property
    def secure(self) -> bool:
        return self.origin.startswith("https://")

    @classmethod
    def from_environment(cls) -> "Settings":
        origin = os.environ["MIPRISM_PUBLIC_ORIGIN"].rstrip("/")
        parsed = urlsplit(origin)
        loopback = parsed.hostname in {"127.0.0.1", "::1"}
        if (
            (parsed.scheme != "https" and not (loopback and parsed.scheme == "http"))
            or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username
        ):
            raise ValueError("Configure a canonical HTTPS origin or a loopback development origin")
        secret = os.environ["MIPRISM_SESSION_SECRET"].encode()
        if len(secret) < 32:
            raise ValueError("MIPRISM_SESSION_SECRET requires at least 32 bytes")
        development = os.getenv("MIPRISM_DEV_AUTH") == "1"
        if development and not loopback:
            raise ValueError("Development authentication is restricted to loopback")
        return cls(
            database_url=os.environ["MIPRISM_DATABASE_URL"],
            origin=origin,
            secret=secret,
            github_client_id=os.getenv("MIPRISM_GITHUB_CLIENT_ID", ""),
            github_client_secret=os.getenv("MIPRISM_GITHUB_CLIENT_SECRET", ""),
            admin_id=int(os.getenv("MIPRISM_GITHUB_ADMIN_ID", "139349441")),
            dev_auth=development,
            uploads_enabled=os.getenv("MIPRISM_UPLOADS_ENABLED", "1") == "1",
        )
