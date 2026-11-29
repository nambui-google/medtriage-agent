"""Secure runtime secret retrieval via Google Cloud Secret Manager.

Fetches secrets from Google Cloud Secret Manager (`access_secret_version`) when
enabled and caches values in memory; falls back cleanly to environment variables
for local development and offline tests. Never hardcodes API keys or tokens.
"""

from __future__ import annotations

import os
import time
from typing import Any


class SecretProvider:
    """Retrieves secrets from GCP Secret Manager with local env-var fallback."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_secret_manager: bool | None = None,
        cache_ttl_seconds: int = 300,
    ) -> None:
        self.project_id = (
            project_id
            if project_id is not None
            else os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        )
        if enable_secret_manager is None:
            env_flag = os.getenv("MEDTRIAGE_USE_SECRET_MANAGER", "false").lower()
            self.enable_secret_manager = env_flag in {"1", "true", "yes"}
        else:
            self.enable_secret_manager = enable_secret_manager
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, tuple[float, str]] = {}
        self._client: Any | None = None

    def _get_client(self) -> Any | None:
        if not self.enable_secret_manager or not self.project_id:
            return None
        if self._client is None:
            try:
                from google.cloud import secretmanager

                self._client = secretmanager.SecretManagerServiceClient()
            except Exception:
                self._client = None
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var: str | None = None,
        version: str = "latest",
        default: str | None = None,
    ) -> str | None:
        """Resolve a secret by ID from Secret Manager or local environment variable.

        Args:
            secret_id: Secret Manager secret name (e.g., `medtriage-api-token`).
            env_var: Optional environment variable name for local development fallback.
            version: Secret Manager version (defaults to `latest`).
            default: Default value if neither Secret Manager nor env var is set.

        Returns:
            The resolved secret string, or `default` if unavailable.
        """
        cache_key = f"{secret_id}:{version}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None and (now - cached[0]) < self.cache_ttl_seconds:
            return cached[1]

        client = self._get_client()
        if client is not None:
            try:
                resource_name = (
                    f"projects/{self.project_id}/secrets/{secret_id}/versions/{version}"
                )
                response = client.access_secret_version(
                    request={"name": resource_name}
                )
                secret_value = response.payload.data.decode("utf-8")
                self._cache[cache_key] = (now, secret_value)
                return secret_value
            except Exception:
                pass

        env_name = env_var or secret_id.upper().replace("-", "_")
        env_value = os.getenv(env_name)
        if env_value is not None:
            self._cache[cache_key] = (now, env_value)
            return env_value

        return default

    def clear_cache(self) -> None:
        """Clear in-memory secret cache (useful in tests or secret rotation)."""
        self._cache.clear()


_SECRET_PROVIDER_SINGLETON: SecretProvider | None = None


def get_secret_provider() -> SecretProvider:
    """Return process-wide `SecretProvider` singleton."""
    global _SECRET_PROVIDER_SINGLETON
    if _SECRET_PROVIDER_SINGLETON is None:
        _SECRET_PROVIDER_SINGLETON = SecretProvider()
    return _SECRET_PROVIDER_SINGLETON
