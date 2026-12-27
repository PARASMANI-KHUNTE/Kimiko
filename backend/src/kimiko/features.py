"""Declarative feature-module manifest for Kimiko API routers.

Adding, disabling, or removing an optional feature module only requires
updating its flag in ``Settings`` (or its entry here) without cascading edits
across core infrastructure.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass

import structlog
from fastapi import APIRouter

from kimiko.config import Settings, get_settings

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class FeatureSpec:
    """Declarative definition of an optional or core v1 API router module."""

    name: str
    module_path: str
    flag_attr: str | None = None  # None = always enabled
    router_attr: str = "router"


FEATURE_MANIFEST: tuple[FeatureSpec, ...] = (
    FeatureSpec(name="chat", module_path="kimiko.api.v1.chat"),
    FeatureSpec(name="memory", module_path="kimiko.api.v1.memory"),
    FeatureSpec(name="models", module_path="kimiko.api.v1.models"),
    FeatureSpec(name="agent", module_path="kimiko.api.v1.agent"),
    FeatureSpec(name="documents", module_path="kimiko.api.v1.documents"),
    FeatureSpec(name="providers", module_path="kimiko.api.v1.providers"),
    FeatureSpec(name="audio", module_path="kimiko.api.v1.audio", flag_attr="enable_voice"),
    FeatureSpec(name="plugins", module_path="kimiko.api.v1.plugins", flag_attr="enable_plugins"),
    FeatureSpec(name="mcp", module_path="kimiko.api.v1.mcp", flag_attr="enable_mcp"),
    FeatureSpec(
        name="analytics",
        module_path="kimiko.api.v1.analytics",
        flag_attr="enable_analytics",
    ),
)


def is_feature_enabled(spec: FeatureSpec, settings: Settings | None = None) -> bool:
    """Check whether a feature module is enabled in ``settings``."""
    if spec.flag_attr is None:
        return True
    cfg = settings or get_settings()
    return bool(getattr(cfg, spec.flag_attr, True))


def mount_feature_routers(
    parent_router: APIRouter,
    settings: Settings | None = None,
    manifest: tuple[FeatureSpec, ...] = FEATURE_MANIFEST,
) -> list[str]:
    """Import and mount enabled feature routers onto ``parent_router``."""
    cfg = settings or get_settings()
    mounted: list[str] = []
    for spec in manifest:
        if not is_feature_enabled(spec, cfg):
            logger.info("feature_disabled", feature=spec.name)
            continue
        try:
            module = importlib.import_module(spec.module_path)
            router = getattr(module, spec.router_attr)
            parent_router.include_router(router)
            mounted.append(spec.name)
        except ImportError as exc:
            if spec.flag_attr is None:
                raise
            logger.warning("optional_feature_unavailable", feature=spec.name, error=str(exc))
    return mounted
