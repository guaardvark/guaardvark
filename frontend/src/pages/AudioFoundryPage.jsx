// frontend/src/pages/AudioFoundryPage.jsx
import React, { useCallback, useEffect, useState, useRef, Suspense } from "react";
import { formatUiError } from "../utils/uiError";
import { downloadUrl } from "../utils/downloadUrl";
import { CommercialAckAction, licenseAckFrom } from "../components/models/CommercialBlock";
import { fileNameOf } from "../utils/displayPath";
import {
  Box,
  Typography,
  Paper,
  Tabs,
  Tab,
  Grid,
  TextField,
  Button,
  Stack,
  Slider,
  CircularProgress,
  LinearProgress,
  Card,
  CardContent,
  Chip,
  Alert,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  ListSubheader,
  Switch,
  FormControlLabel,
  Collapse,
  Autocomplete,
  Tooltip,
  InputAdornment,
  ToggleButton,
  ToggleButtonGroup,
} from "@mui/material";
import {
  RecordVoiceOver as VoiceIcon,
  MusicNote as MusicIcon,
  GraphicEq as FxIcon,
  AutoFixHigh as MagicIcon,
  Save as SaveIcon,
  PlayArrow as PlayIcon,
  Close as CloseIcon,
  ExpandMore as ExpandMoreIcon,
  EditNote as WriteIcon,
} from "@mui/icons-material";
import { useLocation, useSearchParams } from "react-router-dom";
import Ace15TextCounter from "../components/audio/Ace15TextCounter";
import ScheduleRequestButton from "../components/jobs/ScheduleRequestButton";
import PromptWandButton from "../components/common/PromptWandButton";
import { offerComfyInstall } from "../api/pluginsService";
import { rewriteMusicPrompts } from "../api/promptWandService";
import PageLayout from "../components/layout/PageLayout";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import WaveformPlayer from "../components/audio/WaveformPlayer";
import axios from "axios";
import { openSocket } from "../api/sharedSocket";
import { startPluginsForRoute } from "../hooks/useGpuIntent";
import { ActionButton, DashboardStrip, DashboardTile } from "../components/settings/ui";
import AlertSnackbar from "../components/common/AlertSnackbar";
import MyVoices from "../components/audio/MyVoices";
import SingInMyVoice from "../components/audio/SingInMyVoice";
import AudioTracks from "../components/audio/AudioTracks";
import CoverMyRecording from "../components/audio/CoverMyRecording";
import VoiceConsentDialog from "../components/audio/VoiceConsentDialog";
import VoiceClipManager from "../components/audio/VoiceClipManager";
import VoiceMarkupToolbar from "../components/audio/VoiceMarkupToolbar";
import VoiceMarkupLegendDialog from "../components/audio/VoiceMarkupLegendDialog";
import {
  DEFAULT_VOICE_EMOTION,
  VOICE_EMOTION_ORDER,
  VOICE_EMOTION_PRESETS,
  insertPointTag,
  inspectVoiceScript,
  wrapSelectionWithTag,
} from "../utils/voiceMarkup";
import { confirmVoiceClipConsent, voiceClipAudioUrl, writeSong } from "../api/audioFoundryService";
import { languageDefaultOf } from "../api/savedVoicesService";
import { SONG_RECIPES } from "../config/songRecipes";
import SettingsIcon from "@mui/icons-material/Settings";
import lazyWithReload from "../utils/lazyWithReload";
import { useUiTranslation, translate, Trans } from "../i18n";
import ResetSettingsButton from "../components/layout/ResetSettingsButton";
import { useOpeningSettings, useSaveSettings } from "../hooks/useSavedSettings";
import { clearSavedSettings } from "../utils/savedSettings";
import { CardWorkspace } from "../components/board";
import { useModelsChanged } from "../stores/useModelDownloadsStore";

const AudioFoundryModelsModal = lazyWithReload(() => import("../components/modals/AudioFoundryModelsModal"));

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
// Audio Foundry job statuses before it finishes (plugins/audio_foundry/service/jobs.py).
const ACTIVE_JOB_STATUSES = ["queued", "running"];
// What a job of each intent makes, as an audio.monitor.otherJob key; "sing" makes a song.
const OTHER_JOB_KIND = { music: "music", sing: "music", voice: "voice", fx: "fx" };

// Start goes through the same route path as opening this page, so a plugin it
// starts is stopped again when the person leaves Audio Studio.
const AUDIO_ROUTE = "/audio";
const AUDIO_PLUGIN_ID = "audio_foundry";

// Hardcoded fallback if /api/audio-foundry/voices is unreachable (the backend
// answers it from the checkout's catalog while the plugin is stopped, so this
// is for a backend that does not answer). The live source of truth is the GET
// /voices endpoint, which the frontend fetches on mount. The two should stay
// roughly aligned.
const FALLBACK_VOICES = [
  { label: "American Female", voices: [
    { id: "af_heart",   label: "Heart (default)" },
    { id: "af_bella",   label: "Bella" },
    { id: "af_nicole",  label: "Nicole" },
    { id: "af_sarah",   label: "Sarah" },
    { id: "af_sky",     label: "Sky" },
    { id: "af_alloy",   label: "Alloy" },
    { id: "af_aoede",   label: "Aoede" },
    { id: "af_jessica", label: "Jessica" },
    { id: "af_kore",    label: "Kore" },
    { id: "af_nova",    label: "Nova" },
    { id: "af_river",   label: "River" },
  ]},
  { label: "American Male", voices: [
    { id: "am_adam",    label: "Adam" },
    { id: "am_michael", label: "Michael" },
    { id: "am_eric",    label: "Eric" },
    { id: "am_echo",    label: "Echo" },
    { id: "am_fenrir",  label: "Fenrir" },
    { id: "am_liam",    label: "Liam" },
    { id: "am_onyx",    label: "Onyx" },
    { id: "am_puck",    label: "Puck" },
    { id: "am_santa",   label: "Santa" },
  ]},
  { label: "British Female", voices: [
    { id: "bf_emma",     label: "Emma" },
    { id: "bf_isabella", label: "Isabella" },
    { id: "bf_alice",    label: "Alice" },
    { id: "bf_lily",     label: "Lily" },
  ]},
  { label: "British Male", voices: [
    { id: "bm_george",  label: "George" },
    { id: "bm_lewis",   label: "Lewis" },
    { id: "bm_daniel",  label: "Daniel" },
    { id: "bm_fable",   label: "Fable" },
  ]},
  { label: "Spanish Female", voices: [
    { id: "ef_dora",    label: "Dora" },
  ]},
  { label: "Spanish Male", voices: [
    { id: "em_alex",    label: "Alex" },
    { id: "em_santa",   label: "Santa" },
  ]},
  { label: "French Female", voices: [
    { id: "ff_siwis",   label: "Siwis" },
  ]},
  { label: "Hindi Female", voices: [
    { id: "hf_alpha",   label: "Alpha" },
    { id: "hf_beta",    label: "Beta" },
  ]},
  { label: "Hindi Male", voices: [
    { id: "hm_omega",   label: "Omega" },
    { id: "hm_psi",     label: "Psi" },
  ]},
  { label: "Italian Female", voices: [
    { id: "if_sara",    label: "Sara" },
  ]},
  { label: "Italian Male", voices: [
    { id: "im_nicola",  label: "Nicola" },
  ]},
  { label: "Japanese Female", voices: [
    { id: "jf_alpha",      label: "Alpha" },
    { id: "jf_gongitsune", label: "Gongitsune" },
    { id: "jf_nezumi",     label: "Nezumi" },
    { id: "jf_tebukuro",   label: "Tebukuro" },
  ]},
  { label: "Japanese Male", voices: [
    { id: "jm_kumo",    label: "Kumo" },
  ]},
  { label: "Mandarin Chinese Female", voices: [
    { id: "zf_xiaobei",  label: "Xiaobei" },
    { id: "zf_xiaoxiao", label: "Xiaoxiao" },
    { id: "zf_xiaoyi",   label: "Xiaoyi" },
  ]},
  { label: "Mandarin Chinese Male", voices: [
    { id: "zm_yunjian", label: "Yunjian" },
    { id: "zm_yunxi",   label: "Yunxi" },
    { id: "zm_yunxia",  label: "Yunxia" },
    { id: "zm_yunyang", label: "Yunyang" },
  ]},
  { label: "Brazilian Portuguese Female", voices: [
    { id: "pf_dora",    label: "Dora" },
  ]},
  { label: "Brazilian Portuguese Male", voices: [
    { id: "pm_alex",    label: "Alex" },
    { id: "pm_santa",   label: "Santa" },
  ]},
];

// Suno-style tag palette for the Music tab. These are also the vocabulary
// the LLM rewriter is taught to prefer (see music_prompt_rewriter.py), so
// keeping the two lists rough cousins helps the user's mental model.
const MUSIC_GENRES = [
  "Cinematic", "Synthwave", "Lo-fi", "Ambient", "Classical", "Orchestral",
  "Jazz", "Electronic", "Hip-hop", "Rock", "Folk", "Cyberpunk",
];
const MUSIC_MOODS = [
  "Dark", "Uplifting", "Melancholy", "Energetic",
  "Calm", "Epic", "Romantic", "Tense", "Dreamy",
];
const MUSIC_INSTRUMENTS = [
  "Piano", "Cello", "Violin", "Synth", "Electric guitar",
  "Acoustic guitar", "Drums", "Strings", "Brass", "Choir",
];

// The tags above go to the rewriter in English; this is how a chip shows them.
const musicTagLabel = (tag) => ({
  Cinematic: translate("audio.musicTags.cinematic"),
  Synthwave: translate("audio.musicTags.synthwave"),
  "Lo-fi": translate("audio.musicTags.lofi"),
  Ambient: translate("audio.musicTags.ambient"),
  Classical: translate("audio.musicTags.classical"),
  Orchestral: translate("audio.musicTags.orchestral"),
  Jazz: translate("audio.musicTags.jazz"),
  Electronic: translate("audio.musicTags.electronic"),
  "Hip-hop": translate("audio.musicTags.hipHop"),
  Rock: translate("audio.musicTags.rock"),
  Folk: translate("audio.musicTags.folk"),
  Cyberpunk: translate("audio.musicTags.cyberpunk"),
  Dark: translate("audio.musicTags.dark"),
  Uplifting: translate("audio.musicTags.uplifting"),
  Melancholy: translate("audio.musicTags.melancholy"),
  Energetic: translate("audio.musicTags.energetic"),
  Calm: translate("audio.musicTags.calm"),
  Epic: translate("audio.musicTags.epic"),
  Romantic: translate("audio.musicTags.romantic"),
  Tense: translate("audio.musicTags.tense"),
  Dreamy: translate("audio.musicTags.dreamy"),
  Piano: translate("audio.musicTags.piano"),
  Cello: translate("audio.musicTags.cello"),
  Violin: translate("audio.musicTags.violin"),
  Synth: translate("audio.musicTags.synth"),
  "Electric guitar": translate("audio.musicTags.electricGuitar"),
  "Acoustic guitar": translate("audio.musicTags.acousticGuitar"),
  Drums: translate("audio.musicTags.drums"),
  Strings: translate("audio.musicTags.strings"),
  Brass: translate("audio.musicTags.brass"),
  Choir: translate("audio.musicTags.choir"),
})[tag] || tag;

// "Default" in the voice picker: send no voice_id and let Audio Foundry pick
// (Chatterbox's stock voice in auto, Kokoro's default voice in kokoro).
const DEFAULT_VOICE = "default";

// Chatterbox speaks English with its own model; every other language needs
// the optional Chatterbox Multilingual install (this Manage-models id).
const CHATTERBOX_ENGLISH = "en";
const CHATTERBOX_MTL = "chatterbox-multilingual";
// The optional English model that performs [laugh], [sigh] and the other reactions.
const CHATTERBOX_TURBO = "chatterbox-turbo";

// The engine a voice request will use (plugins/audio_foundry/backends/voice_gen.py):
// in auto a reference clip means Chatterbox, a picked built-in voice means Kokoro.
const voiceEngine = (voiceBackend, voiceId, referenceClip) => {
  if (voiceBackend !== "auto") return voiceBackend;
  if (referenceClip) return "chatterbox";
  if (voiceId && voiceId !== DEFAULT_VOICE) return "kokoro";
  return "auto";
};

// Compose chip selections + free text into the LLM rewriter's input. The
// rewriter expects natural-ish input (it was trained on prose-to-tags), so
// we just join with commas and let it sort the vocabulary out.
// `languageRow`: the Manage-models row a picked voice's language still needs
// (Japanese and Mandarin are their own Install), or null.
// `chatterboxLanguage`: the language Chatterbox speaks; any but English is
// Chatterbox Multilingual's (plugins/audio_foundry/backends/chatterbox_mtl_files.json).
// `chatterboxPack`: the language pack that language also needs (Hebrew, Russian),
// or null. `turbo`: English is spoken with Chatterbox Turbo, which has no Kokoro fallback.
const idsForTab = (tab, voiceBackend, musicModel, voiceId, referenceClip, languageRow, fxModel, chatterboxLanguage, chatterboxPack, turbo) => {
  if (tab === 0) {
    const engine = voiceEngine(voiceBackend, voiceId, referenceClip);
    if (engine === "kokoro") return { ids: languageRow ? ["kokoro", languageRow] : ["kokoro"], any: false };
    if (chatterboxLanguage && chatterboxLanguage !== CHATTERBOX_ENGLISH) {
      return { ids: chatterboxPack ? [CHATTERBOX_MTL, chatterboxPack] : [CHATTERBOX_MTL], any: false };
    }
    if (turbo) return { ids: [CHATTERBOX_TURBO], any: false };
    if (engine === "chatterbox") return { ids: ["chatterbox"], any: false };
    return { ids: ["chatterbox", "kokoro"], any: true };
  }
  // Music model values are the catalog ids.
  if (tab === 1) return { ids: [musicModel], any: false };
  return { ids: [fxModel], any: false };
};

// FX Lab models, catalog ids. A model's longest piece comes from its catalog row.
const FX_SAO = "stable-audio-open";
const FX_SA3 = "stable-audio-3-medium";
const SAO_MAX_SECONDS = 47;

const missingCatalogRows = (catalog, ids, any) => {
  const rows = ids.map((id) => catalog.find((m) => m.id === id)).filter(Boolean);
  if (!rows.length) return [];
  if (any) return rows.some((m) => m.installed) ? [] : rows;
  return rows.filter((m) => !m.installed);
};

const composeMusicIntent = (genres, moods, instruments, extraText) => {
  const parts = [
    ...genres,
    ...moods,
    ...instruments,
  ].map((s) => s.toLowerCase());
  const extra = (extraText || "").trim();
  if (extra) parts.push(extra);
  return parts.join(", ");
};

// ACE-Step 1.5 reads a sentence. Chips are hints appended to it, not the caption.
const composeAce15Query = (genres, moods, instruments, extraText) => {
  const hints = [...genres, ...moods, ...instruments].map((s) => s.toLowerCase());
  const text = (extraText || "").trim();
  if (text && hints.length) return `${text}\n\nAlso: ${hints.join(", ")}`;
  if (text) return text;
  return hints.join(", ");
};

const MAX_SEED = 4294967295;
const DIRECT_DEFAULTS = { bpm: null, keyscale: "", timesignature: "", vocal_language: "en", seed: "", sketch: false };
const DEFAULT_SONG_SECONDS = 60;
const POLISH_CHOICE_KEY = "guaardvark.audio.musicPolish";
// The wand on the v1 / Music 3 style box: tag rewrites have no camera.
const MUSIC_WAND_DIRECTIONS = ["detail", "shorter", "variations"];
const MUSIC_WAND_LABELS = {
  rewrite: "layoutCommon.promptWand.rewriteMusic",
  detailHelp: "layoutCommon.promptWand.detailMusicHelp",
  shorterHelp: "layoutCommon.promptWand.shorterMusicHelp",
};

const METERS = [
  { value: "4", label: "4/4" },
  { value: "3", label: "3/4" },
  { value: "6", label: "6/8" },
  { value: "2", label: "2/4" },
];

// [code sent to ACE-Step, name as shown].
const vocalLanguages = () => [
  ["", translate("audio.languages.auto")],
  ["en", translate("audio.languages.en")],
  ["es", translate("audio.languages.es")],
  ["fr", translate("audio.languages.fr")],
  ["de", translate("audio.languages.de")],
  ["it", translate("audio.languages.it")],
  ["pt", translate("audio.languages.pt")],
  ["nl", translate("audio.languages.nl")],
  ["pl", translate("audio.languages.pl")],
  ["ja", translate("audio.languages.ja")],
  ["ko", translate("audio.languages.ko")],
  ["zh", translate("audio.languages.zh")],
  ["yue", translate("audio.languages.yue")],
  ["hi", translate("audio.languages.hi")],
  ["bn", translate("audio.languages.bn")],
  ["ar", translate("audio.languages.ar")],
  ["ru", translate("audio.languages.ru")],
];

const meterLabel = (value) => METERS.find((m) => m.value === String(value))?.label || value || "";

