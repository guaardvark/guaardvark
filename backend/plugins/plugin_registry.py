"""
Plugin Registry
Discovers and registers available plugins.
"""

import logging
from pathlib import Path
from typing import Dict, List, Optional, Any

from backend.profiles import chat_install
from backend.utils.display_paths import display_path

from .plugin_base import PluginMetadata, PluginStatus, PluginType
from .plugin_config_store import PluginConfigStore

logger = logging.getLogger(__name__)


class PluginRegistry:
    """
    Registry for discovering and tracking available plugins.
    
    Scans the plugins directory and maintains a registry of all
    discovered plugins with their metadata.
    """
    
    def __init__(
        self,
        plugins_dir: Optional[Path] = None,
        config_store: Optional[PluginConfigStore] = None,
    ):
        """
        Initialize plugin registry.
        
        Args:
            plugins_dir: Path to plugins directory. Defaults to project root /plugins/
            config_store: Per-machine config overlay. Defaults to a store at
                <plugins_dir>.parent/data/plugin_config.json, so tests that pass
                a temp plugins_dir get isolated config for free.
        """
        if plugins_dir is None:
            # Default: project_root/plugins/
            plugins_dir = Path(__file__).parent.parent.parent / 'plugins'
        
        self.plugins_dir = plugins_dir
        if config_store is None:
            config_store = PluginConfigStore(
                Path(plugins_dir).parent / 'data' / 'plugin_config.json'
            )
        self.config_store = config_store
        self._plugins: Dict[str, PluginMetadata] = {}
        self._plugin_dirs: Dict[str, Path] = {}
        
        # Discover plugins on init
        self.discover_plugins()
    
    def discover_plugins(self) -> List[str]:
        """
        Discover all plugins in the plugins directory.
        
        Returns:
            List of discovered plugin IDs
        """
        discovered = []
        
        logger.info(f"Starting plugin discovery in directory: {self.plugins_dir}")
        
        if not self.plugins_dir.exists():
            logger.warning(f"Plugins directory does not exist: {self.plugins_dir}")
            return discovered
        
        logger.debug(f"Plugins directory exists, scanning for plugin.json files...")
        
        for item in self.plugins_dir.iterdir():
            if not item.is_dir():
                logger.debug(f"Skipping non-directory: {item.name}")
                continue
                
            if item.name.startswith('_'):
                logger.debug(f"Skipping hidden directory: {item.name}")
                continue
                
            plugin_json = item / 'plugin.json'
            logger.debug(f"Checking {item.name} for plugin.json: {plugin_json.exists()}")
            
            if plugin_json.exists():
                try:
                    metadata = PluginMetadata.from_json_file(plugin_json)
                    if metadata.studio_only and chat_install():
                        continue
                    self._apply_overrides(metadata)
                    self._plugins[metadata.id] = metadata
                    self._plugin_dirs[metadata.id] = item
                    discovered.append(metadata.id)
                    logger.info(f"Discovered plugin: {metadata.id} ({metadata.name}) v{metadata.version}")
                except Exception as e:
                    logger.error(f"Failed to load plugin from {item}: {e}", exc_info=True)
            else:
                logger.debug(f"No plugin.json found in {item.name}")
        
        # Sidecars shipped by extensions (extensions/<id>/plugin/plugin.json).
        # The id decides which start script runs and whose saved state and
        # settings apply, so a sidecar never takes one that is registered
        # already (a plugin in plugins/, or an earlier extension's).
        try:
            from backend import extensions as _ext
            exts = _ext.discover()
            owner = {ext.plugin_dir: ext.id for ext in exts if ext.plugin_dir is not None}
            for plugin_dir in _ext.plugin_dirs(exts):
                ext_id = owner.get(plugin_dir, plugin_dir.parent.name)
                try:
                    metadata = PluginMetadata.from_json_file(plugin_dir / 'plugin.json')
                except Exception as e:
                    logger.error(f"Failed to load extension plugin from {plugin_dir}: {e}", exc_info=True)
                    _ext.record(ext_id, "plugin", False, f"plugin/plugin.json could not be read: {e}")
                    continue
                holder = self._plugin_dirs.get(metadata.id)
                if holder is not None and holder != plugin_dir:
                    taken = (
                        f"plugin id {metadata.id!r} is already registered from "
                        f"{display_path(holder)}; the sidecar was not registered"
                    )
                    logger.error(f"extension {ext_id}: {taken}")
                    _ext.record(ext_id, "plugin", False, taken)
                    continue
                self._apply_overrides(metadata)
                self._plugins[metadata.id] = metadata
                self._plugin_dirs[metadata.id] = plugin_dir
                discovered.append(metadata.id)
                _ext.record(ext_id, "plugin", True, metadata.id)
                logger.info(f"Discovered extension plugin: {metadata.id} ({metadata.name}) v{metadata.version}")
        except Exception as e:
            logger.warning(f"Extension plugin discovery skipped: {e}")

        logger.info(f"Plugin discovery complete: {len(discovered)} plugin(s) discovered")
        if discovered:
            logger.info(f"Discovered plugins: {', '.join(discovered)}")
        return discovered
    
    def refresh(self) -> List[str]:
        """Refresh the plugin registry by re-scanning plugins directory"""
        self._plugins.clear()
        self._plugin_dirs.clear()
        return self.discover_plugins()
    
    def get_plugin(self, plugin_id: str) -> Optional[PluginMetadata]:
        """Get plugin metadata by ID"""
        return self._plugins.get(plugin_id)
    
    def get_plugin_dir(self, plugin_id: str) -> Optional[Path]:
        """Get plugin directory path by ID"""
        return self._plugin_dirs.get(plugin_id)

    def display_plugin_dir(self, plugin_id: str) -> str:
        """The plugin folder as it is safe to show: ``plugins/ollama`` inside
        the checkout, ``~/...`` under the home directory, '' when unknown."""
        plugin_dir = self._plugin_dirs.get(plugin_id)
        return display_path(plugin_dir) if plugin_dir else ''
    
    def get_all_plugins(self) -> Dict[str, PluginMetadata]:
        """Get all registered plugins"""
        return self._plugins.copy()
    
    def list_plugins(self) -> List[Dict[str, Any]]:
        """
        List all plugins with their basic info, in display-name order.

        Discovery order is the directory listing's, which differs between
        file systems and changed every time a plugin was added; the Plugins
        page draws the cards in this order.

        Returns:
            List of plugin info dictionaries
        """
        result = []
        ordered = sorted(
            self._plugins.items(),
            key=lambda item: ((item[1].name or item[0]).casefold(), item[0]),
        )
        for plugin_id, metadata in ordered:
            result.append({
                'id': plugin_id,
                'name': metadata.name,
                'version': metadata.version,
                'description': metadata.description,
                'type': metadata.type,
                'category': metadata.category,
                'enabled': metadata.config.enabled,
                'port': metadata.port,
                'vram_estimate_mb': metadata.vram_estimate_mb,
                # Shown on the card and pushed to every browser in each
                # snapshot, so never the absolute path: it names the home
                # folder and the login (demo recordings, screenshots).
                'plugin_dir': self.display_plugin_dir(plugin_id),
                'config': metadata.config.to_dict(),
            })
        return result
    
    def get_plugins_by_type(self, plugin_type: str) -> List[PluginMetadata]:
        """Get all plugins of a specific type"""
        return [
            meta for meta in self._plugins.values()
            if meta.type == plugin_type
        ]
    
    def get_plugins_by_category(self, category: str) -> List[PluginMetadata]:
        """Get all plugins in a specific category"""
        return [
            meta for meta in self._plugins.values()
            if meta.category == category
        ]
    
    def get_enabled_plugins(self) -> List[PluginMetadata]:
        """Get all enabled plugins"""
        return [
            meta for meta in self._plugins.values()
            if meta.config.enabled
        ]
    
    def is_registered(self, plugin_id: str) -> bool:
        """Check if a plugin is registered"""
        return plugin_id in self._plugins
    
    # Keys that represent per-machine runtime state. These belong in
    # data/plugin_state.json (user_enabled overlay), NOT in plugin.json.
    _RUNTIME_STATE_KEYS = frozenset({"enabled", "auto_start"})

    def update_plugin_config(self, plugin_id: str, config_updates: Dict[str, Any]) -> bool:
        """
        Update plugin manifest configuration on disk.

        Refuses any update that touches runtime-state keys (enabled, auto_start) —
        those must go through PluginManager.enable_plugin/disable_plugin which
        writes to data/plugin_state.json instead. This prevents per-machine
        plugin.json drift between client and master nodes.

        Args:
            plugin_id: Plugin ID
            config_updates: Dictionary of config values to update

        Returns:
            True if successful, False if rejected or failed
        """
        if plugin_id not in self._plugins:
            logger.warning(f"Plugin not found: {plugin_id}")
            return False

        forbidden = self._RUNTIME_STATE_KEYS.intersection(config_updates.keys())
        if forbidden:
            logger.error(
                f"Refusing update_plugin_config for {plugin_id}: "
                f"runtime-state keys {sorted(forbidden)} must use "
                f"PluginManager.enable_plugin/disable_plugin (writes "
                f"data/plugin_state.json), not plugin.json."
            )
            return False

        metadata = self._plugins[plugin_id]

        # The config dialog posts the whole config object back, which includes
        # the manifest's default_* keys. They are not runtime-state keys, so the
        # guard above lets them through — but PluginConfig has no such
        # attributes, so they would land in `extra` and then shadow the real
        # fields via to_dict()'s `result.update(self.extra)`. Drop them here.
        updates = {
            k: v
            for k, v in config_updates.items()
            if k not in ('default_enabled', 'default_auto_start')
        }
        if not updates:
            return True

        try:
            # Per-machine overlay — never plugins/<id>/plugin.json, which is
            # tracked in git and forked into customer projects.
            self.config_store.update(plugin_id, updates)
        except Exception as e:
            logger.error(f"Failed to save plugin config overlay: {e}")
            return False

        # Reflect it in the live metadata so the running process sees it now.
        self._assign_config(metadata, updates)
        logger.info(f"Updated config overlay for plugin: {plugin_id}")
        return True

    def _assign_config(self, metadata: PluginMetadata, values: Dict[str, Any]) -> None:
        for key, value in values.items():
            if hasattr(metadata.config, key):
                setattr(metadata.config, key, value)
            else:
                metadata.config.extra[key] = value

    def _apply_overrides(self, metadata: PluginMetadata) -> None:
        """Layer this machine's saved settings over the shipped manifest."""
        try:
            overrides = self.config_store.get(metadata.id)
        except Exception as e:
            logger.warning(f"Could not read config overrides for {metadata.id}: {e}")
            return
        if overrides:
            self._assign_config(metadata, overrides)


# Global registry instance
_registry: Optional[PluginRegistry] = None


def get_plugin_registry() -> PluginRegistry:
    """Get the global plugin registry instance"""
    global _registry
    if _registry is None:
        _registry = PluginRegistry()
    return _registry
