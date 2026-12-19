// Every place on the Settings page a search can land on. `anchor` is the
// panel's element id (SettingsPage scrolls to /settings#<anchor>, and
// #settings-voice-<tab> opens the voice dialog on that tab). `label` is an i18n
// key; `keywords` are extra English words people type for that panel.
export const SETTINGS_INDEX = Object.freeze([
  {
    anchor: "settings-general",
    label: "search.settings.general",
    keywords: ["name", "picture", "avatar", "theme", "dark", "light", "language", "tips", "profile", "job order", "music folder", "layout", "sidebar", "menu"],
  },
  {
    anchor: "settings-models",
    label: "search.settings.models",
    keywords: ["chat model", "llm", "ollama", "embedding", "model"],
  },
  {
    anchor: "settings-chat",
    label: "search.settings.chat",
    keywords: ["conversation", "web search", "tools", "context", "prompt"],
  },
  {
    anchor: "settings-generation",
    label: "search.settings.generation",
    keywords: ["image", "video", "default model", "downloads", "studio", "render", "comfyui"],
  },
  {
    anchor: "settings-knowledge",
    label: "search.settings.knowledge",
    keywords: ["index", "indexing", "documents", "retrieval", "rag", "autoresearch"],
  },
  {
    anchor: "settings-agents",
    label: "search.settings.agents",
    keywords: ["mentor", "code guard", "memory", "memories", "agent"],
  },
  {
    anchor: "settings-sync",
    label: "search.settings.sync",
    keywords: ["interconnector", "other machines", "share"],
  },
  {
    anchor: "settings-data",
    label: "search.settings.data",
    keywords: ["backup", "restore", "export", "import", "rules"],
  },
  {
    anchor: "settings-danger",
    label: "search.settings.danger",
    keywords: ["delete", "reset", "restart", "clear", "stop models"],
  },
  {
    anchor: "settings-developer",
    label: "search.settings.developer",
    keywords: ["debug", "logging", "logs", "diagnostics"],
  },
  {
    anchor: "settings-about",
    label: "search.settings.about",
    keywords: ["version", "license"],
  },
  {
    anchor: "settings-api-key",
    label: "search.settings.apiKey",
    keywords: ["api key", "access", "password", "sign in", "protected"],
  },
  {
    anchor: "settings-remote-access",
    label: "search.settings.remoteAccess",
    keywords: ["phone", "mobile", "android", "app", "away from home"],
  },
  {
    anchor: "settings-updates",
    label: "search.settings.updates",
    keywords: ["update", "upgrade", "new version", "release"],
  },
  {
    anchor: "settings-network-access",
    label: "search.settings.networkAccess",
    keywords: ["internet", "offline", "network", "lan", "local network", "online"],
  },
  {
    anchor: "settings-voice-voice",
    label: "search.settings.voice",
    keywords: ["voice", "microphone", "mic", "speech", "listening", "wake word", "tts"],
  },
  {
    anchor: "settings-voice-status",
    label: "search.settings.voiceStatus",
    keywords: ["voice", "speech", "status", "this machine"],
  },
]);