// The section tags the Lyrics box offers as buttons. ACE-Step reads them in
// English whatever the interface language. Verse is numbered when inserted.
const SECTION_TAGS = ["Intro", "Verse", "Pre-Chorus", "Chorus", "Bridge", "Solo", "Instrumental", "Outro"];
const SONG_MIN_SECONDS = 10;
const SONG_MAX_SECONDS = 240;
// MiniMax Music 3's length is the node's max_duration, an upper limit: the model ends the
// song where the lyrics and the outro end. Its catalog row names the limit (max_clip_s).
const MUSIC3_ID = "minimax-music3-int8";
const MUSIC3_MAX_SECONDS = 300;

// Recipes in picker order: each group together, groups in the order the file first names them.
const RECIPE_OPTIONS = (() => {
  const groups = [];
  SONG_RECIPES.forEach((r) => { if (!groups.includes(r.group)) groups.push(r.group); });
  return [...SONG_RECIPES].sort((a, b) => groups.indexOf(a.group) - groups.indexOf(b.group));
})();
const recipePlanFields = (r) => {
  const fields = {};
  if (r.bpm) fields.bpm = Number(r.bpm);
  if (r.key) fields.keyscale = r.key;
  if (r.meter) fields.timesignature = String(r.meter);
  return fields;
};
const recipeGroupKey = (group) => String(group || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

// A recipe's structure as an empty lyric sheet: "[Verse 1]\n\n[Chorus]\n\n...".
const lyricSkeleton = (structure) => (
  (structure || []).length ? `${structure.map((section) => `[${section}]`).join("\n\n")}\n` : ""
);

// "[Verse 1]" on the first verse, then one more than the highest verse so far;
// an unnumbered [Verse] counts as its place among the verses.
const nextVerseTag = (lyrics) => {
  const verses = [...String(lyrics || "").matchAll(/^[ \t]*\[\s*verse(?:\s+(\d+))?\s*\]/gim)];
  const highest = verses.reduce((most, m, i) => Math.max(most, m[1] ? Number(m[1]) : i + 1), 0);
  return `[Verse ${highest + 1}]`;
};

// `tag` on a line of its own at `caret` (the end when null): a caret inside a
// line moves to that line's end, and a blank line separates it from the
// section before. Returns the new text and where the caret goes, the start of
// the line under the tag.
const withSectionTag = (text, caret, tag) => {
  let at = caret == null ? text.length : Math.min(Math.max(caret, 0), text.length);
  if (at > 0 && text[at - 1] !== "\n") {
    const lineEnd = text.indexOf("\n", at);
    at = lineEnd === -1 ? text.length : lineEnd;
  }
  const before = text.slice(0, at);
  const after = text.slice(at);
  let lead = "\n\n";
  if (!before || before.endsWith("\n\n")) lead = "";
  else if (before.endsWith("\n")) lead = "\n";
  const tail = after.startsWith("\n") ? "" : "\n";
  const next = `${before}${lead}${tag}${tail}${after}`;
  return { text: next, caret: before.length + lead.length + tag.length + 1 };
};

const languageLabel = (code) => {
  if (!code || code === "unknown") return "";
  const row = vocalLanguages().find(([value]) => value === code);
  return row ? row[1] : code;
};

const lockSummary = (locks) => {
  if (!locks) return "";
  const parts = [];
  if (locks.bpm) parts.push(`${locks.bpm} bpm`);
  if (locks.keyscale) parts.push(locks.keyscale);
  if (locks.timesignature) parts.push(meterLabel(locks.timesignature));
  if (locks.vocal_language) parts.push(locks.vocal_language);
  return parts.join(", ");
};

// The settings the page remembers between visits (utils/savedSettings), with
// the value each has on a first visit and after Reset settings.
const SAVED_SETTINGS_PAGE = "audioFoundry";
const SETTING_DEFAULTS = {
  activeTab: 0,
  duration: DEFAULT_SONG_SECONDS,
  fxDuration: 10,
  fxModel: FX_SAO,
  musicModel: "ace-step",
  musicInstrumental: false,
  musicArrange: false,
  // MiniMax Music 3's limit; null is the model's maximum.
  music3Limit: null,
  // The song file ACE-Step writes: "wav" or "mp3". MiniMax writes FLAC either way.
  musicFormat: "wav",
  voiceBackend: "auto",
  voiceId: DEFAULT_VOICE,
  voiceEmotion: DEFAULT_VOICE_EMOTION,
  voiceTurbo: false,
  // Slider values moved away from the emotion's preset, {exaggeration, cfg_weight,
  // temperature}; a knob left out reads the preset's value.
  voiceDelivery: {},
};

// The text the songs and clips are made from, kept in this browser across visits
// in their own entry, apart from the settings (issue #551): lyrics can be long.
// Reset settings leaves them alone; Clear text empties the open tab's.
const DRAFTS_PAGE = "audioFoundryDrafts";
const DRAFT_DEFAULTS = {
  voiceText: "",
  fxPrompt: "",
  songTitle: "",
  musicGenres: [],
  musicMoods: [],
  musicInstruments: [],
  musicExtra: "",
  musicLyrics: "",
};
const draftList = (value) => (Array.isArray(value) ? value.filter((v) => typeof v === "string") : []);

const AudioFoundryPage = () => {
  const { t, language: uiLanguage } = useUiTranslation();
  const opening = useOpeningSettings(SAVED_SETTINGS_PAGE, SETTING_DEFAULTS);
  const drafts = useOpeningSettings(DRAFTS_PAGE, DRAFT_DEFAULTS);
  const takeDraft = useLocation().state?.longTakeDraft;
  const [activeTab, setActiveTab] = useState(takeDraft ? 2 : [0, 1, 2].includes(opening.activeTab) ? opening.activeTab : 0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // Set with an error that Commercial-safe models can lift once a license is confirmed.
  const [licenceAsk, setLicenceAsk] = useState(null);
  const [result, setResult] = useState(null);
  // Bumped when a new track is filed, so the Tracks card lists it.
  const [tracksVersion, setTracksVersion] = useState(0);
  // Async-job state: a long transcript returns 202 + job_id and we poll.
  const [progress, setProgress] = useState(null);  // {current,total,status} while a job runs
  const [jobId, setJobId] = useState(null);
  const pollRef = useRef(null);
  const jobIdRef = useRef(null);
  jobIdRef.current = jobId;
  // Queued or running Audio Foundry jobs this page did not start (chat, MCP, a schedule).
  const [otherJobs, setOtherJobs] = useState([]);
  const [cancellingJobs, setCancellingJobs] = useState([]);

  // Form States
  const [voiceText, setVoiceText] = useState(drafts.voiceText);
  const [fxPrompt, setFxPrompt] = useState(drafts.fxPrompt);
  const [duration, setDuration] = useState(opening.duration);
  const [music3Limit, setMusic3Limit] = useState(
    Number.isFinite(opening.music3Limit) ? opening.music3Limit : null,
  );
  // FX Lab has its own length, set by its model: Stable Audio Open stops at 47 s,
  // Stable Audio 3 Medium at its catalog's max_duration_s.
  const [fxDuration, setFxDuration] = useState(opening.fxDuration);
  // Stable Audio 3 Medium once installed (the catalog's defaults.fx), else Stable
  // Audio Open, until a model is picked here or a retry fills one in.
  const [fxModel, setFxModel] = useState([FX_SAO, FX_SA3].includes(opening.fxModel) ? opening.fxModel : FX_SAO);
  const fxModelPicked = useRef(opening.restored);
  const defaultFxModel = useRef(SETTING_DEFAULTS.fxModel);

  // Music tab — Suno-style chip composition. The style box is sent as it
  // reads; the prompt wand rewrites it into tags there when asked.
  // `musicGenres/Moods/Instruments` are arrays of selected chip labels.
  // `musicExtra` is the free-text "additional details" box.
  // `musicInstrumental` forces an instrumental; an empty Lyrics box is one too.
  // `musicPolish` turns on the ACE-Step 1.5 polish step (tempo, key, meter...).
  // `musicPolishing` is a separate spinner state for that call so we
  //   can show "Polishing..." distinct from the longer "Composing..." gen call.
  const [musicGenres, setMusicGenres] = useState(() => draftList(drafts.musicGenres));
  const [musicMoods, setMusicMoods] = useState(() => draftList(drafts.musicMoods));
  const [musicInstruments, setMusicInstruments] = useState(() => draftList(drafts.musicInstruments));
  const [musicExtra, setMusicExtra] = useState(drafts.musicExtra);
  const [musicInstrumental, setMusicInstrumental] = useState(opening.musicInstrumental);
  // Music backend: the sidecar's ACE-Step v1, the sidecar's optional
  // ACE-Step 1.5, or MiniMax Music 3 through ComfyUI, which sings tagged lyrics.
  // The optional ones are offered only when installed (the registry says),
  // otherwise the option names the modal. The page opens on the catalog's
  // default (an installed model when there is one) until a model is picked
  // here or a retry fills one in.
  const [musicModel, setMusicModel] = useState(opening.musicModel);
  // A restored model counts as picked while the catalog still has it installed.
  const musicModelPicked = useRef(opening.restored);
  const defaultMusicModel = useRef(SETTING_DEFAULTS.musicModel);
  const [catalogChecked, setCatalogChecked] = useState(false);
  const [musicLyrics, setMusicLyrics] = useState(drafts.musicLyrics);
  const [catalog, setCatalog] = useState([]);
  const [pluginInfo, setPluginInfo] = useState({ running: false, enabled: false, status: "unknown" });
  const [modelsModalOpen, setModelsModalOpen] = useState(false);
  const [highlightModelId, setHighlightModelId] = useState(null);
  const [toast, setToast] = useState({ open: false, message: "", severity: "info" });
  const showMessage = useCallback((message, severity = "info") => {
    setToast({ open: true, message, severity });
  }, []);
  const refreshCatalog = useCallback(() => {
    axios.get(`${API_BASE}/audio-foundry/models`)
      .then(({ data }) => {
        if (!data?.success) return;
        setCatalog(data.models || []);
        setMusicModel((current) => {
          const row = (data.models || []).find((m) => m.id === current);
          if (row && !row.installed) musicModelPicked.current = false;
          return !musicModelPicked.current && data.defaults?.music ? data.defaults.music : current;
        });
        defaultMusicModel.current = data.defaults?.music || SETTING_DEFAULTS.musicModel;
        setFxModel((current) => {
          const row = (data.models || []).find((m) => m.id === current);
          if (row && !row.installed) fxModelPicked.current = false;
          return !fxModelPicked.current && data.defaults?.fx ? data.defaults.fx : current;
        });
        defaultFxModel.current = data.defaults?.fx || SETTING_DEFAULTS.fxModel;
        setPluginInfo(data.plugin || { running: false, enabled: false, status: "unknown" });
      })
      .catch(() => {})
      .finally(() => setCatalogChecked(true));
  }, []);
  useEffect(() => { refreshCatalog(); }, [refreshCatalog]);
  // A model download can finish after the models dialog closed.
  useModelsChanged("audio", refreshCatalog);
  // Plugin list pushes keep the tile, banner and Generate current however
  // Audio Foundry is started or stopped; the read above is the first value.
  useEffect(() => {
    const socket = openSocket();
    socket.on("connect", () => socket.emit("subscribe_plugins"));
    socket.on("plugins:status", (payload) => {
      const entry = (payload?.plugins || []).find((p) => p.id === AUDIO_PLUGIN_ID);
      if (!entry) return;
      setPluginInfo((prev) => ({ ...prev, running: !!entry.running, status: entry.status || prev.status }));
    });
    return () => socket.disconnect();
  }, []);
  const [startRequested, setStartRequested] = useState(false);
  // Resolves to why Audio Foundry did not start, or null once it runs, so a
  // press that needs it (Arrange) can start it and then carry on.
  const startAudioFoundry = useCallback(async () => {
    setStartRequested(true);
    let problem = null;
    try {
      const res = await startPluginsForRoute(AUDIO_ROUTE);
      if (!res?.success) problem = res?.error || t("models.audioFoundryModels.pluginStartFailed");
    } catch (err) {
      problem = err?.message || t("models.audioFoundryModels.pluginStartFailed");
    } finally {
      setStartRequested(false);
      refreshCatalog();
    }
    if (problem) showMessage(problem, "error");
    else showMessage(t("models.audioFoundryModels.pluginStarted"), "success");
    return problem;
  }, [refreshCatalog, showMessage, t]);
  // /audio?models=<id> opens Manage models on that row; the Cast page's voice
  // picker links here for a voice that is not installed.
  const [searchParams, setSearchParams] = useSearchParams();
  useEffect(() => {
    const wanted = searchParams.get("models");
    if (wanted === null) return;
    setHighlightModelId(wanted || null);
    setModelsModalOpen(true);
    const next = new URLSearchParams(searchParams);
    next.delete("models");
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);
  const music3Ready = catalog.find((m) => m.id === MUSIC3_ID)?.installed ?? null;
  const music3MaxSeconds = catalog.find((m) => m.id === MUSIC3_ID)?.max_duration_s || MUSIC3_MAX_SECONDS;
  const music3Seconds = Math.min(music3Limit ?? music3MaxSeconds, music3MaxSeconds);
  const ace15Ready = catalog.find((m) => m.id === "ace-step-1.5")?.installed ?? null;
  const aceV1Ready = catalog.find((m) => m.id === "ace-step")?.installed ?? null;
  const saoReady = catalog.find((m) => m.id === FX_SAO)?.installed ?? null;
  const sa3Ready = catalog.find((m) => m.id === FX_SA3)?.installed ?? null;
  const fxMaxSeconds = catalog.find((m) => m.id === fxModel)?.max_duration_s || SAO_MAX_SECONDS;
  // A shorter model's limit pulls a longer length back within it.
  useEffect(() => {
    setFxDuration((current) => Math.min(current, fxMaxSeconds));
  }, [fxMaxSeconds]);
  const [musicPolish, setMusicPolish] = useState(true);
  // The chips as they were before the wand folded them into the style box,
  // with the box text they went with, so stepping back to it restores them.
  const chipsBeforeWand = useRef(null);
  const [musicPolishing, setMusicPolishing] = useState(false);
  // ACE-Step 1.5 arrangement from the loaded planner. Editable, then composed.
  const [arrangement, setArrangement] = useState(null);
  const [arranging, setArranging] = useState(false);
  // On: ACE-Step's planner rewrites the song (Advanced). Off: the text and the
  // fields below go straight to the model.
  const [musicArrange, setMusicArrange] = useState(opening.musicArrange);
  const [musicFormat, setMusicFormat] = useState(opening.musicFormat === "mp3" ? "mp3" : "wav");
  const [directFields, setDirectFields] = useState({ ...DIRECT_DEFAULTS });
  // Who set each 1.5 field: "you" or "polisher". Editing the text clears only
  // the polisher's values; yours stay.
  const [fieldOwner, setFieldOwner] = useState({});
  // The 1.5 polisher's answer: {lyrics, tagChanges, notes, fallback}.
  const [polished, setPolished] = useState(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  // The recipe picked (config/songRecipes.js), or null. It fills the form once;
  // while it stays picked its structure goes to Write lyrics and, with
  // Arrange on, its tempo, key and meter go to the planner.
  const [recipe, setRecipe] = useState(null);
  // The section outline a recipe put in an empty Lyrics box. The next recipe
  // may replace it; words someone typed are never replaced.
  const recipeSkeleton = useRef(null);
  const lyricsInput = useRef(null);
  // The song's name. Sent with the song request, so the library files the
  // song under it, and used for a scheduled song's name.
  const [songTitle, setSongTitle] = useState(drafts.songTitle);
  const [writing, setWriting] = useState(false);
  // The last Write lyrics: {mode, lyrics, style, title, skeleton, styleFilled}
  // as they were before it, so Undo can put them back, plus `fallback` and
  // `note`, its reason. Cleared once the lyrics are edited.
  const [lastWrite, setLastWrite] = useState(null);
  // The lyrics that write came back with, unedited: the button then offers to write again.
  const [writtenLyrics, setWrittenLyrics] = useState(null);
  const instrumental = musicInstrumental
    || (!musicLyrics.trim() && !(musicModel === "ace-step-1.5" && musicArrange));
  const [voiceBackend, setVoiceBackend] = useState(["auto", "chatterbox", "kokoro"].includes(opening.voiceBackend) ? opening.voiceBackend : "auto");
  const [voiceId, setVoiceId] = useState(opening.voiceId);
  const [voiceEmotion, setVoiceEmotion] = useState(
    VOICE_EMOTION_PRESETS[opening.voiceEmotion] ? opening.voiceEmotion : DEFAULT_VOICE_EMOTION,
  );
  const [voiceTurbo, setVoiceTurbo] = useState(!!opening.voiceTurbo);
  const [voiceDelivery, setVoiceDelivery] = useState(
    opening.voiceDelivery && typeof opening.voiceDelivery === "object" ? opening.voiceDelivery : {},
  );
  const [voiceSeed, setVoiceSeed] = useState("");
  const [deliveryOpen, setDeliveryOpen] = useState(false);
  const [markupGuideOpen, setMarkupGuideOpen] = useState(false);
  const voiceScriptInput = useRef(null);
  // Saved once the catalog has had its say on a restored music model.
  useSaveSettings(
    SAVED_SETTINGS_PAGE,
    {
      activeTab, duration, fxDuration, fxModel, musicModel, musicInstrumental, musicArrange, music3Limit,
      musicFormat, voiceBackend, voiceId, voiceEmotion, voiceTurbo, voiceDelivery,
    },
    catalogChecked,
  );
  useSaveSettings(DRAFTS_PAGE, {
    voiceText, fxPrompt, songTitle, musicGenres, musicMoods, musicInstruments, musicExtra, musicLyrics,
  });
  // Clear text: empties the text of the open tab (kept across visits, see
  // DRAFTS_PAGE), with what was derived from it on the Music tab.
  const clearText = () => {
    if (activeTab === 0) {
      setVoiceText("");
    } else if (activeTab === 2) {
      setFxPrompt("");
    } else {
      setSongTitle("");
      setMusicGenres([]);
      setMusicMoods([]);
      setMusicInstruments([]);
      setMusicExtra("");
      setMusicLyrics("");
      chipsBeforeWand.current = null;
      setRecipe(null);
      recipeSkeleton.current = null;
      setArrangement(null);
      setPolished(null);
      setLastWrite(null);
      setWrittenLyrics(null);
    }
  };
  // Reset settings: back to a first visit's values; text, lyrics and tags stay.
  const resetSettings = () => {
    clearSavedSettings(SAVED_SETTINGS_PAGE);
    musicModelPicked.current = false;
    fxModelPicked.current = false;
    setDuration(SETTING_DEFAULTS.duration);
    setFxDuration(SETTING_DEFAULTS.fxDuration);
    setFxModel(defaultFxModel.current);
    setMusicModel(defaultMusicModel.current);
    setMusicInstrumental(SETTING_DEFAULTS.musicInstrumental);
    setMusicArrange(SETTING_DEFAULTS.musicArrange);
    setMusic3Limit(SETTING_DEFAULTS.music3Limit);
    setMusicFormat(SETTING_DEFAULTS.musicFormat);
    setVoiceBackend(SETTING_DEFAULTS.voiceBackend);
    setVoiceId(SETTING_DEFAULTS.voiceId);
    setVoiceEmotion(SETTING_DEFAULTS.voiceEmotion);
    setVoiceTurbo(SETTING_DEFAULTS.voiceTurbo);
    setVoiceDelivery(SETTING_DEFAULTS.voiceDelivery);
    setVoiceSeed("");
  };
  const [voiceGroups, setVoiceGroups] = useState(FALLBACK_VOICES);
  // Chatterbox's languages from /voices ({code, label, preprocessor,
  // preprocessor_installed, pack, available}); empty until it answers, which
  // hides the picker. `pack` is {id, name, adds, installed, required} for a
  // language with a language pack; a required one must be installed first.
  const [chatterboxLanguages, setChatterboxLanguages] = useState([]);
  const [chatterboxLanguage, setChatterboxLanguage] = useState(CHATTERBOX_ENGLISH);

  // Chatterbox reference clips for zero-shot voice cloning. `referenceClip`
  // holds the currently-selected clip object {id, filename, path, consented};
  // null means "use Chatterbox's default voice". `voiceClipLibrary` is the
  // list of previously-uploaded clips fetched from /voice-clips.
  const [referenceClip, setReferenceClip] = useState(null);
  const [voiceClipLibrary, setVoiceClipLibrary] = useState([]);
  const [uploadingClip, setUploadingClip] = useState(false);
  // A clip is cloned only after the person confirms the consent statement:
  // before a new clip is imported, or before an older clip without a record
  // is used. {file} or {clip} while the dialog is open.
  const [consentStatement, setConsentStatement] = useState("");
  const [consentRequest, setConsentRequest] = useState(null);

  // Verbatim prompts in Settings starts songs with the AI passes off, unless this
  // browser last chose otherwise. A retry keeps the way that song was made.
  useEffect(() => {
    if (new URLSearchParams(window.location.search).has("retry_doc")) return;
    let saved = null;
    try {
      saved = window.localStorage.getItem(POLISH_CHOICE_KEY);
    } catch (_) { /* storage blocked: the default applies */ }
    const applySaved = () => { if (saved === "1" || saved === "0") setMusicPolish(saved === "1"); };
    axios.get(`${API_BASE}/settings/verbatim_prompts`)
      .then(({ data }) => {
        if (data?.data?.enabled) {
          setMusicArrange(false);
          setMusicPolish(false);
        }
        applySaved();
      })
      .catch(applySaved);
  }, []);

  // Adjust & Retry from the Media page: /audio?retry_doc=<document> fills the
  // Music or FX tab with what that song or sound was made with. An ACE-Step
  // 1.5 song gets its accepted arrangement back, so it is not planned again;
  // the others get the prompt that was sent, as written.
  useEffect(() => {
    const docId = searchParams.get("retry_doc");
    if (!docId) return;
    musicModelPicked.current = true;
    fxModelPicked.current = true;
    const next = new URLSearchParams(searchParams);
    next.delete("retry_doc");
    setSearchParams(next, { replace: true });
    axios.get(`${API_BASE}/files/document/${docId}`)
      .then(({ data }) => {
        const meta = (data?.data || data)?.metadata || {};
        const planned = meta.arrangement || {};
        const seconds = Math.round(meta.requested_duration_s || meta.duration_s || 0);
        if (String(meta.backend || "").startsWith("stable_audio")) {
          setActiveTab(2);
          setFxModel(meta.backend === "stable_audio_3_medium" ? FX_SA3 : FX_SAO);
          setFxPrompt(meta.prompt || "");
          if (seconds) setFxDuration(seconds);
        } else {
          setActiveTab(1);
          setMusicGenres([]);
          setMusicMoods([]);
          setMusicInstruments([]);
          chipsBeforeWand.current = null;
          // A song made before is not the recipe or the written lyrics still on the form.
          setRecipe(null);
          recipeSkeleton.current = null;
          setSongTitle("");
          setLastWrite(null);
          setWrittenLyrics(null);
          setMusicInstrumental(!!meta.instrumental_only);
          if (seconds) setDuration(seconds);
          const lyrics = (meta.lyrics || planned.lyrics || "").trim();
          setMusicLyrics(lyrics === "[Instrumental]" ? "" : lyrics);
          if (meta.backend === "ace_step_1.5_turbo" && meta.direct) {
            setMusicModel("ace-step-1.5");
            setMusicArrange(false);
            // The filed values are the ones already sent; polishing again would change them.
            setMusicPolish(false);
            setPolished(null);
            setMusicExtra(meta.style_prompt || planned.caption || "");
            setArrangement(null);
            setDirectFields({
              bpm: planned.bpm ?? null,
              keyscale: planned.keyscale || "",
              timesignature: planned.timesignature || "",
              vocal_language: planned.vocal_language || "",
              seed: meta.seed != null ? String(meta.seed) : "",
              sketch: !!meta.audio_sketch,
            });
            setFieldOwner(Object.fromEntries(
              ["bpm", "keyscale", "timesignature", "vocal_language", "seed", "sketch", "duration_s"].map((k) => [k, "you"]),
            ));
          } else if (meta.backend === "ace_step_1.5_turbo") {
            setMusicModel("ace-step-1.5");
            setMusicArrange(true);
            setMusicExtra(planned.caption || meta.style_prompt || "");
            setArrangement({ ...planned, caption: planned.caption || meta.style_prompt || "" });
          } else {
            setMusicModel(meta.source === "music_generation" ? (meta.model || MUSIC3_ID) : "ace-step");
            // A MiniMax song's length was its limit.
            if (meta.source === "music_generation" && seconds) setMusic3Limit(seconds);
            setMusicExtra(meta.style_prompt || meta.caption || "");
            // The filed prompt is the one already polished and sent.
            setMusicPolish(false);
            setArrangement(null);
          }
        }
        setResult(null);
        setError(null);
        showMessage(t("audio.page.retryLoaded"), "success");
      })
      .catch((err) => setError(formatUiError(err.response?.data) || t("audio.page.retryFailed")));
  }, [searchParams, setSearchParams, showMessage, t]);

  // Pull library of existing reference clips. Refreshes after every successful
  // upload/delete so the picker stays current.
  const refreshVoiceClips = useCallback(() => {
    axios.get(`${API_BASE}/audio-foundry/voice-clips`)
      .then((res) => {
        setVoiceClipLibrary(res.data?.clips || []);
        if (res.data?.consent_statement) setConsentStatement(res.data.consent_statement);
      })
      .catch(() => { /* plugin offline; leave library empty */ });
  }, []);
  useEffect(() => { refreshVoiceClips(); }, [refreshVoiceClips]);

  const handleClipUpload = (file) => {
    if (!file) return;
    setConsentRequest({ file });
  };

  const handlePickClip = (clip) => {
    if (!clip) return;
    if (clip.consented) {
      setReferenceClip(clip);
    } else {
      setConsentRequest({ clip });
    }
  };

  const handleConsentConfirmed = async () => {
    const request = consentRequest;
    if (!request) return;
    setUploadingClip(true);
    setError(null);
    try {
      if (request.file) {
        const fd = new FormData();
        fd.append("file", request.file);
        fd.append("name", request.file.name);
        fd.append("source", "imported");
        fd.append("consent_confirmed", "true");
        const res = await axios.post(
          `${API_BASE}/audio-foundry/voice-clips/upload`,
          fd,
          { headers: { "Content-Type": "multipart/form-data" } },
        );
        if (!res.data?.consented) {
          throw new Error(t("audio.page.consentNotSaved"));
        }
        setReferenceClip(res.data);
      } else {
        await confirmVoiceClipConsent(request.clip);
        setReferenceClip({ ...request.clip, consented: true });
      }
      setConsentRequest(null);
      refreshVoiceClips();
    } catch (err) {
      console.error("Voice clip consent failed:", err);
      setError(formatUiError(err.response?.data?.error) || err.message || t("audio.page.importFailed"));
      setConsentRequest(null);
    } finally {
      setUploadingClip(false);
    }
  };

  // A voice recorded in the Studio arrives saved, with consent recorded, and
  // becomes the voice of this voiceover.
  const handleVoiceSaved = (saved) => {
    setReferenceClip(saved);
    refreshVoiceClips();
    showMessage(t("audio.myVoices.saved", { name: saved.display_name || saved.filename }), "success");
  };
  const unconsentedClips = voiceClipLibrary.filter((clip) => !clip.consented);

  // A clip whose consent was withdrawn, or that was deleted, stops being the
  // selected reference; picking a withdrawn clip again asks for consent.
  const handleClipRemoved = (clip) => {
    setReferenceClip((current) =>
      current && (current.filename || current.id) === (clip.filename || clip.id) ? null : current,
    );
  };

  // Pull the live voice catalog from the backend on mount. Falls back to the
  // hardcoded FALLBACK_VOICES if the backend does not answer. This way new
  // Kokoro voices appear without a frontend redeploy.
  useEffect(() => {
    let cancelled = false;
    axios.get(`${API_BASE}/audio-foundry/voices`)
      .then((res) => {
        if (cancelled) return;
        const languages = res.data?.chatterbox?.multilingual?.languages;
        if (Array.isArray(languages)) setChatterboxLanguages(languages);
        const groups = res.data?.kokoro?.groups;
        if (Array.isArray(groups) && groups.length > 0) {
          setVoiceGroups(groups);
          // A restored voice the catalog no longer lists gives way to the default.
          setVoiceId((current) => (
            current === DEFAULT_VOICE || groups.some((g) => (g.voices || []).some((v) => v.id === current))
              ? current
              : DEFAULT_VOICE
          ));
        }
      })
      .catch(() => {
        // Backend unreachable: quietly use FALLBACK_VOICES.
      });
    return () => { cancelled = true; };
  }, []);

  // Per-backend availability from /status — e.g. FX (Stable Audio Open)
  // requires a CUDA GPU and reports unavailable on machines without one.
  // Unknown (plugin offline / older plugin) leaves everything enabled.
  const [fxUnavailableReason, setFxUnavailableReason] = useState(null);
  const pluginRunning = !!pluginInfo.running;
  const pluginStarting = startRequested || pluginInfo.status === "starting";
  useEffect(() => {
    if (!pluginRunning) return undefined;
    let cancelled = false;
    axios.get(`${API_BASE}/audio-foundry/status`)
      .then((res) => {
        if (cancelled) return;
        const fx = res.data?.backends?.fx;
        if (fx && fx.available === false) {
          setFxUnavailableReason(
            fx.unavailable_reason || t("audio.page.fxUnavailable")
          );
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [pluginRunning]);

  // A "not running" refusal from Generate is cleared once the plugin is up.
  useEffect(() => {
    if (!pluginRunning) return;
    const stale = [t("audio.page.notRunning"), t("audio.page.startingAlert")];
    setError((prev) => (stale.includes(prev) ? null : prev));
  }, [pluginRunning, t]);

  const handleTabChange = (event, newValue) => {
    setActiveTab(newValue);
    setResult(null);
    setError(null);
  };

  // ----- Async job polling -------------------------------------------------
  // Large transcripts/songs run as a background job in the plugin (no more 504
  // on a held-open HTTP request). Submit returns 202 + job_id; we poll status.

  const stopPolling = () => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
  };

  // Stop polling if the user navigates away mid-job.
  useEffect(() => () => stopPolling(), []);

  // The plugin registers the file as a Document and returns `document_id`. The
  // browser plays it back via the Documents download route (which serves
  // WAV/MP3 inline). The raw filesystem `path` is for backend logs only — it's
  // never reachable from the browser.
  const finishWithResult = (data) => {
    const docId = data.document_id;
    if (!docId) {
      setError(
        data.registration_error ||
        t("audio.page.notRegistered")
      );
    } else {
      setResult({ ...data, full_url: `${API_BASE}/files/document/${docId}/download` });
      setTracksVersion((v) => v + 1);
    }
  };

  // A track from the Tracks card, shown in the Studio Monitor as if just made.
  const openTrack = (doc) => {
    const meta = doc.metadata || {};
    setError(null);
    setResult({
      document_id: doc.id,
      full_url: `${API_BASE}/files/document/${doc.id}/download`,
      duration_s: Number(meta.duration_s || meta.requested_duration_s || 0) || undefined,
      sample_rate: meta.sample_rate,
      path: doc.path || doc.filename,
      meta,
    });
  };

  // Adjust on a track takes the same road as Adjust & Retry on the Media page.
  const adjustTrack = (doc) => {
    const next = new URLSearchParams(searchParams);
    next.set("retry_doc", String(doc.id));
    setSearchParams(next, { replace: true });
  };

  const beginPolling = (id) => {
    stopPolling();
    setProgress({ current: 0, total: 0, status: "queued" });
    let failures = 0;
    pollRef.current = setInterval(async () => {
      try {
        const { data } = await axios.get(`${API_BASE}/audio-foundry/jobs/${id}`);
        failures = 0;
        setProgress({
          current: data.progress?.current ?? 0,
          total: data.progress?.total ?? 0,
          status: data.status,
        });
        if (data.status === "done") {
          stopPolling();
          finishWithResult(data.result || {});
          setProgress(null); setJobId(null); setLoading(false);
        } else if (data.status === "error") {
          stopPolling();
          setError(data.error || t("audio.page.jobFailed"));
          setProgress(null); setJobId(null); setLoading(false);
        } else if (data.status === "cancelled") {
          stopPolling();
          setProgress(null); setJobId(null); setLoading(false);
        }
      } catch (err) {
        // Job lost (plugin restarted) → stop and tell the user. Transient
        // network blips just retry on the next tick; a service that stays
        // unreachable for a minute is not coming back with this job.
        failures += 1;
        if (err.response?.status === 404 || failures >= 20) {
          stopPolling();
          setError(t("audio.page.jobLost"));
          setProgress(null); setJobId(null); setLoading(false);
        }
      }
    }, 3000);
  };

  // Jobs started elsewhere are read from the plugin's job list while the page is visible.
  useEffect(() => {
    let stopped = false;
    let timer = null;
    let followed = new Set();
    const readJobs = async () => {
      let jobs;
      try {
        const { data } = await axios.get(`${API_BASE}/audio-foundry/jobs`);
        jobs = Array.isArray(data?.jobs) ? data.jobs : [];
      } catch (_) {
        // The plugin is stopped or restarting: nothing to show, and no error for it.
        if (!stopped) setOtherJobs([]);
        return;
      }
      if (stopped) return;
      const byId = new Map(jobs.map((j) => [j.id, j]));
      const active = jobs.filter((j) => ACTIVE_JOB_STATUSES.includes(j.status) && j.id !== jobIdRef.current);
      const filed = [...followed].some((id) => !byId.has(id) || byId.get(id).status === "done");
      followed = new Set(active.map((j) => j.id));
      setOtherJobs(active);
      setCancellingJobs((ids) => ids.filter((id) => followed.has(id)));
      if (filed) setTracksVersion((v) => v + 1);
    };
    const follow = () => {
      if (document.visibilityState === "visible") {
        if (timer === null) { readJobs(); timer = setInterval(readJobs, 5000); }
      } else if (timer !== null) {
        clearInterval(timer); timer = null;
      }
    };
    follow();
    document.addEventListener("visibilitychange", follow);
    return () => {
      stopped = true;
      if (timer !== null) clearInterval(timer);
      document.removeEventListener("visibilitychange", follow);
    };
  }, []);

  const cancelOtherJob = async (id) => {
    setCancellingJobs((ids) => [...ids, id]);
    try {
      await axios.post(`${API_BASE}/audio-foundry/jobs/${encodeURIComponent(id)}/cancel`);
    } catch (_) {
      setCancellingJobs((ids) => ids.filter((x) => x !== id));
    }
  };

  const handleCancelJob = async () => {
    if (!jobId) return;
    try { await axios.post(`${API_BASE}/audio-foundry/jobs/${jobId}/cancel`); } catch (_) { /* best-effort cancel */ }
    // The poll loop will observe status === "cancelled" and reset.
  };

  const voiceLanguageRow = voiceGroups.find(
    (group) => group.language_installed === false && group.voices.some((v) => v.id === voiceId),
  )?.install?.id || null;
  const speaksWithChatterbox = voiceEngine(voiceBackend, voiceId, referenceClip) !== "kokoro";
  const multilingualInstalled = !!catalog.find((m) => m.id === CHATTERBOX_MTL)?.installed;
  const spokenLanguage = speaksWithChatterbox ? chatterboxLanguage : CHATTERBOX_ENGLISH;
  // The saved voice Audio Foundry speaks this language in when no voice is
  // picked here (My Voices → Default for a language).
  const languageDefault = speaksWithChatterbox && !referenceClip && voiceBackend !== "kokoro"
    ? languageDefaultOf(voiceClipLibrary, spokenLanguage)
    : undefined;
  // A pack's Manage-models row is refreshed after an Install; /voices is read once.
  const packInstalled = (pack) => catalog.find((m) => m.id === pack.id)?.installed ?? pack.installed !== false;
  const requiredPack = (lang) => (lang?.pack && lang.pack.required !== false ? lang.pack : null);
  const chatterboxPack = requiredPack(chatterboxLanguages.find((lang) => lang.code === spokenLanguage))?.id || null;
  const missingPack = multilingualInstalled
    ? chatterboxLanguages.map(requiredPack).find((pack) => pack && !packInstalled(pack)) || null
    : null;
  // Turbo speaks English only; another language goes to the Multilingual model.
  const speaksWithTurbo = speaksWithChatterbox && voiceTurbo && spokenLanguage === CHATTERBOX_ENGLISH;
  const turboInstalled = !!catalog.find((m) => m.id === CHATTERBOX_TURBO)?.installed;
  const emotionPreset = VOICE_EMOTION_PRESETS[voiceEmotion] || VOICE_EMOTION_PRESETS[DEFAULT_VOICE_EMOTION];
  const deliveryValue = (knob) => voiceDelivery[knob] ?? emotionPreset[knob];
  const scriptInfo = inspectVoiceScript(voiceText);
  const tabNeed = idsForTab(activeTab, voiceBackend, musicModel, voiceId, referenceClip, voiceLanguageRow, fxModel, spokenLanguage, chatterboxPack, speaksWithTurbo);
  const missingRows = missingCatalogRows(catalog, tabNeed.ids, tabNeed.any);
  const openModels = (modelId) => {
    setHighlightModelId(modelId || missingRows[0]?.id || null);
    setModelsModalOpen(true);
  };

  const generateAudio = async (type) => {
    if (!pluginRunning) {
      setError(t(pluginStarting ? "audio.page.startingAlert" : "audio.page.notRunning"));
      return;
    }
    if (missingRows.length) {
      setError(t("audio.page.notInstalled", { name: missingRows[0].name }));
      openModels(missingRows[0].id);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      let endpoint = "";
      let payload = {};

      if (type === "voice") {
        endpoint = "/generate/voice";
        payload = { text: voiceText, backend: voiceBackend };
        // A reference clip (Chatterbox) and a built-in voice (Kokoro) each
        // decide the voice, so at most one is sent. In auto either one picks
        // its engine and Audio Foundry reports an error rather than speak
        // with a different voice; with neither, auto uses Chatterbox's stock
        // voice (Kokoro's default when Chatterbox cannot run), as before.
        if (referenceClip && voiceBackend !== "kokoro") {
          payload.reference_clip_path = referenceClip.path;
        } else if (voiceBackend !== "chatterbox" && voiceId !== DEFAULT_VOICE) {
          payload.voice_id = voiceId;
        }
        // English is left unsaid, so it speaks with the English model as
        // before, unless English has a default voice, which the language picks.
        if (spokenLanguage !== CHATTERBOX_ENGLISH || languageDefault) payload.language = spokenLanguage;
        // Delivery is Chatterbox's: Kokoro reads the script's pauses and leaves the rest out.
        if (speaksWithChatterbox) {
          if (speaksWithTurbo) {
            payload.chatterbox_model = "turbo";
          } else {
            if (voiceEmotion !== DEFAULT_VOICE_EMOTION) payload.emotion = voiceEmotion;
            for (const knob of ["exaggeration", "cfg_weight"]) {
              if (voiceDelivery[knob] != null) payload[knob] = voiceDelivery[knob];
            }
          }
          if (voiceDelivery.temperature != null) payload.temperature = voiceDelivery.temperature;
          const seed = voiceSeed.trim();
          if (/^\d+$/.test(seed)) payload.seed = Number(seed);
        }
      } else if (type === "fx") {
        endpoint = "/generate/fx";
        payload = { prompt: fxPrompt, duration_s: fxDuration, model: fxModel };
      }

      const res = await axios.post(
        `${API_BASE}/audio-foundry${endpoint}`,
        { ...payload, async: true },
      );
      if (res.status === 202 && res.data?.job_id) {
        setJobId(res.data.job_id);
        beginPolling(res.data.job_id);
        return;  // keep `loading` true; polling clears it on terminal status
      }
      finishWithResult(res.data);  // inline (short text) — unchanged behavior
    } catch (err) {
      console.error("Audio generation failed:", err);
      const failure =
        formatUiError(err.response?.data?.detail || err.response?.data?.error) ||
        t("audio.page.generationFailed");
      setError(failure);
      // A license the person can confirm: the alert offers it and sends this request again.
      const ack = licenseAckFrom(err.response?.data);
      setLicenceAsk(ack ? { ack, forError: failure, retry: () => generateAudio(type) } : null);
      setLoading(false);
    } finally {
      // Inline + error paths set loading=false above / in catch; the async path
      // intentionally leaves it true until the poll loop resolves.
      if (!pollRef.current) setLoading(false);
    }
  };

  // The route serves audio inline, so opening it in a tab only played it.
  // A file that is gone or refused is said here instead of saving an error page.
  const handleDownload = async (url) => {
    try {
      await downloadUrl(url);
    } catch (err) {
      setError(t(err.status === 404 ? "audio.page.downloadMissing" : "audio.page.downloadFailed"));
      throw err;
    }
  };

  // ----- Music tab helpers -------------------------------------------------

  // Toggle a chip in/out of one of the three category arrays. Auto-clears any
  // existing preview because the preview is keyed to the inputs that produced
  // it — letting it linger past an input change would let the user generate
  // music that doesn't match the chips visible on screen.
  const toggleMusicChip = (category, value) => {
    chipsBeforeWand.current = null;
    setArrangement(null);
    const setter = {
      genre: setMusicGenres,
      mood: setMusicMoods,
      instrument: setMusicInstruments,
    }[category];
    if (!setter) return;
    setter((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]
    );
  };

  // A polish belongs to the text it was made from: when that changes, the values
  // the polisher set go back to blank. Values you set are kept.
  const clearPolish = () => {
    const mine = Object.keys(fieldOwner).filter((k) => fieldOwner[k] === "polisher");
    if (mine.length) {
      setDirectFields((prev) => {
        const next = { ...prev };
        mine.forEach((k) => { if (k in DIRECT_DEFAULTS) next[k] = DIRECT_DEFAULTS[k]; });
        return next;
      });
      if (mine.includes("duration_s")) setDuration(DEFAULT_SONG_SECONDS);
      setFieldOwner((prev) => Object.fromEntries(Object.entries(prev).filter(([, who]) => who !== "polisher")));
    }
    setPolished(null);
  };

  // Same auto-invalidate logic for the free-text box.
  const handleMusicExtraChange = (value) => {
    setArrangement(null);
    clearPolish();
    setMusicExtra(value);
  };

  const handleMusicLyricsChange = (value) => {
    setArrangement(null);
    clearPolish();
    setMusicLyrics(value);
  };

  const handleMusicInstrumentalToggle = (value) => {
    setArrangement(null);
    clearPolish();
    setMusicInstrumental(value);
  };

  // The prompt wand on the v1 / Music 3 style box: the chips and the box's
  // text become tags in the box (music_prompt_rewriter), so the chips are
  // cleared, being in the tags now. Stepping back to the text they went with
  // puts them back.
  const musicWandRewrite = (prompts, opts) =>
    rewriteMusicPrompts(
      [composeMusicIntent(musicGenres, musicMoods, musicInstruments, prompts[0] || "")],
      { instrumental, ...opts },
    );

  const handleMusicWandChange = (next) => {
    const kept = chipsBeforeWand.current;
    if (kept && next === kept.text) {
      setMusicGenres(kept.genres);
      setMusicMoods(kept.moods);
      setMusicInstruments(kept.instruments);
      chipsBeforeWand.current = null;
    } else if (musicGenres.length || musicMoods.length || musicInstruments.length) {
      chipsBeforeWand.current = { text: musicExtra, genres: musicGenres, moods: musicMoods, instruments: musicInstruments };
      setMusicGenres([]);
      setMusicMoods([]);
      setMusicInstruments([]);
    }
    handleMusicExtraChange(next);
  };

  const isAce15 = musicModel === "ace-step-1.5";
  const direct = isAce15 && !musicArrange;
  const ace15Polish = direct && musicPolish;
  // What Direct sends as the style: the box as typed, or the sound the polisher
  // wrote for a style that names something or gives an instruction.
  const directStyle = (ace15Polish && polished?.caption?.trim()) || musicExtra.trim();

  // ACE-Step 1.5 polish: tempo, key, meter, language, length and the timing
  // sketch, and for a style that names something or asks for something, the
  // sound it means (`caption`). The words stay as typed. A value you set is
  // sent along and comes back unchanged.
  const polishSong = async () => {
    const style = musicExtra.trim();
    if (!style) {
      setError(t("audio.page.needSongDescription"));
      return;
    }
    const given = {};
    ["bpm", "keyscale", "timesignature", "vocal_language"].forEach((k) => {
      if (fieldOwner[k] === "you" && directFields[k]) given[k] = directFields[k];
    });
    if (fieldOwner.duration_s === "you") given.duration_s = duration;
    setMusicPolishing(true);
    setError(null);
    try {
      const { data } = await axios.post(`${API_BASE}/audio-foundry/polish-song`, {
        style,
        lyrics: instrumental ? "" : musicLyrics,
        instrumental,
        ...given,
      });
      const values = data.fields || {};
      const owners = {};
      const next = {};
      Object.entries(data.set_by || {}).forEach(([key, source]) => {
        if (source === "you") return;
        const field = key === "audio_sketch" ? "sketch" : key;
        owners[field] = "polisher";
        if (field !== "duration_s") next[field] = values[key];
      });
      setDirectFields((prev) => ({ ...prev, ...next }));
      if (owners.duration_s) setDuration(values.duration_s);
      setFieldOwner((prev) => ({ ...prev, ...owners }));
      setPolished({
        lyrics: data.lyrics || "",
        caption: data.caption || "",
        // The caption box stays while it is emptied and typed into again.
        captionOffered: !!data.caption,
        tagChanges: data.tag_changes || [],
        notes: data.notes || [],
        fallback: !!data.fallback,
      });
    } catch (err) {
      console.error("Song polish failed:", err);
      setError(formatUiError(err.response?.data?.error) || t("audio.page.polishSongFailed"));
    } finally {
      setMusicPolishing(false);
    }
  };

  const polishSummary = () => {
    const own = (k, text) => (fieldOwner[k] === "you" ? `${text} (${t("audio.music.polishedYours")})` : text);
    const parts = [];
    if (directFields.bpm) parts.push(own("bpm", `${directFields.bpm} bpm`));
    if (directFields.keyscale) parts.push(own("keyscale", directFields.keyscale));
    if (directFields.timesignature) parts.push(own("timesignature", meterLabel(directFields.timesignature)));
    if (!instrumental && languageLabel(directFields.vocal_language)) {
      parts.push(own("vocal_language", languageLabel(directFields.vocal_language)));
    }
    parts.push(own("duration_s", `${Math.floor(duration / 60)}:${String(duration % 60).padStart(2, "0")}`));
    if (!instrumental && directFields.sketch) parts.push(t("audio.music.sketchOn"));
    return parts.join(" · ");
  };
  // The interface language as the card names it ("pt-BR" is sung as "pt"), when it is
  // not English and the card offers it.
  const uiVocalLanguage = (() => {
    const code = (uiLanguage || "en").split("-")[0];
    return code !== "en" && vocalLanguages().some(([value]) => value === code) ? code : null;
  })();

  // Ask the 1.5 planner, already loaded with the turbo model, for a caption
  // and the tempo, key and meter. Nothing is rendered.
  const arrangeMusic = async () => {
    const query = composeAce15Query(musicGenres, musicMoods, musicInstruments, musicExtra);
    if (!query) {
      setError(t("audio.page.needSongDescription"));
      return;
    }
    setArranging(true);
    setError(null);
    try {
      // The planner lives in Audio Foundry: a press with the plugin stopped
      // starts it, then arranges. The banner's Start stays for a start that failed.
      if (!pluginRunning) {
        const problem = await startAudioFoundry();
        if (problem) {
          setError(t("audio.page.arrangeNotStarted", { error: problem }));
          return;
        }
      }
      // As in Polish: a length you have not set is the planner's to choose, so the
      // lyrics it writes fit the render; a length you set is sent and kept (#459).
      const res = await axios.post(`${API_BASE}/audio-foundry/plan-music`, {
        style_prompt: query,
        lyrics: instrumental ? "" : musicLyrics.trim(),
        instrumental_only: instrumental,
        ...(fieldOwner.duration_s === "you" ? { duration_s: duration } : {}),
        model: "ace-step-1.5",
        // A picked recipe's tempo, key and meter, sent as fields the planner keeps.
        ...(recipe ? recipePlanFields(recipe) : {}),
      });
      const next = res.data?.arrangement;
      if (!next?.caption) {
        setError(t("audio.page.noCaption"));
        return;
      }
      if (fieldOwner.duration_s !== "you" && next.duration_s) {
        setDuration(Math.round(next.duration_s));
      }
      setArrangement(next);
    } catch (err) {
      console.error("Music arrange failed:", err);
      // ACE-Step 1.5 is not installed: the reason, and Manage models open on its row.
      const needs = err.response?.data?.needs_install;
      if (needs) openModels(needs);
      const detail = err.response?.data?.detail;
      setError(
        (typeof detail === "string" && detail) ||
        formatUiError(err.response?.data?.error) ||
        t("audio.page.arrangeFailed")
      );
    } finally {
      setArranging(false);
    }
  };

  const updateArrangement = (patch) => {
    setArrangement((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const updateDirect = (patch) => {
    setDirectFields((prev) => ({ ...prev, ...patch }));
    setFieldOwner((prev) => ({ ...prev, ...Object.fromEntries(Object.keys(patch).map((k) => [k, "you"])) }));
  };

  // ----- Recipes, section tags and Write lyrics -------------------------------

  const recipeName = (r) => t(`audio.music.recipeNames.${r.id}`, { defaultValue: r.name });
  const recipeGroup = (group) => t(`audio.music.recipeGroups.${recipeGroupKey(group)}`, { defaultValue: group });
  const recipeFacts = (r) => {
    const parts = [];
    if (r.bpm) parts.push(`${r.bpm} bpm`);
    if (r.key) parts.push(r.key);
    if (r.meter) parts.push(meterLabel(r.meter));
    if (r.durationS) parts.push(`${Math.floor(r.durationS / 60)}:${String(r.durationS % 60).padStart(2, "0")}`);
    if (r.instrumental) parts.push(t("audio.music.recipeInstrumental"));
    return parts.join(" · ");
  };

  // A recipe fills the form as if the person had set each value: the polisher
  // keeps them (they are "you" in fieldOwner), and so does the planner.
  // Lyrics are filled only when the box is empty or still holds the outline
  // the previous recipe put there.
  const applyRecipe = (picked) => {
    setRecipe(picked);
    if (!picked) return;
    if (ace15Ready) {
      musicModelPicked.current = true;
      setMusicModel("ace-step-1.5");
    }
    chipsBeforeWand.current = null;
    setArrangement(null);
    clearPolish();
    setMusicExtra(picked.style || "");
    updateDirect({
      bpm: picked.bpm ? Number(picked.bpm) : null,
      keyscale: picked.key || "",
      timesignature: picked.meter ? String(picked.meter) : "",
    });
    const seconds = Math.round(Number(picked.durationS) || 0);
    if (seconds) {
      setDuration(Math.min(SONG_MAX_SECONDS, Math.max(SONG_MIN_SECONDS, seconds)));
      setFieldOwner((prev) => ({ ...prev, duration_s: "you" }));
    }
    setMusicInstrumental(!!picked.instrumental);
    if (!musicLyrics.trim() || musicLyrics === recipeSkeleton.current) {
      const outline = picked.instrumental ? "" : lyricSkeleton(picked.structure);
      setMusicLyrics(outline);
      recipeSkeleton.current = outline || null;
      setLastWrite(null);
      setWrittenLyrics(null);
    }
  };

  // Lyrics changed by hand (typing or a section tag): Undo would throw that away.
  const editLyrics = (value) => {
    setLastWrite(null);
    handleMusicLyricsChange(value);
  };

  // Voice script markup from the toolbar, at the caret or around the selection.
  const editVoiceScript = (edit) => {
    const box = voiceScriptInput.current;
    const start = box && typeof box.selectionStart === "number" ? box.selectionStart : null;
    const end = box && typeof box.selectionEnd === "number" ? box.selectionEnd : start;
    const { text, selectionStart, selectionEnd } = edit(voiceText, start, end);
    setVoiceText(text);
    requestAnimationFrame(() => {
      const el = voiceScriptInput.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(selectionStart, selectionEnd);
    });
  };
  const insertVoiceTag = (tag) => editVoiceScript((text, start, end) => insertPointTag(text, start, end, tag));
  const wrapVoiceEmotion = (emotion) => editVoiceScript((text, start, end) => wrapSelectionWithTag(text, start, end, emotion));
  const pickVoiceEmotion = (emotion) => {
    setVoiceEmotion(emotion);
    // A preset sets every knob; sliders moved for the last one would hide it.
    setVoiceDelivery({});
  };
  const setDeliveryKnob = (knob, value) => setVoiceDelivery((prev) => ({ ...prev, [knob]: value }));

  const insertSectionTag = (section) => {
    const tag = section === "Verse" ? nextVerseTag(musicLyrics) : `[${section}]`;
    const box = lyricsInput.current;
    const caret = box && typeof box.selectionStart === "number" ? box.selectionStart : null;
    const { text, caret: next } = withSectionTag(musicLyrics, caret, tag);
    editLyrics(text);
    requestAnimationFrame(() => {
      const el = lyricsInput.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(next, next);
    });
  };

  // Empty, the outline a recipe left, or the last written lyrics unedited: write new ones.
  // Anything else is the person's own: finish it, keeping what is there.
  const lyricsAreFresh = !musicLyrics.trim()
    || musicLyrics === recipeSkeleton.current
    || musicLyrics === writtenLyrics;
  const writeLabel = writing
    ? t("audio.music.writing")
    : !lyricsAreFresh
      ? t("audio.music.finishLyrics")
      : musicLyrics.trim() && musicLyrics === writtenLyrics
        ? t("audio.music.writeAgain")
        : t("audio.music.writeLyrics");

  const writeLyrics = async () => {
    const description = composeAce15Query(musicGenres, musicMoods, musicInstruments, musicExtra);
    if (!description) {
      setError(t("audio.music.writeNeedsDescription"));
      return;
    }
    const before = musicLyrics;
    const mode = lyricsAreFresh ? "write" : "rewrite";
    const card = direct ? directFields : (arrangement || directFields);
    const language = card?.vocal_language && card.vocal_language !== "unknown" ? card.vocal_language : "";
    setWriting(true);
    setError(null);
    try {
      const data = await writeSong({
        description,
        style: musicExtra.trim(),
        lyrics: mode === "rewrite" ? before : "",
        mode,
        structure: recipe?.structure || [],
        instrumental: musicInstrumental,
        language,
        seed: null,
      });
      const words = String(data?.lyrics || "").trim();
      if (data?.fallback && !words) {
        // The backend answers 200 with `reason` when the local chat model is not there.
        setError(t("audio.music.writeChatModelDown"));
        return;
      }
      if (!words) {
        setError(t("audio.music.writeEmpty"));
        return;
      }
      const style = String(data.style || "").trim();
      const fillStyle = !musicExtra.trim() && style;
      const notes = Array.isArray(data.notes) ? data.notes.filter((n) => typeof n === "string" && n) : [];
      const note = !data.fallback ? "" : (typeof data.fallback === "string" ? data.fallback : (data.reason || notes.join(" ")));
      handleMusicLyricsChange(words);
      if (fillStyle) handleMusicExtraChange(style);
      if (data.title) setSongTitle(String(data.title));
      setLastWrite({
        mode,
        lyrics: before,
        style: musicExtra,
        styleFilled: fillStyle ? style : null,
        title: songTitle,
        skeleton: recipeSkeleton.current,
        fallback: !!data.fallback,
        note,
      });
      setWrittenLyrics(words);
      recipeSkeleton.current = null;
    } catch (err) {
      console.error("Writing lyrics failed:", err);
      const detail = err.response?.data?.detail;
      setError(
        (typeof detail === "string" && detail) ||
        formatUiError(err.response?.data?.error) ||
        t("audio.music.writeFailed")
      );
    } finally {
      setWriting(false);
    }
  };

  const undoWrite = () => {
    if (!lastWrite) return;
    handleMusicLyricsChange(lastWrite.lyrics);
    // The style goes back only if Write filled it and it has not been edited since.
    if (lastWrite.styleFilled && musicExtra === lastWrite.styleFilled) handleMusicExtraChange(lastWrite.style);
    setSongTitle(lastWrite.title);
    recipeSkeleton.current = lastWrite.skeleton;
    setLastWrite(null);
    setWrittenLyrics(null);
  };

  // Final generation: send {style_prompt, duration_s, instrumental_only} to
  // /generate/music. v1 and Music 3 send the chips and the style box as they read.
  // ACE-Step 1.5 sends the edited arrangement and does not plan a second time.
  // Direct sends the description box as typed; the chips are hidden in that mode.
  // The song request as the form stands, or null after saying what is
  // missing. `forLater` is a scheduled song: Audio Foundry need not be running
  // yet, it only has to be when the job starts.
  const musicPayload = ({ forLater = false } = {}) => {
    const intent = direct
      ? directStyle
      : isAce15
        ? composeAce15Query(musicGenres, musicMoods, musicInstruments, musicExtra)
        : composeMusicIntent(musicGenres, musicMoods, musicInstruments, musicExtra);
    if (!intent && !(arrangement && !direct)) {
      setError(t("audio.page.needMusicInput"));
      return null;
    }
    if (isAce15 && !direct && !arrangement?.caption?.trim()) {
      setError(t("audio.page.arrangeFirst"));
      return null;
    }
    // Polish reads the style and sets the tempo before anything is sent,
    // a scheduled song included.
    if (ace15Polish && !polished) {
      setError(t("audio.page.polishFirst"));
      return null;
    }

    let stylePrompt = intent;
    if (isAce15 && !direct) {
      stylePrompt = arrangement.caption.trim();
    }

    if (!forLater && musicModel !== "minimax-music3-int8" && !pluginRunning) {
      setError(t(pluginStarting ? "audio.page.startingAlert" : "audio.page.notRunning"));
      return null;
    }
    if (missingRows.length) {
      setError(t("audio.page.notInstalled", { name: missingRows[0].name }));
      openModels(missingRows[0].id);
      return null;
    }
    const card = direct ? directFields : arrangement;
    if (isAce15 && card?.bpm) {
      const bpm = Number(card.bpm);
      if (!Number.isInteger(bpm) || bpm < 30 || bpm > 300) {
        setError(t("audio.page.badTempo"));
        return null;
      }
    }
    if (direct && directFields.seed !== "" && Number(directFields.seed) > MAX_SEED) {
      setError(t("audio.page.badSeed"));
      return null;
    }

    const payload = {
      style_prompt: stylePrompt,
      duration_s: musicModel === MUSIC3_ID ? music3Seconds : duration,
      instrumental_only: instrumental,
      // MiniMax writes FLAC whatever is asked; ACE-Step writes the choice.
      ...(musicModel !== MUSIC3_ID && musicFormat === "mp3" ? { output_format: "mp3" } : {}),
    };
    if (isAce15) {
      payload.model = "ace-step-1.5";
      if (direct) {
        payload.direct = true;
        if (directFields.sketch && !instrumental) payload.audio_sketch = true;
        if (directFields.seed !== "") payload.seed = Number(directFields.seed);
      } else {
        payload.arrangement_accepted = true;
      }
      const words = (direct ? (polished ? polished.lyrics : musicLyrics) : arrangement.lyrics) || "";
      if (!instrumental && words.trim()) payload.lyrics = words.trim();
      const bpm = Number(card.bpm);
      if (bpm) payload.bpm = bpm;
      if (card.keyscale) payload.keyscale = card.keyscale;
      if (card.timesignature) payload.timesignature = card.timesignature;
      if (card.vocal_language && card.vocal_language !== "unknown") {
        payload.vocal_language = card.vocal_language;
      }
    } else {
      if (!instrumental && musicLyrics.trim()) payload.lyrics = musicLyrics.trim();
      payload.model = musicModel;
    }
    // The library names the song after it; without one, after its first sung line.
    if (songTitle.trim()) payload.title = songTitle.trim().slice(0, 200);
    // A song made from a polisher's caption is named for what was asked.
    else if (direct && directStyle !== musicExtra.trim()) payload.title = musicExtra.trim().slice(0, 200);
    return payload;
  };

  // What "Cover my recording" starts from (issue #550): the style and lyrics the
  // Music tab would send now. The cover runs on ACE-Step 1.5, so its query form.
  const coverFields = () => {
    const style = direct
      ? directStyle
      : (arrangement?.caption?.trim() || composeAce15Query(musicGenres, musicMoods, musicInstruments, musicExtra));
    const words = direct ? (polished ? polished.lyrics : musicLyrics) : (arrangement?.lyrics || musicLyrics);
    return { style, lyrics: musicInstrumental ? "" : (words || "") };
  };

  const scheduledSong = () => {
    const payload = musicPayload({ forLater: true });
    if (!payload) return null;
    setError(null);
    return {
      type: "music",
      name: t("audio.music.scheduledName", { style: (payload.title || String(payload.style_prompt || "")).slice(0, 80) }),
      request: payload,
    };
  };

  const generateMusic = async () => {
    const payload = musicPayload();
    if (!payload) return;
    setLoading(true);
    setError(null);
    try {
      const res = await axios.post(
        `${API_BASE}/audio-foundry/generate/music`,
        { ...payload, async: true },
      );
      if (res.status === 202 && res.data?.job_id) {
        setJobId(res.data.job_id);
        beginPolling(res.data.job_id);
        return;  // keep `loading` true; polling clears it on terminal status
      }
      finishWithResult(res.data);  // inline (short song) — unchanged behavior
    } catch (err) {
      // A ComfyUI music model on a machine without ComfyUI: install it here, then send this request again.
      if (offerComfyInstall(err, generateMusic)) {
        setLoading(false);
        return;
      }
      console.error("Music generation failed:", err);
      // `detail` can be a validation list; an object here would crash the alert.
      setError(
        formatUiError(err.response?.data?.detail || err.response?.data?.error) ||
        t("audio.page.generationFailed"),
      );
      setLoading(false);
    } finally {
      if (!pollRef.current) setLoading(false);
    }
  };

  const getTabColor = () => {
    if (activeTab === 0) return "#9c27b0"; // Voice: Purple
    if (activeTab === 1) return "#2196f3"; // Music: Blue
    return "#ff9800"; // FX: Orange
  };

  const ace15Fields = (values, update) => (
    <>
      <Stack direction="row" spacing={1}>
        <TextField
          label={t("audio.music.bpm")}
          size="small"
          type="number"
          value={values.bpm ?? ""}
          onChange={(e) => update({ bpm: e.target.value === "" ? null : Number(e.target.value) })}
          sx={{ width: 100 }}
          slotProps={{
            htmlInput: { min: 30, max: 300 }
          }}
        />
        <TextField
          label={t("audio.music.key")}
          size="small"
          value={values.keyscale || ""}
          onChange={(e) => update({ keyscale: e.target.value })}
          placeholder="A minor"
          sx={{ flex: 1 }}
        />
      </Stack>
      <Stack direction="row" spacing={1}>
        <TextField
          select
          label={t("audio.music.meter")}
          size="small"
          value={values.timesignature || ""}
          onChange={(e) => update({ timesignature: e.target.value })}
          sx={{ flex: 1 }}
          slotProps={{
            select: { native: true },
            inputLabel: { shrink: true }
          }}>
          <option value="">{t("audio.languages.auto")}</option>
          {METERS.map((m) => (
            <option key={m.value} value={m.value}>{m.label}</option>
          ))}
        </TextField>
        <TextField
          select
          label={t("audio.music.language")}
          size="small"
          value={values.vocal_language && values.vocal_language !== "unknown" ? values.vocal_language : ""}
          onChange={(e) => update({ vocal_language: e.target.value })}
          sx={{ flex: 1 }}
          slotProps={{
            select: { native: true },
            inputLabel: { shrink: true }
          }}>
          {vocalLanguages().map(([code, label]) => (
            <option key={code || "auto"} value={code}>{label}</option>
          ))}
          {values.vocal_language
            && values.vocal_language !== "unknown"
            && !vocalLanguages().some(([code]) => code === values.vocal_language) && (
            <option value={values.vocal_language}>{values.vocal_language}</option>
          )}
        </TextField>
      </Stack>
    </>
  );

  const installedCount = catalog.filter((m) => m.installed).length;
  // A language add-on that is not installed is not a missing model: the tile
  // stays "ready" on an install that speaks the built-in languages.
  const missingCount = catalog.filter((m) => !m.installed && !m.language_pack).length;

  const startButton = (
    <Button
      color="inherit"
      size="small"
      startIcon={pluginStarting ? <CircularProgress size={14} color="inherit" /> : <PlayIcon />}
      disabled={pluginStarting}
      onClick={startAudioFoundry}
    >
      {t("audio.page.start")}
    </Button>
  );

  // The two panels were framed boxes on the old page; in a card frame they are plain sections.
  const cardBodySx = {
    p: 0.5,
    "& > .MuiPaper-root": { boxShadow: "none", border: "none", backgroundColor: "transparent", backgroundImage: "none" },
  };

  return (
    <PageLayout
      title={t("audio.page.title")}
      subtitle={t("audio.page.subtitle")}
      actions={
        <>
          <ActionButton onClick={clearText} disabled={loading} tooltip={t("audio.page.clearTextHelp")}>
            {t("audio.page.clearText")}
          </ActionButton>
          <ActionButton onClick={() => openModels()}>{t("audio.page.manageModels")}</ActionButton>
        </>
      }
    >
      <ResetSettingsButton onReset={resetSettings} disabled={loading} />
      <PagePrimaryAction>
        {activeTab === 0 && (
          <Button
            variant="contained"
            size="small"
            startIcon={loading ? <CircularProgress size={20} color="inherit" /> : <MagicIcon />}
            disabled={loading || !voiceText}
            onClick={() => generateAudio("voice")}
            sx={{ backgroundColor: "#9c27b0", "&:hover": { backgroundColor: "#7b1fa2" } }}
          >
            {loading ? t("audio.voice.synthesizing") : t("audio.voice.generate")}
          </Button>
        )}
        {/* Music 1.5: the planner arranges, or the polisher sets values, before compose; v1 and Music 3 compose from the style box as it reads. */}
        {activeTab === 1 && (
          isAce15 && !direct && !arrangement ? (
            <Button
              variant="contained"
              size="small"
              startIcon={arranging ? <CircularProgress size={20} color="inherit" /> : <MagicIcon />}
              disabled={arranging || loading}
              onClick={arrangeMusic}
              sx={{ backgroundColor: "#2196f3", "&:hover": { backgroundColor: "#1976d2" } }}
            >
              {arranging ? t("audio.music.arranging") : t("audio.music.arrange")}
            </Button>
          ) : ace15Polish && !polished ? (
            <Button
              variant="contained"
              size="small"
              startIcon={musicPolishing ? <CircularProgress size={20} color="inherit" /> : <MagicIcon />}
              disabled={musicPolishing || loading || !musicExtra.trim()}
              onClick={polishSong}
              sx={{ backgroundColor: "#2196f3", "&:hover": { backgroundColor: "#1976d2" } }}
            >
              {musicPolishing ? t("audio.music.polishing") : t("audio.music.polishPreview")}
            </Button>
          ) : (
            <Button
              variant="contained"
              size="small"
              startIcon={loading ? <CircularProgress size={20} color="inherit" /> : <MusicIcon />}
              disabled={
                loading ||
                (direct
                  ? !musicExtra.trim()
                  : isAce15
                    ? !arrangement?.caption?.trim()
                    : !composeMusicIntent(musicGenres, musicMoods, musicInstruments, musicExtra))
              }
              onClick={generateMusic}
              sx={{ backgroundColor: "#2196f3", "&:hover": { backgroundColor: "#1976d2" } }}
            >
              {loading ? t("audio.music.composing") : t("audio.music.compose")}
            </Button>
          )
        )}
        {activeTab === 2 && (
          <Button
            variant="contained"
            size="small"
            startIcon={loading ? <CircularProgress size={20} color="inherit" /> : <FxIcon />}
            disabled={loading || !fxPrompt || !!fxUnavailableReason}
            onClick={() => generateAudio("fx")}
            sx={{ backgroundColor: "#ff9800", "&:hover": { backgroundColor: "#e68a00" } }}
          >
            {loading ? t("audio.fx.generating") : t("audio.fx.generate")}
          </Button>
        )}
      </PagePrimaryAction>
      <Box>
        <DashboardStrip>
          <DashboardTile
            label={t("audio.page.plugin")}
            value={pluginRunning ? t("audio.page.running") : (pluginInfo.status || t("audio.page.stopped"))}
            sub={pluginRunning || pluginStarting ? "Audio Foundry" : t("audio.page.startBelow")}
            tone={pluginRunning ? "ok" : "error"}
            onClick={() => openModels()}
          />
          <DashboardTile
            label={t("audio.page.weights")}
            value={catalog.length ? t("audio.page.installedCount", { count: installedCount }) : t("audio.page.checking")}
            sub={missingCount ? t("audio.page.missingCount", { count: missingCount }) : (catalog.length ? t("audio.page.ready") : "")}
            tone={missingCount ? "warn" : catalog.length ? "ok" : "off"}
            onClick={() => openModels()}
          />
        </DashboardStrip>

        {!pluginRunning && (
          <Alert
            severity={pluginStarting ? "info" : "warning"}
            sx={{ mt: 2, mb: 1 }}
            action={
              <Stack direction="row" spacing={1}>
                {startButton}
                <Button color="inherit" size="small" startIcon={<SettingsIcon />} onClick={() => openModels()}>
                  {t("audio.page.manageModels")}
                </Button>
              </Stack>
            }
          >
            {pluginStarting ? t("audio.page.startingAlert") : t("audio.page.notRunningAlert")}
          </Alert>
        )}

        {pluginRunning && missingRows.length > 0 && (
          <Alert
            severity="warning"
            sx={{ mt: 2, mb: 1 }}
            action={
              <Button
                color="inherit"
                size="small"
                startIcon={<SettingsIcon />}
                onClick={() => openModels(missingRows[0].id)}
              >
                {t("audio.page.downloadModel", { name: missingRows[0].name })}
              </Button>
            }
          >
            <Trans
              i18nKey="audio.page.notInstalledAlert"
              values={{ name: missingRows[0].name }}
              components={{ bold: <strong /> }}
            />
          </Alert>
        )}

        {/* Three cards on the shared board: what to make, what was just made, and what was made before. */}
        <Box sx={{ mt: 0.5 }}>
          <CardWorkspace
            boardKey="audio-studio"
            version={2}
            cards={[
              {
                id: "create",
                title: t("audio.page.createCard"),
                layout: { x: 0, y: 0, w: 75, h: 86 },
                body: (
                  <Box sx={cardBodySx}>
            <Paper elevation={4} sx={{ borderRadius: 3, overflow: "hidden", border: "1px solid rgba(255,255,255,0.05)" }}>
              <Tabs
                value={activeTab}
                onChange={handleTabChange}
                variant="fullWidth"
                sx={{ 
                  borderBottom: 1, 
                  borderColor: "divider",
                  "& .MuiTabs-indicator": { backgroundColor: getTabColor() }
                }}
              >
                <Tab icon={<VoiceIcon />} label={t("audio.page.voiceTab")} sx={{ "&.Mui-selected": { color: "#9c27b0" } }} />
                <Tab icon={<MusicIcon />} label={t("audio.page.musicTab")} sx={{ "&.Mui-selected": { color: "#2196f3" } }} />
                <Tab icon={<FxIcon />} label={t("audio.page.fxTab")} sx={{ "&.Mui-selected": { color: "#ff9800" } }} />
              </Tabs>

              <Box sx={{ p: 4, minHeight: 450 }}>
                {activeTab === 0 && (
                  <Stack spacing={3}>
                    <Typography variant="h6" sx={{ fontWeight: "bold" }}>{t("audio.voice.title")}</Typography>
                    <Box>
                      <TextField
                        multiline
                        minRows={8}
                        maxRows={20}
                        fullWidth
                        variant="filled"
                        placeholder={t("audio.voice.scriptPlaceholder")}
                        value={voiceText}
                        inputRef={voiceScriptInput}
                        onChange={(e) => setVoiceText(e.target.value)}
                        sx={{ "& .MuiFilledInput-root": { borderRadius: 2 } }}
                      />
                      {scriptInfo.spokenChars > 0 && (
                        <Typography variant="caption" sx={{ display: "block", color: "text.secondary", mt: 0.5, textAlign: "right" }}>
                          {scriptInfo.pauseSeconds > 0
                            ? t("audio.voice.scriptCountPauses", { chars: scriptInfo.spokenChars, seconds: scriptInfo.pauseSeconds })
                            : t("audio.voice.scriptCount", { chars: scriptInfo.spokenChars })}
                        </Typography>
                      )}
                    </Box>
                    <VoiceMarkupToolbar
                      emotionsUsed={speaksWithChatterbox && !speaksWithTurbo}
                      reactionsUsed={speaksWithTurbo}
                      onInsertPoint={insertVoiceTag}
                      onWrapEmotion={wrapVoiceEmotion}
                      onOpenGuide={() => setMarkupGuideOpen(true)}
                    />
                    <VoiceMarkupLegendDialog
                      open={markupGuideOpen}
                      onClose={() => setMarkupGuideOpen(false)}
                      onInsertExample={setVoiceText}
                    />
                    <Stack direction="row" spacing={1}>
                      {["auto", "chatterbox", "kokoro"].map((b) => (
                        <Chip
                          key={b}
                          label={b.toUpperCase()}
                          clickable
                          sx={{
                            fontWeight: "bold",
                            backgroundColor: voiceBackend === b ? "#9c27b0" : "rgba(255,255,255,0.05)",
                            color: "white",
                            "&:hover": { backgroundColor: "#7b1fa2" }
                          }}
                          onClick={() => setVoiceBackend(b)}
                        />
                      ))}
                    </Stack>
                    {voiceBackend !== "chatterbox" && !(voiceBackend === "auto" && referenceClip) && (
                      <FormControl variant="filled" fullWidth size="small">
                        <InputLabel>{t("audio.voice.voice")}</InputLabel>
                        <Select
                          value={voiceId}
                          onChange={(e) => setVoiceId(e.target.value)}
                          MenuProps={{ slotProps: { paper: { sx: { maxHeight: 360 } } } }}
                          sx={{ borderRadius: 2 }}
                        >
                          <MenuItem value={DEFAULT_VOICE}>
                            {voiceBackend === "auto"
                              ? t("audio.voice.automatic")
                              : t("audio.voice.defaultHeart")}
                          </MenuItem>
                          {voiceGroups.flatMap((group) => [
                            <ListSubheader key={group.label}>{group.label}</ListSubheader>,
                            ...group.voices.map((v) => (
                              <MenuItem key={v.id} value={v.id}>
                                {v.label} <Typography component="span" variant="caption" sx={{ ml: 1, opacity: 0.6 }}>{v.id}</Typography>
                                {group.language_installed === false && (
                                  <Typography component="span" variant="caption" sx={{ color: "warning.main", ml: "auto", pl: 2 }}>
                                    {t("audio.voice.installLanguageFirst", { language: group.language })}
                                  </Typography>
                                )}
                              </MenuItem>
                            )),
                          ])}
                        </Select>
                      </FormControl>
                    )}
                    {speaksWithChatterbox && chatterboxLanguages.length > 0 && (
                      <FormControl variant="filled" fullWidth size="small">
                        <InputLabel>{t("audio.voice.chatterboxLanguage")}</InputLabel>
                        <Select
                          value={chatterboxLanguage}
                          onChange={(e) => setChatterboxLanguage(e.target.value)}
                          MenuProps={{ slotProps: { paper: { sx: { maxHeight: 360 } } } }}
                          sx={{ borderRadius: 2 }}
                        >
                          {chatterboxLanguages.map((lang) => {
                            const needsInstall = lang.code !== CHATTERBOX_ENGLISH && !multilingualInstalled;
                            const needsPack = !needsInstall && !!requiredPack(lang) && !packInstalled(lang.pack);
                            return (
                              <MenuItem key={lang.code} value={lang.code} disabled={needsInstall || needsPack}>
                                {t(`audio.languages.${lang.code}`, { defaultValue: lang.label })}
                                {needsInstall && (
                                  <Typography component="span" variant="caption" sx={{ color: "warning.main", ml: "auto", pl: 2 }}>
                                    {t("audio.voice.installMultilingualFirst")}
                                  </Typography>
                                )}
                                {needsPack && (
                                  <Typography component="span" variant="caption" sx={{ color: "warning.main", ml: "auto", pl: 2, whiteSpace: "normal", textAlign: "right", maxWidth: "65%" }}>
                                    {t("audio.voice.installPackFirst", { name: lang.pack.name, adds: lang.pack.adds })}
                                  </Typography>
                                )}
                                {!needsInstall && lang.preprocessor_installed === false && (
                                  <Typography component="span" variant="caption" sx={{ opacity: 0.6, ml: "auto", pl: 2 }}>
                                    {t("audio.voice.withoutPreprocessor", { what: lang.preprocessor })}
                                  </Typography>
                                )}
                              </MenuItem>
                            );
                          })}
                        </Select>
                        {languageDefault && (
                          <Typography variant="caption" sx={{ color: "text.secondary", mt: 0.5 }}>
                            {t("audio.voice.speaksInLanguageDefault", { name: languageDefault.display_name || languageDefault.filename })}
                          </Typography>
                        )}
                        {!multilingualInstalled && (
                          <Button size="small" onClick={() => openModels(CHATTERBOX_MTL)} sx={{ alignSelf: "flex-start", mt: 0.5 }}>
                            {t("audio.voice.moreLanguages")}
                          </Button>
                        )}
                        {missingPack && (
                          <Button size="small" onClick={() => openModels(missingPack.id)} sx={{ alignSelf: "flex-start", mt: 0.5 }}>
                            {t("audio.voice.languagePacks")}
                          </Button>
                        )}
                      </FormControl>
                    )}
                    {speaksWithChatterbox && (
                      <Stack spacing={1.5}>
                        {spokenLanguage === CHATTERBOX_ENGLISH && (
                          <Box>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary", mb: 0.5 }}>
                              {t("audio.voice.chatterboxModel")}
                            </Typography>
                            <Stack direction="row" spacing={1}>
                              {[false, true].map((turbo) => (
                                <Tooltip key={String(turbo)} title={t(turbo ? "audio.voice.modelTurboHelp" : "audio.voice.modelStandardHelp")}>
                                  <Chip
                                    label={t(turbo ? "audio.voice.modelTurbo" : "audio.voice.modelStandard")}
                                    clickable
                                    onClick={() => setVoiceTurbo(turbo)}
                                    sx={{
                                      fontWeight: "bold",
                                      backgroundColor: voiceTurbo === turbo ? "#9c27b0" : "rgba(255,255,255,0.05)",
                                      color: "white",
                                      "&:hover": { backgroundColor: "#7b1fa2" },
                                    }}
                                  />
                                </Tooltip>
                              ))}
                            </Stack>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary", mt: 0.5 }}>
                              {t(voiceTurbo ? "audio.voice.modelTurboHelp" : "audio.voice.modelStandardHelp")}
                            </Typography>
                            {voiceTurbo && !turboInstalled && (
                              <Button size="small" onClick={() => openModels(CHATTERBOX_TURBO)} sx={{ mt: 0.5 }}>
                                {t("audio.voice.installTurbo")}
                              </Button>
                            )}
                          </Box>
                        )}
                        {!speaksWithTurbo && (
                          <FormControl variant="filled" fullWidth size="small">
                            <InputLabel>{t("audio.voice.emotion")}</InputLabel>
                            <Select
                              value={voiceEmotion}
                              onChange={(e) => pickVoiceEmotion(e.target.value)}
                              MenuProps={{ slotProps: { paper: { sx: { maxHeight: 360 } } } }}
                              sx={{ borderRadius: 2 }}
                            >
                              {VOICE_EMOTION_ORDER.map((key) => (
                                <MenuItem key={key} value={key}>
                                  {t(`audio.voiceMarkup.emotion.${key}`)}
                                  <Typography component="span" variant="caption" sx={{ opacity: 0.6, ml: "auto", pl: 2 }}>
                                    {t(`audio.voiceMarkup.feel.${key}`)}
                                  </Typography>
                                </MenuItem>
                              ))}
                            </Select>
                          </FormControl>
                        )}
                        <Box>
                          <Button
                            size="small"
                            onClick={() => setDeliveryOpen((open) => !open)}
                            endIcon={<ExpandMoreIcon sx={{ transform: deliveryOpen ? "rotate(180deg)" : "none", transition: "transform 0.2s" }} />}
                            sx={{ textTransform: "none", px: 0 }}
                          >
                            {t("audio.voice.fineTune")}
                          </Button>
                          <Collapse in={deliveryOpen}>
                            <Paper variant="outlined" sx={{ p: 2, mt: 1, borderRadius: 2 }}>
                              <Stack spacing={1.5}>
                                {!speaksWithTurbo && (
                                  <Box>
                                    <Typography variant="caption" sx={{ fontWeight: "bold" }}>
                                      {t("audio.voice.intensity", { value: deliveryValue("exaggeration").toFixed(2) })}
                                    </Typography>
                                    <Slider
                                      value={deliveryValue("exaggeration")}
                                      min={0}
                                      max={2}
                                      step={0.05}
                                      onChange={(e, v) => setDeliveryKnob("exaggeration", v)}
                                      sx={{ color: "#9c27b0" }}
                                    />
                                    <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                                      {t("audio.voice.intensityHelp")}
                                    </Typography>
                                  </Box>
                                )}
                                {!speaksWithTurbo && (
                                  <Box>
                                    <Typography variant="caption" sx={{ fontWeight: "bold" }}>
                                      {t("audio.voice.pace", { value: deliveryValue("cfg_weight").toFixed(2) })}
                                    </Typography>
                                    <Slider
                                      value={deliveryValue("cfg_weight")}
                                      min={0}
                                      max={1}
                                      step={0.05}
                                      onChange={(e, v) => setDeliveryKnob("cfg_weight", v)}
                                      sx={{ color: "#9c27b0" }}
                                    />
                                    <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                                      {t("audio.voice.paceHelp")}
                                    </Typography>
                                  </Box>
                                )}
                                <Box>
                                  <Typography variant="caption" sx={{ fontWeight: "bold" }}>
                                    {t("audio.voice.variation", { value: deliveryValue("temperature").toFixed(2) })}
                                  </Typography>
                                  <Slider
                                    value={deliveryValue("temperature")}
                                    min={0.1}
                                    max={1.5}
                                    step={0.05}
                                    onChange={(e, v) => setDeliveryKnob("temperature", v)}
                                    sx={{ color: "#9c27b0" }}
                                  />
                                  <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                                    {t("audio.voice.variationHelp")}
                                  </Typography>
                                </Box>
                                <TextField
                                  label={t("audio.voice.seed")}
                                  value={voiceSeed}
                                  onChange={(e) => setVoiceSeed(e.target.value.replace(/\D/g, ""))}
                                  helperText={t("audio.voice.seedHelp")}
                                  size="small"
                                  variant="filled"
                                  slotProps={{ htmlInput: { inputMode: "numeric" } }}
                                />
                                {Object.keys(voiceDelivery).length > 0 && (
                                  <Button size="small" onClick={() => setVoiceDelivery({})} sx={{ alignSelf: "flex-start", textTransform: "none" }}>
                                    {t("audio.voice.resetDelivery", { emotion: t(`audio.voiceMarkup.emotion.${voiceEmotion}`) })}
                                  </Button>
                                )}
                              </Stack>
                            </Paper>
                          </Collapse>
                        </Box>
                      </Stack>
                    )}
                    {voiceBackend !== "kokoro" && (
                      <Stack spacing={1.5}>
                        <Typography variant="body2" sx={{ opacity: 0.85 }}>
                          {voiceBackend === "chatterbox"
                            ? t("audio.voice.referenceHintChatterbox")
                            : t("audio.voice.referenceHintAuto")}
                        </Typography>

                        {referenceClip ? (
                          <Card variant="outlined" sx={{ p: 1.5, borderRadius: 2 }}>
                            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                              <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                                <Typography variant="body2" noWrap sx={{ fontWeight: "bold" }}>
                                  {referenceClip.display_name || referenceClip.filename}
                                </Typography>
                                <audio
                                  controls
                                  src={voiceClipAudioUrl(referenceClip)}
                                  style={{ width: "100%", height: 32, marginTop: 4 }}
                                />
                              </Box>
                              <Button
                                size="small"
                                onClick={() => setReferenceClip(null)}
                                startIcon={<CloseIcon />}
                                sx={{ flexShrink: 0 }}
                              >
                                {t("audio.voice.clear")}
                              </Button>
                            </Stack>
                          </Card>
                        ) : null}

                        <MyVoices
                          clips={voiceClipLibrary}
                          selected={referenceClip}
                          statement={consentStatement}
                          importing={uploadingClip}
                          languages={chatterboxLanguages}
                          onUse={handlePickClip}
                          onImportFile={handleClipUpload}
                          onSaved={handleVoiceSaved}
                          onChanged={refreshVoiceClips}
                        />

                        {unconsentedClips.length > 0 && !referenceClip && (
                          <FormControl variant="filled" size="small" fullWidth>
                            <InputLabel>{t("audio.voice.pickUnconsented")}</InputLabel>
                            <Select
                              value=""
                              onChange={(e) => {
                                handlePickClip(unconsentedClips.find((x) => x.filename === e.target.value));
                              }}
                              MenuProps={{ slotProps: { paper: { sx: { maxHeight: 300 } } } }}
                              sx={{ borderRadius: 2 }}
                            >
                              {unconsentedClips.map((c) => (
                                <MenuItem key={c.filename} value={c.filename}>
                                  <Box sx={{ display: "flex", justifyContent: "space-between", width: "100%" }}>
                                    <span>{c.filename}</span>
                                    <Typography component="span" variant="caption" sx={{ opacity: 0.5, ml: 2 }}>
                                      {(c.size_bytes / 1024).toFixed(0)} KB
                                    </Typography>
                                  </Box>
                                </MenuItem>
                              ))}
                            </Select>
                          </FormControl>
                        )}

                        <VoiceClipManager
                          clips={voiceClipLibrary}
                          onChanged={refreshVoiceClips}
                          onRemoved={handleClipRemoved}
                        />
                      </Stack>
                    )}
                  </Stack>
                )}

                {activeTab === 1 && (
                  <Stack spacing={2.5}>
                    <Typography variant="h6" sx={{ fontWeight: "bold" }}>{t("audio.music.title")}</Typography>

                    {/* Recipes: a style, tempo, key, meter, length and lyric outline in one pick. */}
                    <Box>
                      <Autocomplete
                        size="small"
                        options={RECIPE_OPTIONS}
                        groupBy={(option) => recipeGroup(option.group)}
                        getOptionLabel={(option) => recipeName(option)}
                        isOptionEqualToValue={(option, value) => option.id === value.id}
                        value={recipe}
                        onChange={(event, picked) => applyRecipe(picked)}
                        renderOption={(props, option) => {
                          const { key, ...rest } = props;
                          return (
                            <li key={key} {...rest}>
                              <Box>
                                <Typography variant="body2">{recipeName(option)}</Typography>
                                <Typography variant="caption" sx={{ color: "text.secondary" }}>{recipeFacts(option)}</Typography>
                              </Box>
                            </li>
                          );
                        }}
                        renderInput={(params) => (
                          <TextField
                            {...params}
                            label={t("audio.music.recipeLabel")}
                            placeholder={t("audio.music.recipePlaceholder")}
                          />
                        )}
                        fullWidth
                      />
                      <Typography variant="caption" sx={{ display: "block", color: "text.secondary", mt: 0.5 }}>
                        {recipe ? recipeFacts(recipe) : t("audio.music.recipeHint")}
                      </Typography>
                      {recipe && !isAce15 && (
                        <Typography variant="caption" sx={{ display: "block", color: "warning.main" }}>
                          {t(ace15Ready ? "audio.music.recipeNeedsAce15Pick" : "audio.music.recipeNeedsAce15")}
                        </Typography>
                      )}
                    </Box>

                    <TextField
                      select
                      size="small"
                      label={t("audio.music.model")}
                      value={musicModel}
                      onChange={(e) => {
                        musicModelPicked.current = true;
                        setMusicModel(e.target.value);
                        setArrangement(null);
                        clearPolish();
                      }}
                      fullWidth
                      slotProps={{
                        select: { native: true }
                      }}
                    >
                      <option value="ace-step" disabled={aceV1Ready === false}>
                        {aceV1Ready === false ? t("audio.music.installInModels", { model: "ACE-Step v1" }) : "ACE-Step v1 (Audio Foundry)"}
                      </option>
                      <option value="ace-step-1.5" disabled={ace15Ready === false}>
                        {ace15Ready === false ? t("audio.music.installInModels", { model: "ACE-Step 1.5" }) : "ACE-Step 1.5 (Audio Foundry)"}
                      </option>
                      <option value="minimax-music3-int8" disabled={music3Ready === false}>
                        {music3Ready === false ? t("audio.music.installInModels", { model: "MiniMax Music 3" }) : t("audio.music.music3SingsLyrics")}
                      </option>
                    </TextField>

                    <TextField
                      label={t("audio.music.styleLabel")}
                      fullWidth
                      variant="filled"
                      multiline
                      minRows={isAce15 ? 3 : 2}
                      placeholder={isAce15
                        ? t("audio.music.describePlaceholder")
                        : t("audio.music.detailsPlaceholder")}
                      value={musicExtra}
                      onChange={(e) => handleMusicExtraChange(e.target.value)}
                      helperText={isAce15 ? (direct ? t("audio.music.directHint") : t("audio.music.describeHint")) : undefined}
                      sx={{ "& .MuiFilledInput-root": { borderRadius: 2 } }}
                      slotProps={isAce15 ? undefined : {
                        // The ACE-Step v1 tag rewriter, on the chips and this box.
                        input: {
                          endAdornment: (
                            <InputAdornment position="end" sx={{ alignSelf: "flex-start", mt: 1 }}>
                              <PromptWandButton
                                value={musicExtra}
                                onChange={handleMusicWandChange}
                                rewrite={musicWandRewrite}
                                allowEmpty={musicGenres.length + musicMoods.length + musicInstruments.length > 0}
                                directions={MUSIC_WAND_DIRECTIONS}
                                labels={MUSIC_WAND_LABELS}
                              />
                            </InputAdornment>
                          ),
                        },
                      }}
                    />
                    {direct && (
                      <Ace15TextCounter
                        caption={directStyle}
                        lyrics={instrumental ? "" : (polished ? polished.lyrics : musicLyrics)}
                        bpm={directFields.bpm}
                        keyscale={directFields.keyscale}
                        timesignature={directFields.timesignature}
                        durationS={duration}
                        vocalLanguage={directFields.vocal_language}
                      />
                    )}

                    {/* Songs default to English; someone using the interface in another
                        language the card offers is told how to hear theirs. */}
                    {isAce15 && !direct && !instrumental && uiVocalLanguage && (
                      <Alert severity="info" variant="outlined" sx={{ py: 0, borderRadius: 2 }}>
                        {t("audio.music.englishByDefault", { language: languageLabel(uiVocalLanguage) })}
                      </Alert>
                    )}
                    <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
                      <TextField
                        label={t("audio.music.songTitle")}
                        size="small"
                        value={songTitle}
                        onChange={(e) => setSongTitle(e.target.value)}
                        placeholder={t("audio.music.songTitlePlaceholder")}
                        helperText={t("audio.music.songTitleHelp")}
                        sx={{ flex: 1 }}
                      />
                      <Tooltip title={musicInstrumental ? t("audio.music.writeInstrumentalOff") : t("audio.music.writeHelp")}>
                        <span>
                          <Button
                            variant="outlined"
                            startIcon={writing ? <CircularProgress size={16} color="inherit" /> : <WriteIcon />}
                            disabled={writing || loading || musicInstrumental}
                            onClick={writeLyrics}
                            sx={{ height: 40, borderRadius: 2, textTransform: "none", whiteSpace: "nowrap" }}
                          >
                            {writeLabel}
                          </Button>
                        </span>
                      </Tooltip>
                    </Stack>
                    <Box>
                      <TextField
                        label={t("audio.music.lyricsLabel")}
                        multiline
                        minRows={3}
                        maxRows={12}
                        size="small"
                        value={musicLyrics}
                        inputRef={lyricsInput}
                        onChange={(e) => editLyrics(e.target.value)}
                        placeholder={t("audio.music.lyricsPlaceholder")}
                        helperText={isAce15 && !direct ? t("audio.music.lyricsEmptyPlanner") : t("audio.music.lyricsEmptyInstrumental")}
                        fullWidth
                      />
                      <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center", mt: 0.75 }}>
                        <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>
                          {t("audio.music.addSection")}
                        </Typography>
                        {SECTION_TAGS.map((section) => (
                          <Chip
                            key={section}
                            label={`[${section}]`}
                            size="small"
                            variant="outlined"
                            clickable
                            // Keeps the caret in the Lyrics box, where the tag goes.
                            onMouseDown={(e) => e.preventDefault()}
                            onClick={() => insertSectionTag(section)}
                            sx={{ fontFamily: "monospace", fontSize: "0.72rem" }}
                          />
                        ))}
                      </Box>
                      {lastWrite && (
                        <Alert
                          severity={lastWrite.fallback ? "warning" : "success"}
                          variant="outlined"
                          sx={{ mt: 1, py: 0, borderRadius: 2 }}
                          action={
                            <Button color="inherit" size="small" onClick={undoWrite} sx={{ textTransform: "none" }}>
                              {t("audio.music.undo")}
                            </Button>
                          }
                        >
                          {lastWrite.fallback
                            ? (lastWrite.note
                              ? t("audio.music.writeFallbackReason", { reason: lastWrite.note })
                              : t("audio.music.writeFallback"))
                            : t(lastWrite.mode === "rewrite" ? "audio.music.lyricsFinished" : "audio.music.lyricsWritten")}
                        </Alert>
                      )}
                    </Box>

                    <Box>
                      <Button
                        size="small"
                        onClick={() => setAdvancedOpen((open) => !open)}
                        endIcon={<ExpandMoreIcon sx={{ transform: advancedOpen ? "rotate(180deg)" : "none", transition: "transform 0.2s" }} />}
                        sx={{ textTransform: "none", px: 0 }}
                      >
                        {t("audio.music.advanced")}
                      </Button>
                      <Collapse in={advancedOpen}>
                        <Paper variant="outlined" sx={{ p: 2, mt: 1, borderRadius: 2 }}>
                          <Stack spacing={1.75}>
                            {direct && (
                              <Box>
                                <FormControlLabel
                                  control={
                                    <Switch
                                      checked={musicPolish}
                                      onChange={(e) => {
                                        setMusicPolish(e.target.checked);
                                        clearPolish();
                                        try {
                                          window.localStorage.setItem(POLISH_CHOICE_KEY, e.target.checked ? "1" : "0");
                                        } catch (_) { /* not remembered; the switch still works */ }
                                      }}
                                      size="small"
                                    />
                                  }
                                  label={<Typography variant="caption">{t("audio.music.polishWithAi")}</Typography>}
                                  sx={{ m: 0 }}
                                />
                                <Typography
                                  variant="caption"
                                  sx={{ display: "block", color: "text.secondary" }}
                                >
                                  {t("audio.music.polishHelpAce15")}
                                </Typography>
                              </Box>
                            )}
                            {isAce15 && (
                              <Box>
                                <FormControlLabel
                                  control={
                                    <Switch
                                      checked={musicArrange}
                                      onChange={(e) => { setMusicArrange(e.target.checked); setArrangement(null); clearPolish(); }}
                                      size="small"
                                    />
                                  }
                                  label={<Typography variant="caption">{t("audio.music.plannerRewrite")}</Typography>}
                                  sx={{ m: 0 }}
                                />
                                <Typography
                                  variant="caption"
                                  sx={{ display: "block", color: "text.secondary" }}
                                >
                                  {t("audio.music.plannerRewriteHelp")}
                                </Typography>
                              </Box>
                            )}
                            <FormControlLabel
                              control={
                                <Switch
                                  checked={musicInstrumental}
                                  onChange={(e) => handleMusicInstrumentalToggle(e.target.checked)}
                                  size="small"
                                />
                              }
                              label={<Typography variant="caption">{t("audio.music.instrumentalOnly")}</Typography>}
                              sx={{ m: 0 }}
                            />
                            {musicModel === MUSIC3_ID ? (
                              <Box>
                                <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("audio.music.durationUpTo", { seconds: music3Seconds })}</Typography>
                                <Slider
                                  value={music3Seconds}
                                  min={SONG_MIN_SECONDS}
                                  max={music3MaxSeconds}
                                  step={10}
                                  onChange={(e, v) => setMusic3Limit(v)}
                                  sx={{ color: "#2196f3" }}
                                />
                                <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                                  {t("audio.music.durationUpToHelp")}
                                </Typography>
                              </Box>
                            ) : (
                              <Box>
                                <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("audio.music.duration", { seconds: duration })}</Typography>
                                <Slider
                                  value={duration}
                                  min={SONG_MIN_SECONDS}
                                  max={SONG_MAX_SECONDS}
                                  step={10}
                                  onChange={(e, v) => {
                                    setDuration(v);
                                    setArrangement(null);
                                    setFieldOwner((prev) => ({ ...prev, duration_s: "you" }));
                                  }}
                                  sx={{ color: "#2196f3" }}
                                />
                              </Box>
                            )}
                            {musicModel !== MUSIC3_ID && (
                              <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                                <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("audio.music.fileFormat")}</Typography>
                                <ToggleButtonGroup
                                  size="small"
                                  exclusive
                                  value={musicFormat}
                                  onChange={(e, v) => { if (v) setMusicFormat(v); }}
                                  aria-label={t("audio.music.fileFormat")}
                                >
                                  <Tooltip title={t("audio.music.formatWavHelp")}>
                                    <ToggleButton value="wav" sx={{ py: 0.25, px: 1.25 }}>WAV</ToggleButton>
                                  </Tooltip>
                                  <Tooltip title={t("audio.music.formatMp3Help")}>
                                    <ToggleButton value="mp3" sx={{ py: 0.25, px: 1.25 }}>MP3</ToggleButton>
                                  </Tooltip>
                                </ToggleButtonGroup>
                              </Box>
                            )}
                            {direct && (
                              <>
                                <Typography variant="caption" sx={{ color: "text.secondary" }}>
                                  {t("audio.music.directFieldsHint")}
                                </Typography>
                                {ace15Fields(directFields, updateDirect)}
                                <TextField
                                  label={t("audio.music.seed")}
                                  size="small"
                                  value={directFields.seed}
                                  onChange={(e) => updateDirect({ seed: e.target.value.replace(/\D/g, "") })}
                                  helperText={t("audio.music.seedHelp")}
                                  fullWidth
                                  slotProps={{
                                    htmlInput: { inputMode: "numeric" }
                                  }}
                                />
                                {!instrumental && (
                                  <Box>
                                    <FormControlLabel
                                      control={
                                        <Switch
                                          checked={directFields.sketch}
                                          onChange={(e) => updateDirect({ sketch: e.target.checked })}
                                          size="small"
                                        />
                                      }
                                      label={<Typography variant="caption">{t("audio.music.audioSketch")}</Typography>}
                                      sx={{ m: 0 }}
                                    />
                                    <Typography
                                      variant="caption"
                                      sx={{ display: "block", color: "text.secondary" }}
                                    >
                                      {t("audio.music.audioSketchHelp")}
                                    </Typography>
                                  </Box>
                                )}
                              </>
                            )}
                            {!direct && (
                              <>
                                {/* Genre row — pick the anchor that keeps ACE-Step v1 from drifting to country.
                                    On 1.5 these are hints; the description is what the planner reads. */}
                                <Box>
                                  <Typography
                                    variant="caption"
                                    sx={{ fontWeight: "bold", color: "text.secondary" }}
                                  >{t("audio.music.genre")}</Typography>
                                  <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75, mt: 0.5 }}>
                                    {MUSIC_GENRES.map((g) => (
                                      <Chip
                                        key={g}
                                        label={musicTagLabel(g)}
                                        size="small"
                                        color={musicGenres.includes(g) ? "primary" : "default"}
                                        variant={musicGenres.includes(g) ? "filled" : "outlined"}
                                        onClick={() => toggleMusicChip("genre", g)}
                                        clickable
                                      />
                                    ))}
                                  </Box>
                                </Box>

                                {/* Mood row */}
                                <Box>
                                  <Typography
                                    variant="caption"
                                    sx={{ fontWeight: "bold", color: "text.secondary" }}
                                  >{t("audio.music.mood")}</Typography>
                                  <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75, mt: 0.5 }}>
                                    {MUSIC_MOODS.map((m) => (
                                      <Chip
                                        key={m}
                                        label={musicTagLabel(m)}
                                        size="small"
                                        color={musicMoods.includes(m) ? "secondary" : "default"}
                                        variant={musicMoods.includes(m) ? "filled" : "outlined"}
                                        onClick={() => toggleMusicChip("mood", m)}
                                        clickable
                                      />
                                    ))}
                                  </Box>
                                </Box>

                                {/* Instrument row */}
                                <Box>
                                  <Typography
                                    variant="caption"
                                    sx={{ fontWeight: "bold", color: "text.secondary" }}
                                  >{t("audio.music.instruments")}</Typography>
                                  <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75, mt: 0.5 }}>
                                    {MUSIC_INSTRUMENTS.map((i) => (
                                      <Chip
                                        key={i}
                                        label={musicTagLabel(i)}
                                        size="small"
                                        color={musicInstruments.includes(i) ? "info" : "default"}
                                        variant={musicInstruments.includes(i) ? "filled" : "outlined"}
                                        onClick={() => toggleMusicChip("instrument", i)}
                                        clickable
                                      />
                                    ))}
                                  </Box>
                                </Box>
                              </>
                            )}
                          </Stack>
                        </Paper>
                      </Collapse>
                    </Box>

                    {ace15Polish && polished && (
                      <Paper variant="outlined" sx={{ p: 2, borderRadius: 2, bgcolor: "action.hover" }}>
                        <Stack spacing={1}>
                          <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <Typography variant="caption" color="primary" sx={{ fontWeight: "bold" }}>
                              {t("audio.music.polishedSettings")}
                            </Typography>
                            <Button size="small" onClick={clearPolish} sx={{ minWidth: 0, textTransform: "none" }}>
                              {t("audio.music.discard")}
                            </Button>
                          </Box>
                          <Typography variant="body2" data-testid="polish-summary">{polishSummary()}</Typography>
                          {polished.captionOffered ? (
                            <TextField
                              label={t("audio.music.polishedCaptionLabel")}
                              value={polished.caption}
                              onChange={(e) => setPolished((prev) => (prev ? { ...prev, caption: e.target.value } : prev))}
                              helperText={t("audio.music.polishedCaptionHelp")}
                              multiline
                              fullWidth
                              size="small"
                              slotProps={{ htmlInput: { "data-testid": "polish-caption" } }}
                            />
                          ) : (
                            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("audio.music.polishedKeepsWords")}</Typography>
                          )}
                          {polished.tagChanges.length > 0 && (
                            <Box>
                              <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("audio.music.polishedTags")}</Typography>
                              {polished.tagChanges.map(([from, to], i) => (
                                <Typography
                                  key={i}
                                  variant="caption"
                                  sx={{ display: "block", fontFamily: "monospace", opacity: 0.85 }}
                                >
                                  {from} → {to}
                                </Typography>
                              ))}
                            </Box>
                          )}
                          {polished.fallback && (
                            <Alert severity="warning" variant="outlined" sx={{ py: 0 }}>{t("audio.music.polishedNoModel")}</Alert>
                          )}
                          {polished.notes.includes("too_long") && (
                            <Alert severity="warning" variant="outlined" sx={{ py: 0 }}>{t("audio.music.polishedTooLong")}</Alert>
                          )}
                        </Stack>
                      </Paper>
                    )}

                    {isAce15 && !direct && arrangement && (
                      <Paper variant="outlined" sx={{ p: 2, borderRadius: 2, bgcolor: "action.hover" }}>
                        <Stack spacing={1.25}>
                          <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <Typography variant="caption" color="primary" sx={{ fontWeight: "bold" }}>
                              {t("audio.music.arrangement")}
                            </Typography>
                            <Button
                              size="small"
                              onClick={() => setArrangement(null)}
                              sx={{ minWidth: 0, textTransform: "none" }}
                            >
                              {t("audio.music.discard")}
                            </Button>
                          </Box>
                          <Typography variant="caption" sx={{ color: "text.secondary" }}>
                            {t("audio.music.arrangementHint")}
                          </Typography>
                          {lockSummary(arrangement.locks) && (
                            <Typography variant="caption" sx={{ color: "text.secondary" }}>
                              {t("audio.music.keptFromDescription", { summary: lockSummary(arrangement.locks) })}
                            </Typography>
                          )}
                          <TextField
                            label={t("audio.music.caption")}
                            multiline
                            minRows={3}
                            size="small"
                            value={arrangement.caption || ""}
                            onChange={(e) => updateArrangement({ caption: e.target.value })}
                            fullWidth
                          />
                          {!instrumental && (
                            <TextField
                              label={t("audio.music.lyrics")}
                              multiline
                              minRows={4}
                              maxRows={10}
                              size="small"
                              value={arrangement.lyrics || ""}
                              onChange={(e) => updateArrangement({ lyrics: e.target.value })}
                              fullWidth
                            />
                          )}
                          {ace15Fields(arrangement, updateArrangement)}
                          <Ace15TextCounter
                            caption={arrangement.caption}
                            lyrics={instrumental ? "" : arrangement.lyrics}
                            bpm={arrangement.bpm}
                            keyscale={arrangement.keyscale}
                            timesignature={arrangement.timesignature}
                            durationS={duration}
                            vocalLanguage={arrangement.vocal_language}
                          />
                          {arrangement.genres && (
                            <Typography variant="caption" sx={{ color: "text.secondary" }}>
                              {t("audio.music.genres", { genres: arrangement.genres })}
                            </Typography>
                          )}
                        </Stack>
                      </Paper>
                    )}

                    <Box>
                      <ScheduleRequestButton job={scheduledSong} disabled={loading} />
                    </Box>
                    {/* ACE-Step 1.5 plays a library recording again in another style. */}
                    <CoverMyRecording onOpenModels={openModels} musicFields={coverFields} />
                    {/* Experimental; while its switch in Settings is off, a line links there. */}
                    <SingInMyVoice
                      clips={voiceClipLibrary}
                      madeSong={result?.document_id ? { id: result.document_id } : null}
                      onOpenModels={openModels}
                    />
                  </Stack>
                )}
                {activeTab === 2 && (
                  <Stack spacing={3}>
                    <Typography variant="h6" sx={{ fontWeight: "bold" }}>{t("audio.fx.title")}</Typography>
                    {takeDraft && <Button onClick={() => setFxPrompt(takeDraft.text)}>
                      {t("longTake.tools.useDraft", { title: takeDraft.title, duration: takeDraft.duration })}
                    </Button>}
                    <TextField
                      select
                      size="small"
                      label={t("audio.fx.model")}
                      value={fxModel}
                      onChange={(e) => {
                        fxModelPicked.current = true;
                        setFxModel(e.target.value);
                      }}
                      helperText={fxModel === FX_SA3 ? t("audio.fx.sa3Hint") : undefined}
                      fullWidth
                      slotProps={{
                        select: { native: true }
                      }}
                    >
                      <option value={FX_SA3} disabled={sa3Ready === false}>
                        {sa3Ready === false ? t("audio.music.installInModels", { model: "Stable Audio 3 Medium" }) : t("audio.fx.sa3Option")}
                      </option>
                      <option value={FX_SAO} disabled={saoReady === false}>
                        {saoReady === false ? t("audio.music.installInModels", { model: "Stable Audio Open 1.0" }) : t("audio.fx.saoOption")}
                      </option>
                    </TextField>
                    {fxUnavailableReason && (
                      <Alert severity="info" sx={{ borderRadius: 2 }}>
                        {fxUnavailableReason}
                      </Alert>
                    )}
                    <TextField
                      fullWidth
                      variant="filled"
                      placeholder={t("audio.fx.placeholder")}
                      value={fxPrompt}
                      onChange={(e) => setFxPrompt(e.target.value)}
                      sx={{ "& .MuiFilledInput-root": { borderRadius: 2 } }}
                    />
                    <Box>
                      <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("audio.fx.duration", { seconds: fxDuration, max: fxMaxSeconds })}</Typography>
                      <Slider
                        value={fxDuration}
                        min={1}
                        max={fxMaxSeconds}
                        onChange={(e, v) => setFxDuration(v)}
                        sx={{ color: "#ff9800" }}
                      />
                    </Box>
                  </Stack>
                )}

                {error && (
                  <Alert
                    severity="error"
                    sx={{ mt: 2, borderRadius: 2 }}
                    action={
                      licenceAsk && licenceAsk.forError === error ? (
                        <CommercialAckAction
                          ack={licenceAsk.ack}
                          retry={() => { setError(null); setLicenceAsk(null); licenceAsk.retry(); }}
                        />
                      ) : pluginRunning ? undefined : startButton
                    }
                  >
                    {error}
                  </Alert>
                )}
              </Box>
            </Paper>
                  </Box>
                ),
              },
              {
                id: "monitor",
                title: t("audio.monitor.title"),
                layout: { x: 75, y: 0, w: 60, h: 86 },
                body: (
                  <Box sx={{ ...cardBodySx, height: "100%" }}>
            <Paper elevation={0} sx={{ 
              p: 4, 
              height: "100%", 
              borderRadius: 3, 
              backgroundColor: "rgba(255, 255, 255, 0.02)", 
              border: "1px dashed rgba(255, 255, 255, 0.1)",
              display: "flex",
              flexDirection: "column"
            }}>
              
              {otherJobs.filter((job) => job.id !== jobId).map((job) => {
                const current = job.progress?.current ?? 0;
                const total = job.progress?.total ?? 0;
                const percent = total > 0 ? Math.round((current / total) * 100) : null;
                return (
                  <Box key={job.id} data-testid="other-audio-job" sx={{ mb: 2 }}>
                    <Stack direction="row" spacing={2} alignItems="center">
                      <Typography sx={{ flexGrow: 1, fontWeight: "bold" }}>
                        {t(`audio.monitor.otherJob.${OTHER_JOB_KIND[job.intent] || "other"}`)}
                      </Typography>
                      <Button
                        size="small"
                        color="warning"
                        variant="outlined"
                        disabled={cancellingJobs.includes(job.id)}
                        onClick={() => cancelOtherJob(job.id)}
                      >
                        {t("audio.monitor.cancel")}
                      </Button>
                    </Stack>
                    <LinearProgress
                      sx={{ my: 1 }}
                      variant={percent === null ? "indeterminate" : "determinate"}
                      value={percent === null ? undefined : percent}
                    />
                    <Typography variant="body2" sx={{ color: "text.secondary" }}>
                      {percent !== null
                        ? t("audio.monitor.otherJob.progress", { current, total, percent })
                        : job.status === "queued"
                          ? t("audio.monitor.queued")
                          : t("audio.monitor.generating")}
                    </Typography>
                  </Box>
                );
              })}

              {!result && !loading && (
                <Box sx={{ flexGrow: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", opacity: 0.3 }}>
                  <PlayIcon sx={{ fontSize: 120, mb: 2 }} />
                  <Typography variant="h5">{t("audio.monitor.ready")}</Typography>
                  <Typography>{t("audio.monitor.readyHint")}</Typography>
                </Box>
              )}

              {loading && (
                <Box sx={{ flexGrow: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}>
                  <CircularProgress
                    size={80}
                    sx={{ mb: 3, color: getTabColor() }}
                    variant={progress && progress.total > 0 ? "determinate" : "indeterminate"}
                    value={progress && progress.total > 0 ? Math.round((progress.current / progress.total) * 100) : undefined}
                  />
                  <Typography variant="h5" sx={{ fontWeight: "bold" }}>{t("audio.monitor.synthesizing")}</Typography>
                  <Typography sx={{ color: "text.secondary" }}>
                    {progress && progress.total > 0
                      ? t("audio.monitor.chunk", {
                        current: progress.current,
                        total: progress.total,
                        percent: Math.round((progress.current / progress.total) * 100),
                      })
                      : progress && progress.status === "queued"
                        ? t("audio.monitor.queued")
                        : t("audio.monitor.generating")}
                  </Typography>
                  {jobId && (
                    <Button
                      size="small"
                      color="warning"
                      variant="outlined"
                      onClick={handleCancelJob}
                      sx={{ mt: 2 }}
                    >
                      {t("audio.monitor.cancel")}
                    </Button>
                  )}
                </Box>
              )}

              {result && (
                <Stack spacing={4}>
                  <WaveformPlayer
                    src={result.full_url}
                    title={activeTab === 0 ? t("audio.monitor.voiceMaster") : activeTab === 1 ? t("audio.monitor.musicMaster") : t("audio.monitor.sfxMaster")}
                    duration={result.duration_s}
                    onDownload={handleDownload}
                    color={getTabColor()}
                  />

                  <Card variant="outlined" sx={{ borderRadius: 3, backgroundColor: "rgba(0,0,0,0.2)" }}>
                    <CardContent>
                      <Typography variant="overline" sx={{ color: "text.secondary", fontWeight: "bold" }}>{t("audio.monitor.specs")}</Typography>
                      <Grid container spacing={2} sx={{ mt: 3 }}>
                        <Grid size={6}>
                          <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.backend")}</Typography>
                          <Typography variant="body2" sx={{ fontWeight: "bold" }}>{result.meta?.backend}</Typography>
                        </Grid>
                        {result.sample_rate ? (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.fidelity")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold" }}>{result.sample_rate} Hz</Typography>
                          </Grid>
                        ) : null}
                        {result.meta?.seed != null && result.meta.seed !== "" && (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.seed")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold" }}>{String(result.meta.seed)}</Typography>
                            {direct && result.meta.direct && (
                              <Button
                                size="small"
                                onClick={() => updateDirect({ seed: String(result.meta.seed) })}
                                sx={{ minWidth: 0, p: 0, textTransform: "none" }}
                              >
                                {t("audio.music.useSeed")}
                              </Button>
                            )}
                            {activeTab === 0 && String(result.meta.backend || "").startsWith("chatterbox") && (
                              <Button
                                size="small"
                                onClick={() => setVoiceSeed(String(result.meta.seed))}
                                sx={{ minWidth: 0, p: 0, textTransform: "none" }}
                              >
                                {t("audio.monitor.useVoiceSeed")}
                              </Button>
                            )}
                          </Grid>
                        )}
                        {activeTab === 0 && result.meta?.model && String(result.meta.backend || "").startsWith("chatterbox") && (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.model")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold" }}>{result.meta.model}</Typography>
                          </Grid>
                        )}
                        {activeTab === 0 && result.meta?.emotion && (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.emotion")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold" }}>
                              {t(`audio.voiceMarkup.emotion.${result.meta.emotion}`, { defaultValue: result.meta.emotion })}
                            </Typography>
                          </Grid>
                        )}
                        {activeTab === 0 && result.meta?.exaggeration != null && (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.delivery")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold", fontFamily: "monospace" }}>
                              {[result.meta.exaggeration, result.meta.cfg_weight, result.meta.temperature]
                                .map((v) => (v == null ? "—" : Number(v).toFixed(2))).join(" / ")}
                            </Typography>
                          </Grid>
                        )}
                        {activeTab === 0 && result.meta?.pauses > 0 && (
                          <Grid size={6}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.pauses")}</Typography>
                            <Typography variant="body2" sx={{ fontWeight: "bold" }}>{result.meta.pauses}</Typography>
                          </Grid>
                        )}
                        <Grid size={12}>
                          {/* The file's name only: the server path carries the account name, and
                              the file is reached through the Audio library, not the path. */}
                          <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.file")}</Typography>
                          <Typography variant="body2" sx={{ fontFamily: "monospace", fontSize: "0.7rem", opacity: 0.7 }}>
                            {fileNameOf(result.path) || "—"}
                          </Typography>
                        </Grid>
                        {result.meta?.arrangement && (
                          <Grid size={12}>
                            <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>{t("audio.monitor.captionSent")}</Typography>
                            {result.meta.direct && (
                              <Typography
                                variant="caption"
                                sx={{ display: "block", color: "text.secondary" }}
                              >
                                {result.meta.audio_sketch ? t("audio.monitor.sentSketch") : t("audio.monitor.sentDirect")}
                              </Typography>
                            )}
                            <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                              {result.meta.arrangement.caption || "—"}
                            </Typography>
                            <Stack direction="row" spacing={2} sx={{ mt: 1, flexWrap: "wrap" }}>
                              {result.meta.arrangement.bpm != null && result.meta.arrangement.bpm !== "" && (
                                <Typography variant="body2"><b>{result.meta.arrangement.bpm}</b> bpm</Typography>
                              )}
                              {result.meta.arrangement.keyscale && (
                                <Typography variant="body2">{result.meta.arrangement.keyscale}</Typography>
                              )}
                              {result.meta.arrangement.timesignature && (
                                <Typography variant="body2">{meterLabel(result.meta.arrangement.timesignature)}</Typography>
                              )}
                              {languageLabel(result.meta.arrangement.vocal_language) && (
                                <Typography variant="body2">{languageLabel(result.meta.arrangement.vocal_language)}</Typography>
                              )}
                            </Stack>
                            {result.meta.arrangement.lyrics && (
                              <Box sx={{ mt: 1, maxHeight: 160, overflow: "auto" }}>
                                <Typography
                                  variant="caption"
                                  sx={{ display: "block", color: "text.secondary" }}
                                >{t("audio.monitor.lyricsSent")}</Typography>
                                <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", opacity: 0.9 }}>
                                  {result.meta.arrangement.lyrics}
                                </Typography>
                              </Box>
                            )}
                          </Grid>
                        )}
                      </Grid>
                    </CardContent>
                  </Card>

                  <Alert severity="success" icon={<SaveIcon />} sx={{ borderRadius: 2 }}>
                    <Trans i18nKey="audio.monitor.registered" components={{ bold: <b /> }} />
                  </Alert>
                </Stack>
              )}
            </Paper>
                  </Box>
                ),
              },
              {
                id: "tracks",
                title: t("audio.tracks.title"),
                layout: { x: 135, y: 0, w: 40, h: 86, minW: 25, minH: 20 },
                body: (
                  <Box sx={{ ...cardBodySx, height: "100%", overflow: "auto" }}>
                    <AudioTracks
                      tab={activeTab}
                      refreshKey={tracksVersion}
                      currentId={result?.document_id}
                      onOpen={openTrack}
                      onAdjust={adjustTrack}
                    />
                  </Box>
                ),
              },
            ]}
          />
        </Box>
      </Box>
      <Suspense fallback={null}>
        <AudioFoundryModelsModal
          open={modelsModalOpen}
          onClose={() => setModelsModalOpen(false)}
          showMessage={showMessage}
          highlightModelId={highlightModelId}
          onChanged={refreshCatalog}
          startRoute={AUDIO_ROUTE}
          plugin={{ ...pluginInfo, status: pluginStarting && !pluginRunning ? "starting" : pluginInfo.status }}
        />
      </Suspense>
      <VoiceConsentDialog
        open={!!consentRequest}
        clipName={consentRequest?.file?.name || consentRequest?.clip?.filename}
        statement={consentStatement}
        busy={uploadingClip}
        onConfirm={handleConsentConfirmed}
        onCancel={() => setConsentRequest(null)}
      />
      <AlertSnackbar
        open={toast.open}
        onClose={() => setToast((t) => ({ ...t, open: false }))}
        severity={toast.severity}
        message={toast.message}
      />
    </PageLayout>
  );
};

export default AudioFoundryPage;
