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

from kimiko.plugins.base import PluginBase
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
        env_state = os.environ.get("KIMIKO_PLUGIN_STATE_PATH")
        self.state_file = Path(env_state) if env_state else self.plugin_dir / ".plugin_state.json"

        self.plugin_dir.mkdir(parents=True, exist_ok=True)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self._disabled: set[str] = self._load_disabled_state()

    def _load_disabled_state(self) -> set[str]:
        if not self.state_file.exists():
            return set()
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            disabled = data.get("disabled", [])
            return {str(name) for name in disabled}
        except Exception as exc:
            logger.warning("plugin_state_load_failed", error=str(exc))
            return set()

    def _save_disabled_state(self) -> None:
        try:
            payload = {"disabled": sorted(self._disabled)}
            self.state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("plugin_state_save_failed", error=str(exc))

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

    def _plugin_metadata(self, plugin: PluginBase) -> dict[str, Any]:
        return {
            "name": plugin.name,
            "version": plugin.version,
            "author": plugin.author,
            "description": plugin.description,
            "capabilities": plugin.capabilities,
            "enabled": plugin.name not in self._disabled,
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
            spec = importlib.util.spec_from_file_location(name, file_path)
            if not spec or not spec.loader:
                logger.error("plugin_load_failed_no_spec", file=str(file_path))
                return

            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)

            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if inspect.isclass(attr) and issubclass(attr, PluginBase) and attr is not PluginBase:
                    plugin_instance = attr()
                    try:
                        plugin_instance.initialize()
                        self.plugins[plugin_instance.name] = plugin_instance
                        prefix = f"{plugin_instance.name}."
                        tool_names = [
                            t.name if t.name.startswith(prefix) else f"{prefix}{t.name}"
                            for t in plugin_instance.get_tools()
                        ]
                        self._plugin_tools[plugin_instance.name] = tool_names

                        if plugin_instance.name in self._disabled:
                            logger.info("plugin_loaded_disabled", name=plugin_instance.name)
                        else:
                            self._register_plugin_tools(plugin_instance)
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

    def toggle_plugin(self, name: str, enabled: bool | None = None) -> dict[str, Any] | None:
        """Enable or disable a loaded plugin at runtime and persist its state."""
        plugin = self.plugins.get(name)
        if plugin is None:
            return None

        target_enabled = (name in self._disabled) if enabled is None else enabled
        if target_enabled:
            self._disabled.discard(name)
            self._register_plugin_tools(plugin)
            logger.info("plugin_enabled", name=name)
        else:
            self._disabled.add(name)
            self._unregister_plugin_tools(name)
            logger.info("plugin_disabled", name=name)

        self._save_disabled_state()
        return self._plugin_metadata(plugin)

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

    def list_plugins(self) -> list[dict[str, Any]]:
        """Return metadata for all loaded plugins."""
        return [self._plugin_metadata(p) for p in self.plugins.values()]
