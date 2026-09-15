from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Optional

import tinytuya

from .const import (
    DEFAULT_COMMAND_TIMEOUT_S,
    SOCKET_RETRY_LIMIT,
    SOCKET_TIMEOUT_S,
    TUYA_PROTOCOL_VERSION,
)

_LOGGER = logging.getLogger(__name__)


class ProscenicApiError(Exception):
    """Errore di comunicazione con il dispositivo."""


@dataclass
class ProscenicConfig:
    device_id: str
    local_key: str
    host: str
    protocol_version: float = TUYA_PROTOCOL_VERSION


def _raise_if_error_payload(payload: Any, context: str) -> dict[str, Any]:
    """
    tinytuya NON solleva eccezioni sui fallimenti: restituisce un dizionario
    tipo {"Error": "...", "Err": "905", "Payload": None}. Senza questo controllo
    un errore di rete viene scambiato per una risposta valida e vuota.
    """
    if payload is None:
        raise ProscenicApiError(f"{context}: nessuna risposta dal dispositivo")
    if not isinstance(payload, dict):
        raise ProscenicApiError(f"{context}: risposta inattesa ({payload!r})")
    if "Error" in payload or "Err" in payload:
        err = payload.get("Error") or payload.get("Err")
        raise ProscenicApiError(f"{context}: {err}")
    return payload


class ProscenicApi:
    """Wrapper asincrono su tinytuya, che e' bloccante e non solleva eccezioni."""

    def __init__(self, cfg: ProscenicConfig, timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S) -> None:
        self._cfg = cfg
        self._timeout_s = float(timeout_s)
        self._dev = self._build_device(cfg.host)

    def _build_device(self, host: str):
        dev = tinytuya.OutletDevice(self._cfg.device_id, host, self._cfg.local_key)
        try:
            dev.set_version(self._cfg.protocol_version)
        except Exception:
            dev.version = self._cfg.protocol_version  # type: ignore[attr-defined]
        # Limita quanto una singola chiamata puo' restare appesa lato socket.
        for setter, value in (
            ("set_socketTimeout", SOCKET_TIMEOUT_S),
            ("set_socketRetryLimit", SOCKET_RETRY_LIMIT),
        ):
            try:
                getattr(dev, setter)(value)
            except Exception:
                _LOGGER.debug("Proscenic: %s non supportato da questa versione di tinytuya", setter)
        return dev

    @property
    def device_id(self) -> str:
        return self._cfg.device_id

    @property
    def host(self) -> str:
        return self._cfg.host

    def update_host(self, host: str) -> None:
        """Ricostruisce il device tinytuya su un nuovo host."""
        self._cfg.host = host
        self._dev = self._build_device(host)

    def reconnect(self) -> None:
        """Scarta la connessione corrente e ne crea una nuova sullo stesso host."""
        try:
            self._dev.close()
        except Exception:
            pass
        self._dev = self._build_device(self._cfg.host)

    async def _call(self, func, *args, context: str) -> Any:
        """Esegue una chiamata bloccante con un tetto di tempo invalicabile."""
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(func, *args), timeout=self._timeout_s
            )
        except asyncio.TimeoutError as exc:
            raise ProscenicApiError(
                f"{context}: nessuna risposta entro {self._timeout_s:.0f}s"
            ) from exc

    async def status(self) -> dict[str, Any]:
        payload = await self._call(self._dev.status, context="lettura stato")
        return _raise_if_error_payload(payload, "lettura stato")

    async def set_dp(self, dp: int, value: Any) -> dict[str, Any]:
        payload = await self._call(
            self._dev.set_value, dp, value, context=f"comando dp={dp}"
        )
        return _raise_if_error_payload(payload, f"comando dp={dp}")


async def discover_ip_by_device_id(device_id: str, timeout_s: int = 8) -> Optional[str]:
    """
    Best-effort LAN discovery via tinytuya.deviceScan, matching gwId/id == device_id.
    """

    def _scan() -> dict[str, Any]:
        return tinytuya.deviceScan(maxretry=2, color=False)

    try:
        data = await asyncio.wait_for(asyncio.to_thread(_scan), timeout=timeout_s)
    except Exception:
        return None

    if not data:
        return None

    for ip_key, info in data.items():
        if not isinstance(info, dict):
            continue
        gwid = info.get("gwId") or info.get("id")
        if gwid == device_id:
            return info.get("ip") or ip_key

    return None
