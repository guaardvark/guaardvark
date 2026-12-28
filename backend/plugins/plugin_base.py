
import json
import os
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)


class PluginStatus(Enum):
    UNKNOWN = "unknown"
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    ERROR = "error"
    DISABLED = "disabled"


class PluginType(Enum):
    SERVICE = "service"
    EXTENSION = "extension"
    TOOL = "tool"
    UI = "ui"


@dataclass
class PluginConfig:
    enabled: bool = False
    auto_start: bool = False
    service_url: Optional[str] = None
    timeout: int = 30
    fallback_enabled: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'PluginConfig':
        # Manifest fields use the `default_*` names to make their role explicit:
        # they're the *default* for fresh installs; live state is in
        # data/plugin_state.json. Legacy `enabled`/`auto_start` keys are still
        # accepted for backward compatibility with un-migrated manifests.
        # `default_enabled` (new) takes precedence over `enabled` (legacy)
        # if both are present mid-migration.
        enabled = data.get("default_enabled", data.get("enabled", False))
        auto_start = data.get("default_auto_start", data.get("auto_start", False))

        known_fields = {"service_url", "timeout", "fallback_enabled"}
        known_data = {k: v for k, v in data.items() if k in known_fields}
        ignored = {"default_enabled", "default_auto_start", "enabled", "auto_start"}
        extra_data = {
            k: v for k, v in data.items()
            if k not in known_fields and k not in ignored
        }
        return cls(
            enabled=bool(enabled),
            auto_start=bool(auto_start),
            **known_data,
            extra=extra_data,
        )

    def to_dict(self) -> Dict[str, Any]:
        # Emit the new field names. Old `enabled`/`auto_start` are gone from
        # the serialized manifest; runtime state lives in plugin_state.json.
        result = {
            'default_enabled': self.enabled,
            'default_auto_start': self.auto_start,
            'service_url': self.service_url,
            'timeout': self.timeout,
            'fallback_enabled': self.fallback_enabled,
        }
        # `extra` must not shadow the canonical fields. Anything that landed in
        # extra under one of these names is stale (it got there by being posted
        # back from the UI, which sends the whole config object), and letting it
        # win would freeze default_enabled at whatever was last submitted.
        for key, value in self.extra.items():
            if key not in result:
                result[key] = value
        return result


