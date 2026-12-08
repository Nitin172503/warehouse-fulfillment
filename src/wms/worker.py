"""Background work: robots, backorder retries, the nightly forecast + replenishment run, and
(demo mode) generated orders, cameras, shrinkage and autopilot.

Runs as a daemon thread inside the web process by default (simple to host on one free
instance). For larger deployments run `wms worker` as its own process and set
WMS_RUN_WORKER=0 on the web instances.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from sqlalchemy import func, select

from .config import get_settings
from .db import SessionLocal, utcnow
from .models import Forecast, SystemSetting
from .services import demo as demo_service
from .services import counting, forecasting, fulfillment, picking, summary

log = logging.getLogger("wms.worker")

# When each background job last ran in this process, and whether it worked. The Integrations
# page reads it; empty when the worker runs as its own process (WMS_RUN_WORKER=0 here).
HEARTBEATS: dict[str, dict] = {}


class Worker:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.demo = demo_service.DemoState() if self.settings.demo else None
        self.last_run: dict[str, float] = {}

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name="wms-worker", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def _every(self, name: str, seconds: float, fn: Callable) -> None:
        now = time.monotonic()
        if now - self.last_run.get(name, 0) < seconds:
            return
        self.last_run[name] = now
        db = SessionLocal()
        try:
            fn(db)
            db.commit()
            HEARTBEATS[name] = {"at": utcnow(), "ok": True}
        except Exception:  # noqa: BLE001 - one failing task must not stop the others
            db.rollback()
            HEARTBEATS[name] = {"at": utcnow(), "ok": False}
            log.exception("worker task %s failed", name)
        finally:
            db.close()

    def _robots(self, db) -> None:
        picking.assign_jobs(db)
        picking.advance_robots(db, self.demo.physical_shortfall if self.demo else None)

    def _daily_forecast(self, db) -> None:
        """Once per UTC day (after 02:00), or immediately if there's no forecast yet."""
        today = utcnow().date().isoformat()
        setting = db.get(SystemSetting, "forecast_last_run")
        has_forecast = db.scalar(select(func.count()).select_from(Forecast))
        due = not has_forecast or (setting is None or setting.value != today) and utcnow().hour >= 2
        if not due:
            return
        forecasting.run_forecast(db)
        forecasting.replenish(db)
        if setting is None:
            db.add(SystemSetting(key="forecast_last_run", value=today))
        else:
            setting.value = today

    def run(self) -> None:
        s = self.settings
        log.info("worker started (demo=%s, simulate_robots=%s)", s.demo, s.simulate_robots)
        while not self.stop_event.is_set():
            if s.simulate_robots:
                self._every("robots", s.worker_tick_s, self._robots)
            self._every("backorders", 15, fulfillment.retry_backorders)
            self._every("forecast", 300, self._daily_forecast)
            self._every("cycle_counts", 600, counting.schedule_cycle_counts)  # once per day per site; idempotent
            self._every("auto_count", 15, counting.auto_count)
            self._every("daily_summary", 600, summary.send_daily)  # once a day after 07:00 UTC, if email is set up  # safety net: anything still open gets counted
            if self.demo:
                self._every("demo_orders", s.demo_order_interval_s, self.demo.generate_order)
                self._every("demo_cameras", 20, self.demo.camera_sweep)
                self._every("demo_shrink", 90, self.demo.shrink)
                self._every("demo_autopilot", 5, self.demo.autopilot)
                self._every("demo_replenish", 1800, forecasting.replenish)
            self.stop_event.wait(0.2)
        log.info("worker stopped")
