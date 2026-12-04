"""Shelf-camera counts. Cameras (or a person with a handheld) post counts per bin.

A count only changes inventory when it is confident and the same different number has been
seen twice in a row, so one blurry frame never corrupts stock.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import emit
from ..models import Location, Product, VisionObservation
from . import counting, inventory

MIN_CONFIDENCE = 0.8
CONFIRMATIONS = 2


def observe(db: Session, location: Location, product: Product, counted: int, confidence: float, camera: str) -> str:
    stock = inventory.stock_row(db, location.id, product.id, lock=True)
    system = stock.on_hand
    if confidence < MIN_CONFIDENCE:
        outcome = "low_confidence"
    elif counted == system:
        outcome = "match"
    else:
        prev = db.scalar(select(VisionObservation)
                         .where(VisionObservation.location_id == location.id, VisionObservation.product_id == product.id)
                         .order_by(VisionObservation.id.desc()).limit(1))
        if prev is not None and prev.outcome == "pending" and prev.counted == counted:
            counting.apply_count(db, stock, counted, kind="vision", actor=f"camera:{camera}", reason="camera",
                                 note=f"confirmed by {CONFIRMATIONS} camera counts")
            audit.record(db, "vision.fix", "location", location.code,
                         f"Camera corrected {product.sku} in {location.code}: system {system} → counted {counted}",
                         actor=f"camera:{camera}", level="warning", system=system, counted=counted)
            outcome = "adjusted"
        else:
            outcome = "pending"
    if outcome in ("match", "adjusted"):
        counting.close_task_from_camera(db, location.id, product.id, system_before=system, counted=counted, camera=camera)
    db.add(VisionObservation(location_id=location.id, product_id=product.id, camera=camera, counted=max(0, counted),
                             confidence=confidence, system_count=system, outcome=outcome))
    if outcome != "match":
        emit(db, "vision", warehouse_id=location.warehouse_id, outcome=outcome)
    return outcome
