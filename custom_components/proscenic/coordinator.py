from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ProscenicApi, ProscenicApiError, discover_ip_by_device_id
from .const import (
    FAILURES_BEFORE_RECONNECT,
    DP_BATTERY,
    DP_BRUSH_HEALTH,
    DP_CLEAN_AREA,
    DP_CLEAN_TIME,
    DP_CLEANING_MODE,
    DP_CURRENT_STATE,
    DP_DEVICE_MODEL,
    DP_FAULT,
    DP_FAN_SPEED,
    DP_FILTER_HEALTH,
    DP_RESET_FILTER,
    DP_SENSOR_HEALTH,
    DP_SIDE_BRUSH_HEALTH,
    DP_SWEEP_OR_MOP,
    DP_WATER_SPEED,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class ProscenicState:
    raw_dps: dict[str, Any]
    battery: Optional[int] = None
    fault: Optional[int] = None
    current_state: Optional[int] = None
    fan_speed: Optional[str] = None
    water_speed: Optional[str] = None
    cleaning_mode: Optional[str] = None
    clean_area: Optional[float] = None
    clean_time: Optional[int] = None
    mop_equipped: Optional[bool] = None
    device_model: Optional[str] = None
    sensor_health: Optional[int] = None
    filter_health: Optional[int] = None
    side_brush_health: Optional[int] = None
    brush_health: Optional[int] = None
    reset_filter: Optional[Any] = None


class ProscenicCoordinator(DataUpdateCoordinator[ProscenicState]):
    def __init__(self, hass: HomeAssistant, api: ProscenicApi) -> None:
        super().__init__(hass=hass, logger=_LOGGER, name="proscenic")
        self.api = api
        self.auto_discover_ip: bool = True
        self._consecutive_failures: int = 0

    async def _async_update_data(self) -> ProscenicState:
        try:
            state = await self._fetch_once()
        except Exception as exc:
            self._consecutive_failures += 1
            _LOGGER.debug(
                "Proscenic: aggiornamento fallito (%d consecutivi): %s",
                self._consecutive_failures,
                exc,
            )
            return await self._recover(exc)

        if self._consecutive_failures:
            _LOGGER.info(
                "Proscenic: comunicazione ripristinata dopo %d tentativi falliti",
                self._consecutive_failures,
            )
            self._consecutive_failures = 0
        return state

    async def _recover(self, exc: Exception) -> ProscenicState:
        """Riprova: prima ricostruendo la connessione, poi cercando un nuovo IP."""
        # 1) La connessione corrente puo' essere inservibile: ricostruiscila.
        if self._consecutive_failures >= FAILURES_BEFORE_RECONNECT:
            _LOGGER.warning(
                "Proscenic: %d fallimenti consecutivi, ricostruisco la connessione a %s",
                self._consecutive_failures,
                self.api.host,
            )
            await self.hass.async_add_executor_job(self.api.reconnect)
            try:
                return await self._fetch_once()
            except Exception as exc_retry:
                exc = exc_retry

        # 2) Il dispositivo potrebbe aver cambiato IP.
        if self.auto_discover_ip:
            new_ip = await discover_ip_by_device_id(self.api.device_id, timeout_s=6)
            if new_ip and new_ip != self.api.host:
                _LOGGER.warning(
                    "Proscenic: IP cambiato %s -> %s, ricostruisco il device e ritento",
                    self.api.host,
                    new_ip,
                )
                await self.hass.async_add_executor_job(self.api.update_host, new_ip)
                try:
                    return await self._fetch_once()
                except Exception as exc_retry:
                    raise UpdateFailed(str(exc_retry)) from exc_retry

        raise UpdateFailed(str(exc)) from exc

    async def _fetch_once(self) -> ProscenicState:
        payload = await self.api.status()
        dps = payload.get("dps")
        if not dps:
            # Senza questo controllo una risposta vuota diventa uno stato valido con
            # tutti i campi a None: le entita finiscono in "unknown" e nessun errore
            # viene mai segnalato.
            raise ProscenicApiError(f"risposta priva di dps: {payload!r}")

        def get(dp: int) -> Any:
            return dps.get(str(dp))

        st = ProscenicState(raw_dps=dps)

        v = get(DP_BATTERY)
        if v is not None:
            st.battery = int(v)

        v = get(DP_FAULT)
        if v is not None:
            st.fault = int(v)

        v = get(DP_CURRENT_STATE)
        if v is not None:
            st.current_state = int(v)

        v = get(DP_FAN_SPEED)
        if v is not None:
            st.fan_speed = str(v)

        v = get(DP_WATER_SPEED)
        if v is not None:
            st.water_speed = str(v)

        v = get(DP_CLEANING_MODE)
        if v is not None:
            st.cleaning_mode = str(v)

        v = get(DP_CLEAN_AREA)
        if v is not None:
            try:
                st.clean_area = float(v) / 10.0
            except Exception:
                st.clean_area = None

        v = get(DP_CLEAN_TIME)
        if v is not None:
            st.clean_time = int(v) * 60

        v = get(DP_SWEEP_OR_MOP)
        if v is not None:
            st.mop_equipped = str(v) != "sweep"

        v = get(DP_DEVICE_MODEL)
        if v is not None:
            st.device_model = str(v)

        v = get(DP_SENSOR_HEALTH)
        if v is not None:
            st.sensor_health = int(v)

        v = get(DP_FILTER_HEALTH)
        if v is not None:
            st.filter_health = int(v)

        v = get(DP_SIDE_BRUSH_HEALTH)
        if v is not None:
            st.side_brush_health = int(v)

        v = get(DP_BRUSH_HEALTH)
        if v is not None:
            st.brush_health = int(v)

        v = get(DP_RESET_FILTER)
        if v is not None:
            st.reset_filter = v

        return st