"""
Base class for v2 worker services.

Each service is a thread running `tick()` in a loop. `tick()` returns True if it
did work (loop again immediately) or False if idle (sleep `idle_sleep_s`).
Services are toggled live from PipelineSettings (Django admin) and report a
heartbeat to ServiceHeartbeat.
"""
from __future__ import annotations

import logging
import threading
import time

from django.db import close_old_connections
from django.utils import timezone

from apps.gear.models import PipelineSettings, ServiceHeartbeat

from .db import retry_on_locked

HEARTBEAT_EVERY_S = 10


@retry_on_locked
def _write_heartbeat(service: str, fields: dict) -> None:
    ServiceHeartbeat.objects.update_or_create(service=service, defaults=fields)


class ServiceLoop(threading.Thread):
    name: str = "service"
    enabled_field: str = ""          # PipelineSettings boolean controlling this service
    idle_sleep_s: float = 5.0
    error_sleep_s: float = 30.0

    def __init__(self, stop_event: threading.Event):
        super().__init__(name=self.name, daemon=True)
        self.stop_event = stop_event
        self.log = logging.getLogger(f"flippy.{self.name}")
        self.state = "starting"
        self.detail = ""
        self.processed_total = 0
        self._last_hb = 0.0

    # ── to override ──────────────────────────────────────────────────────────
    def setup(self) -> None:
        """Called once inside the thread before the loop (e.g. launch a browser)."""

    def teardown(self) -> None:
        """Called once inside the thread after the loop."""

    def tick(self, settings: PipelineSettings) -> bool:
        raise NotImplementedError

    # ── helpers ──────────────────────────────────────────────────────────────
    provider_backoff_s: float = 300.0

    def provider_down(self, err: Exception) -> bool:
        """LLM provider unavailable (credits/quota/outage): pause without blaming listings."""
        self.set_state("llm_unavailable", f"{err}"[:300])
        self.heartbeat(force=True)
        self.log.warning(f"LLM provider unavailable — pausing {self.provider_backoff_s / 60:.0f} min: {str(err)[:160]}")
        self.sleep(self.provider_backoff_s)
        return False

    def sleep(self, seconds: float) -> bool:
        """Interruptible sleep. Returns False if the worker is stopping."""
        return not self.stop_event.wait(max(0.0, seconds))

    def set_state(self, state: str, detail: str = "") -> None:
        self.state, self.detail = state, detail[:300]

    def heartbeat(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_hb < HEARTBEAT_EVERY_S:
            return
        self._last_hb = now
        try:
            _write_heartbeat(self.name, {
                "last_seen_at": timezone.now(), "state": self.state,
                "detail": self.detail, "processed_total": self.processed_total,
            })
        except Exception as e:  # never let heartbeat kill the loop
            self.log.warning(f"heartbeat failed: {e}")

    # ── loop ─────────────────────────────────────────────────────────────────
    def run(self) -> None:
        self.log.info("starting")
        try:
            _write_heartbeat(self.name, {"started_at": timezone.now(), "state": "starting"})
        except Exception as e:
            self.log.warning(f"could not register heartbeat: {e}")

        try:
            self.setup()
        except Exception:
            self.log.exception("setup failed; service not running")
            self.set_state("setup_failed")
            self.heartbeat(force=True)
            return

        try:
            while not self.stop_event.is_set():
                close_old_connections()
                try:
                    settings = PipelineSettings.get()
                    if self.enabled_field and not getattr(settings, self.enabled_field):
                        self.set_state("disabled")
                        self.heartbeat()
                        self.sleep(self.idle_sleep_s)
                        continue

                    did_work = self.tick(settings)
                    self.heartbeat()
                    if not did_work:
                        self.sleep(self.idle_sleep_s)
                except Exception as e:
                    self.log.exception(f"tick error: {e}")
                    self.set_state("error", str(e))
                    self.heartbeat(force=True)
                    self.sleep(self.error_sleep_s)
        finally:
            try:
                self.teardown()
            finally:
                self.set_state("stopped")
                self.heartbeat(force=True)
                self.log.info("stopped")