@dataclass
class PluginMetadata:
    id: str
    name: str
    version: str
    description: str = ""
    author: str = ""
    type: str = "service"
    category: str = "general"
    port: Optional[int] = None
    vram_estimate_mb: int = 0
    core: bool = False
    dependencies: List[str] = field(default_factory=list)
    config: PluginConfig = field(default_factory=PluginConfig)
    requirements: Dict[str, bool] = field(default_factory=dict)
    endpoints: Dict[str, str] = field(default_factory=dict)
    # Proves the process answering the health endpoint is THIS checkout's, not
    # another install's service parked on the same port. Read by
    # PluginManager._instance_check; see plugins/comfyui/plugin.json for the shape.
    instance_check: Dict[str, Any] = field(default_factory=dict)
    # Frontend routes whose pages need this sidecar running, added to
    # plugin_bridge.ROUTE_PLUGIN_MAP so an extension needs no core edit.
    routes: List[str] = field(default_factory=list)
    # What the running service reaches, as {"needed": "local"|"internet",
    # "purpose": <network_access purpose id>}. Start is refused below it.
    network_access: Dict[str, str] = field(default_factory=dict)
    # Needs the media libraries, so Guaardvark Chat's install leaves it out.
    studio_only: bool = False

    @classmethod
    def from_json_file(cls, json_path: Path) -> 'PluginMetadata':
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            # Per-install overrides: an untracked plugin.local.json next to the
            # manifest wins over the git-tracked plugin.json, so operator edits
            # (e.g. a custom port for an external ComfyUI) survive updates.
            local_path = json_path.with_name('plugin.local.json')
            if local_path.exists():
                try:
                    with open(local_path, 'r', encoding='utf-8') as f:
                        local = json.load(f)
                    local_config = local.pop('config', {})
                    data.update(local)
                    if local_config:
                        data.setdefault('config', {}).update(local_config)
                except (OSError, ValueError) as e:
                    logger.warning(f"Ignoring invalid {local_path}: {e}")

            # The active profile may override the fresh-install default
            # (creator ships ComfyUI on). Carried as one env string so
            # start.sh's shell reader sees exactly the same answer; the
            # user's own toggle in plugin_state.json still wins over both.
            profile_defaults = os.environ.get('GUAARDVARK_PROFILE_PLUGIN_DEFAULTS')
            if profile_defaults:
                from backend.profiles import parse_plugin_defaults
                plugin_id = data.get('id', json_path.parent.name)
                override = parse_plugin_defaults(profile_defaults).get(plugin_id)
                if override is not None:
                    data.setdefault('config', {})['default_enabled'] = override

            config_data = data.pop('config', {})
            config = PluginConfig.from_dict(config_data)
            
            return cls(
                id=data.get('id', json_path.parent.name),
                name=data.get('name', data.get('id', 'Unknown')),
                version=data.get('version', '0.0.0'),
                description=data.get('description', ''),
                author=data.get('author', ''),
                type=data.get('type', 'service'),
                category=data.get('category', 'general'),
                port=data.get('port'),
                vram_estimate_mb=data.get('vram_estimate_mb', 0),
                core=data.get('core', False),
                dependencies=data.get('dependencies', []),
                config=config,
                requirements=data.get('requirements', {}),
                studio_only=bool(data.get('studio_only', False)),
                endpoints=data.get('endpoints', {}),
                instance_check=data.get('instance_check') or {},
                routes=[r for r in (data.get('routes') or []) if isinstance(r, str) and r.startswith('/')],
                network_access=data.get('network_access') or {},
            )
        except Exception as e:
            logger.error(f"Failed to load plugin metadata from {json_path}: {e}")
            raise
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'version': self.version,
            'description': self.description,
            'author': self.author,
            'type': self.type,
            'category': self.category,
            'port': self.port,
            'vram_estimate_mb': self.vram_estimate_mb,
            'core': self.core,
            'dependencies': self.dependencies,
            'config': self.config.to_dict(),
            'requirements': self.requirements,
            'endpoints': self.endpoints,
            'instance_check': self.instance_check,
        }
    
    def save(self, json_path: Path):
        try:
            with open(json_path, 'w', encoding='utf-8') as f:
                json.dump(self.to_dict(), f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save plugin metadata to {json_path}: {e}")
            raise


class PluginBase(ABC):
    
    def __init__(self, plugin_dir: Path):
        self.plugin_dir = plugin_dir
        self.metadata: Optional[PluginMetadata] = None
        self.status = PluginStatus.UNKNOWN
        self._load_metadata()
    
    def _load_metadata(self):
        json_path = self.plugin_dir / 'plugin.json'
        if json_path.exists():
            self.metadata = PluginMetadata.from_json_file(json_path)
            if self.metadata.config.enabled:
                self.status = PluginStatus.STOPPED
            else:
                self.status = PluginStatus.DISABLED
    
    @property
    def id(self) -> str:
        return self.metadata.id if self.metadata else self.plugin_dir.name
    
    @property
    def name(self) -> str:
        return self.metadata.name if self.metadata else self.id
    
    @property
    def is_enabled(self) -> bool:
        return self.metadata.config.enabled if self.metadata else False
    
    @property
    def is_running(self) -> bool:
        return self.status == PluginStatus.RUNNING
    
    @abstractmethod
    def start(self) -> bool:
        pass
    
    @abstractmethod
    def stop(self) -> bool:
        pass
    
    @abstractmethod
    def health_check(self) -> Dict[str, Any]:
        pass
    
    def enable(self) -> bool:
        if self.metadata:
            self.metadata.config.enabled = True
            self._save_config()
            self.status = PluginStatus.STOPPED
            return True
        return False
    
    def disable(self) -> bool:
        if self.is_running:
            self.stop()
        if self.metadata:
            self.metadata.config.enabled = False
            self._save_config()
            self.status = PluginStatus.DISABLED
            return True
        return False
    
    def _save_config(self):
        # Intentionally a no-op. plugin.json is the static manifest and
        # MUST NOT be mutated at runtime — runtime state lives in
        # data/plugin_state.json (user_enabled overlay), managed by
        # backend.plugins.plugin_manager.PluginManager.
        return
    
    def get_info(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'status': self.status.value,
            'enabled': self.is_enabled,
            'running': self.is_running,
            'metadata': self.metadata.to_dict() if self.metadata else None,
            'plugin_dir': str(self.plugin_dir),
        }
