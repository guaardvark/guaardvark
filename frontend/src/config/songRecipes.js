/**
 * Song recipes: starting points for the Audio Studio Music tab.
 *
 * Picking one fills the Style box with `style`, sets tempo, key, meter,
 * length and Instrumental only, selects ACE-Step 1.5 when it is installed, and
 * puts `structure` into an empty Lyrics box as section tags. Every value is
 * the person's own from then on: the polisher keeps it and any of it can be
 * edited.
 *
 * Fields:
 *   id           stable, kebab-case; never reuse one for a different recipe
 *   name         shown in the picker (English; audio.music.recipeNames.<id> may translate it)
 *   group        picker heading (audio.music.recipeGroups.<key> may translate it, the key
 *                being the group in lower case with each run of other characters as "-":
 *                "Blues & Soul" -> "blues-soul")
 *   style        ACE-Step caption, plain English prose under 500 characters:
 *                genre, instruments, voice, production, mood. No artist names.
 *   bpm          30-300
 *   key          "<note> major|minor", as ACE-Step reads it ("E minor", "Bb major")
 *   meter        "4", "3", "6" or "2" (4/4, 3/4, 6/8, 2/4), the page's METERS values
 *   durationS    song length in seconds, 10-240 (the Music tab's slider range)
 *   instrumental true: no vocals; the Lyrics box is left alone
 *   structure    section names in order, inserted as "[Verse 1]" and so on
 */
export const SONG_RECIPES = [
  {
    id: "delta-blues",
    name: "Delta blues",
    group: "Blues & Soul",
    style: "Raw acoustic delta blues with bottleneck slide guitar, a stomping foot keeping time and a gritty, weathered male vocal. Sparse and close-miked, like a front-porch field recording, with call-and-response between voice and guitar.",
    bpm: 66,
    key: "E minor",
    meter: "4",
    durationS: 150,
    instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "synth-pop",
    name: "Synth-pop",
    group: "Pop",
    style: "Bright eighties-inspired synth-pop with a punchy drum machine, pulsing analog bass, shimmering arpeggiated synths and a clear, confident female lead vocal. Big, catchy chorus with stacked harmonies and a polished radio mix.",
    bpm: 118,
    key: "A minor",
    meter: "4",
    durationS: 180,
    instrumental: false,
    structure: ["Intro", "Verse 1", "Pre-Chorus", "Chorus", "Verse 2", "Pre-Chorus", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "folk-waltz",
    name: "Folk waltz",
    group: "Folk & Acoustic",
    style: "Gentle folk waltz with fingerpicked acoustic guitar, a warm upright bass and a lilting fiddle answering the melody. Soft, intimate male and female duet vocals, recorded live in a small wooden room.",
    bpm: 96,
    key: "G major",
    meter: "3",
    durationS: 150,
    instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Instrumental", "Chorus", "Outro"],
  },
  {
    id: "lofi-study-beat",
    name: "Lo-fi study beat",
    group: "Chill & Lo-fi",
    style: "Mellow lo-fi hip-hop instrumental with dusty swung drums, warm Rhodes chords, a round sub bass and soft vinyl crackle. Relaxed, late-night focus mood, gently side-chained and slightly detuned like a worn cassette.",
    bpm: 80,
    key: "F major",
    meter: "4",
    durationS: 120,
    instrumental: true,
    structure: ["Intro", "Main Theme", "Variation", "Main Theme", "Outro"],
  },
];

export default SONG_RECIPES;
