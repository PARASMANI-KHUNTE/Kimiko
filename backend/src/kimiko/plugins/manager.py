"""Plugin Manager — dynamically loads, toggles, and reloads external capabilities."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any

import structlog

from kimiko.config import get_settings
from kimiko.plugins.base import PluginBase
from kimiko.plugins.perf import PluginPerfTracker
from kimiko.tools.registry import ToolRegistry

logger = structlog.get_logger(__name__)


class PluginManager:
    """Discovers, loads, toggles, and hot-reloads external Kimiko plugins."""

    def __init__(self, registry: ToolRegistry, plugin_dir: str | Path | None = None) -> None:
        self.registry = registry
        if plugin_dir is None:
            base_path = Path(__file__).resolve().parent
            self.plugin_dir = base_path / "installed"
        else:
            self.plugin_dir = Path(plugin_dir)

        self.plugins: dict[str, PluginBase] = {}
        self._plugin_tools: dict[str, list[str]] = {}
        env_state = get_settings().plugin_state_path or os.environ.get("KIMIKO_PLUGIN_STATE_PATH")
        self.state_file = Path(env_state) if env_state else self.plugin_dir / ".plugin_state.json"

        self.plugin_dir.mkdir(parents=True, exist_ok=True)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self._disabled: set[str] = set()
        self._user_overrides: dict[str, dict[str, bool]] = {}
        self._load_state()
        perf_db = self.state_file.parent / "plugin_perf.db" if env_state else None
        self.perf_tracker = PluginPerfTracker(db_path=perf_db)

    def _load_state(self) -> None:
        if not self.state_file.exists():
            self._disabled = set()
            self._user_overrides = {}
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self._disabled = {str(name) for name in data.get("disabled", [])}
            raw_overrides = data.get("user_overrides", {})
            self._user_overrides = {
                str(uid): {str(pname): bool(val) for pname, val in mapping.items()}
                for uid, mapping in raw_overrides.items()
                if isinstance(mapping, dict)
            }
        except Exception as exc:
            logger.warning("plugin_state_load_failed", error=str(exc))
            self._disabled = set()
            self._user_overrides = {}

    def _load_disabled_state(self) -> set[str]:
        self._load_state()
        return set(self._disabled)

    def _save_disabled_state(self) -> None:
        try:
            payload = {
                "disabled": sorted(self._disabled),
                "user_overrides": self._user_overrides,
            }
            self.state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("plugin_state_save_failed", error=str(exc))

    def is_plugin_enabled(self, name: str, user_id: str | None = None) -> bool:
        """Check whether ``name`` is enabled globally or for a specific ``user_id``."""
        if user_id and user_id in self._user_overrides:
            if name in self._user_overrides[user_id]:
                return self._user_overrides[user_id][name]
        return name not in self._disabled

    def _register_plugin_tools(self, plugin: PluginBase) -> list[str]:
        registered_names: list[str] = []
        prefix = f"{plugin.name}."
        for tool in plugin.get_tools():
            if not tool.name.startswith(prefix):
                tool.name = f"{prefix}{tool.name}"
            self.registry.register(tool)
            registered_names.append(tool.name)
        self._plugin_tools[plugin.name] = registered_names
        return registered_names

    def _unregister_plugin_tools(self, plugin_name: str) -> None:
        for tool_name in self._plugin_tools.get(plugin_name, []):
            self.registry.unregister(tool_name)

    def _plugin_metadata(self, plugin: PluginBase, user_id: str | None = None) -> dict[str, Any]:
        return {
            "name": plugin.name,
            "version": plugin.version,
            "author": plugin.author,
            "description": plugin.description,
            "capabilities": plugin.capabilities,
            "enabled": self.is_plugin_enabled(plugin.name, user_id=user_id),
            "tools": list(self._plugin_tools.get(plugin.name, [])),
        }

    def load_plugins(self) -> int:
        """Scan the plugin directory and load all valid plugins."""
        if not self.plugin_dir.exists() or not self.plugin_dir.is_dir():
            logger.warning("plugin_directory_not_found", path=str(self.plugin_dir))
            return 0

        logger.info("scanning_for_plugins", path=str(self.plugin_dir))
        if str(self.plugin_dir) not in sys.path:
            sys.path.insert(0, str(self.plugin_dir))

        for item in sorted(self.plugin_dir.iterdir()):
            try:
                if item.is_file() and item.suffix == ".py" and not item.name.startswith("__"):
                    self._load_plugin_file(item)
                elif item.is_dir() and (item / "__init__.py").exists():
                    self._load_plugin_file(item / "__init__.py", module_name=item.name)
            except Exception as exc:
                logger.error("plugin_scan_failed_entry", path=str(item), error=str(exc))

        return len(self.plugins)

    def _load_plugin_file(self, file_path: Path, module_name: str | None = None) -> None:
        """Dynamically import a python file and instantiate PluginBase instances."""
        name = module_name or file_path.stem

        try:
            spec = importlib.util.spec_from_file_location(f"kimiko_plugin.{name}", file_path)
            if not spec or not spec.loader:
                logger.error("plugin_load_failed_no_spec", file=str(file_path))
                return

            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)

            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if inspect.isclass(attr) and issubclass(attr, PluginBase) and attr is not PluginBase:
                    plugin_instance = attr()
                    try:
                        plugin_instance.initialize()
                        self.plugins[plugin_instance.name] = plugin_instance
                        prefix = f"{plugin_instance.name}."
                        raw_tools = plugin_instance.get_tools()
                        tool_names = [
                            t.name if t.name.startswith(prefix) else f"{prefix}{t.name}"
                            for t in raw_tools
                        ]
                        self._plugin_tools[plugin_instance.name] = tool_names

                        if plugin_instance.name in self._disabled:
                            logger.info("plugin_loaded_disabled", name=plugin_instance.name)
                        else:
                            for tool in raw_tools:
                                if not tool.name.startswith(prefix):
                                    tool.name = f"{prefix}{tool.name}"
                                self.registry.register(tool)
                            logger.info(
                                "plugin_loaded",
                                name=plugin_instance.name,
                                version=plugin_instance.version,
                                tools_registered=len(tool_names),
                            )
                    except Exception as exc:
                        logger.error(
                            "plugin_initialization_failed",
                            plugin=plugin_instance.name,
                            error=str(exc),
                        )
        except Exception as exc:
            logger.error("plugin_import_error", file=str(file_path), error=str(exc))

    def toggle_plugin(
        self,
        name: str,
        enabled: bool | None = None,
        *,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Enable or disable a loaded plugin globally or per ``user_id``."""
        plugin = self.plugins.get(name)
        if plugin is None:
            return None

        currently_enabled = self.is_plugin_enabled(name, user_id=user_id)
        target_enabled = (not currently_enabled) if enabled is None else enabled
        if user_id:
            self._user_overrides.setdefault(user_id, {})[name] = target_enabled
            logger.info("plugin_user_toggled", name=name, user_id=user_id, enabled=target_enabled)
        elif target_enabled:
            self._disabled.discard(name)
            self._register_plugin_tools(plugin)
            logger.info("plugin_enabled", name=name)
        else:
            self._disabled.add(name)
            self._unregister_plugin_tools(name)
            logger.info("plugin_disabled", name=name)

        self._save_disabled_state()
        return self._plugin_metadata(plugin, user_id=user_id)

    def shutdown_all(self) -> None:
        """Gracefully invoke shutdown() on every loaded plugin."""
        for plugin_name, plugin in list(self.plugins.items()):
            try:
                plugin.shutdown()
            except Exception as exc:
                logger.warning("plugin_shutdown_failed", plugin=plugin_name, error=str(exc))

    def reload_plugins(self) -> list[dict[str, Any]]:
        """Unload plugin tools, shut down plugins, re-scan, and re-register active plugins."""
        for plugin_name in list(self.plugins.keys()):
            self._unregister_plugin_tools(plugin_name)
        self.shutdown_all()
        self.plugins.clear()
        self._plugin_tools.clear()
        self._disabled = self._load_disabled_state()
        self.load_plugins()
        return self.list_plugins()

    def list_plugins(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """Return metadata for all loaded plugins (with optional per-user overrides)."""
        return [self._plugin_metadata(p, user_id=user_id) for p in self.plugins.values()]

    def get_performance_metrics(self) -> dict[str, Any]:
        """Return aggregated SQLite plugin performance metrics."""
        return {
            "profiles": self.perf_tracker.get_profiles(),
            "slowest": self.perf_tracker.get_slowest(),
            "highest_memory": self.perf_tracker.get_highest_memory(),
        }
