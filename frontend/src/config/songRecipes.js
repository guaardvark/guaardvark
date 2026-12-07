// Song recipes: starting points for the Music tab's Recipes picker.
//
// A recipe fills the Style field and the card (BPM, key, meter), the length and the
// instrumental switch, and lays out a section skeleton for the lyrics. Nothing more:
// the person still writes the words, and can change every field.
//
// `style` is prose in ACE-Step 1.5's own caption register (the way its understand
// mode describes a song), one to three sentences under 500 characters. Tag lists drift
// genres, and tempo or key words belong on the card, not in the style. The card holds
// the tempo and helps hold the vocal register.
//
// `meter`: "4" = 4/4, "3" = 3/4, "6" = 6/8, "2" = 2/4 (the Music tab's Meter values).
//
// Every recipe here was rendered through the live /api/audio-foundry/generate/music
// route in Direct mode (sketch on for vocals), 60 s, at seeds 42 and 7, on 2026-12-02, and
// measured: librosa tempo against the card (half or double time counts), and a
// Demucs vocal stem read by Whisper base (vocal recipes sing the test lyric,
// instrumentals carry no words). To re-test after changing one, render it the same
// way and measure it the same way; drop a recipe that no longer holds rather than
// shipping it untested.

export const SONG_RECIPES = [
  {
    id: "synth-pop", name: "Synth-pop", group: "Pop & Dance",
    style: "A glossy synth-pop track built on bright analog synth arpeggios, punchy gated drums and a pulsing octave bassline. A clear, airy female vocal sings catchy, melodic lines over shimmering pads, with a big, hook-driven chorus layered in harmonies and a retro eighties sheen throughout.",
    bpm: 118, key: "A minor", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Pre-Chorus", "Chorus", "Verse 2", "Pre-Chorus", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "dance-pop", name: "Dance-pop", group: "Pop & Dance",
    style: "An upbeat dance-pop anthem with a four-on-the-floor kick, crisp claps, plucky synth chords and a rubbery sidechained bass. A confident, polished female lead vocal delivers a hooky chorus with stacked harmonies and chopped vocal hooks, building through a rising pre-chorus into a euphoric, club-ready drop.",
    bpm: 124, key: "G minor", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Pre-Chorus", "Chorus", "Drop", "Verse 2", "Pre-Chorus", "Chorus", "Drop", "Outro"],
  },
  {
    id: "house", name: "House", group: "Pop & Dance",
    style: "A groovy deep house track with a steady four-on-the-floor kick, shuffling open hi-hats, warm electric piano stabs and a round, bouncy sub bass. A soulful female vocal sings short, repeating hook phrases with soft reverb, while filtered chords sweep in and out across a long, hypnotic groove made for the dance floor.",
    bpm: 122, key: "A minor", meter: "4",
    durationS: 210, instrumental: false,
    structure: ["Intro", "Verse", "Build", "Drop", "Break", "Verse", "Build", "Drop", "Outro"],
  },
  {
    id: "bright-idol-pop", name: "Bright idol-style pop", group: "Pop & Dance",
    style: "A bright, sugary idol-style pop song with sparkling synth bells, a bouncy electric bass, crisp claps and a fast, energetic dance beat. A sweet, bright female vocal sings cheerful, catchy melodies, with group-sung chorus hooks and playful call-and-response ad-libs, rising into a final, euphoric chorus.",
    bpm: 138, key: "D major", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Pre-Chorus", "Chorus", "Verse 2", "Pre-Chorus", "Chorus", "Dance Break", "Chorus", "Outro"],
  },
  {
    id: "garage-rock", name: "Garage rock", group: "Rock & Metal",
    style: "A raw, lo-fi garage rock track with fuzzy, overdriven electric guitars, a driving bassline and loose, trashy live drums recorded in a small room. A raw, energetic male vocal sings short, catchy lines clearly up front in the mix over crunchy power chords, with a noisy, distorted guitar solo and a wild, sweaty energy throughout.",
    bpm: 148, key: "E major", meter: "4",
    durationS: 150, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Guitar Solo", "Chorus", "Outro"],
  },
  {
    id: "power-ballad", name: "Power ballad", group: "Rock & Metal",
    style: "An arena rock power ballad that opens with gentle clean guitar arpeggios and piano, then swells into crashing drums, thick distorted rhythm guitars and soaring string pads. A powerful, emotional male rock vocal builds from tender verses to a huge, belted chorus, with a melodic, singing guitar solo before the last chorus.",
    bpm: 72, key: "C major", meter: "4",
    durationS: 240, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Guitar Solo", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "heavy-metal", name: "Heavy metal", group: "Rock & Metal",
    style: "An aggressive heavy metal track driven by heavily distorted, down-tuned, palm-muted guitars in a crushing, steady mid-tempo groove, locked to a thick distorted bass. A gritty, raspy male baritone vocal delivers forceful lines over pounding live drums with a cracking backbeat snare. The verses stay low and menacing, the choruses hit hard with layered vocals, and a wailing wah-pedal guitar solo leads into the final chorus.",
    bpm: 95, key: "D minor", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Guitar Solo", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "pop-punk", name: "Pop-punk", group: "Rock & Metal",
    style: "A fast, energetic pop-punk song with bright, distorted power-chord guitars, a driving eighth-note bassline and punchy, upbeat drums with quick snare fills. A youthful, slightly nasal male vocal sings catchy, singalong melodies with backing vocals joining on a big, anthemic chorus, and a half-time breakdown before the final chorus.",
    bpm: 168, key: "D major", meter: "4",
    durationS: 150, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Breakdown", "Chorus", "Outro"],
  },
  {
    id: "boom-bap", name: "Boom-bap", group: "Hip-hop & R&B",
    style: "A classic East Coast boom-bap hip-hop beat with dusty, hard-hitting sampled drums, a crackling jazz piano loop and a deep, warm upright bass line. A confident male rapper delivers rhythmic, laid-back verses with clear diction and an easy flow, with a short, chanted hook and record scratches between sections.",
    bpm: 90, key: "A minor", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Hook", "Verse 2", "Hook", "Verse 3", "Hook", "Outro"],
  },
  {
    id: "trap", name: "Trap", group: "Hip-hop & R&B",
    style: "A dark, modern trap track with booming, distorted 808 bass slides, rapid rolling hi-hats, snappy claps and an eerie bell and synth-pad melody. A male rapper delivers confident, rhythmic verses and a catchy auto-tuned melodic hook, with ad-libs echoing between lines over a sparse, hard-hitting beat.",
    bpm: 140, key: "C minor", meter: "4",
    durationS: 150, instrumental: false,
    structure: ["Intro", "Hook", "Verse 1", "Hook", "Verse 2", "Hook", "Outro"],
  },
  {
    id: "lofi-hip-hop", name: "Lo-fi hip-hop (instrumental)", group: "Hip-hop & R&B",
    style: "A mellow lo-fi hip-hop instrumental with a lazy, swung boom-bap drum loop, a soft muted kick, warm dusty electric piano chords and a round, mellow bass. Gentle vinyl crackle, tape wobble and a soft, muffled jazz guitar melody create a relaxed, late-night study atmosphere, with no vocals.",
    bpm: 80, key: "F major", meter: "4",
    durationS: 150, instrumental: true,
    structure: ["Intro", "Main Loop", "Variation", "Main Loop", "Breakdown", "Main Loop", "Outro"],
  },
  {
    id: "neo-soul", name: "Neo-soul", group: "Hip-hop & R&B",
    style: "A warm neo-soul track with a laid-back, behind-the-beat live drum groove, a fat, melodic bass guitar, lush electric piano chords with extended jazz harmonies and soft guitar licks. A smooth, soulful female vocal sings intimate, melismatic lines with layered harmonies and breathy ad-libs, in a relaxed, late-night mood.",
    bpm: 84, key: "Eb major", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "modern-country", name: "Modern country", group: "Country & Folk",
    style: "A polished modern country song with bright acoustic guitar strumming, twangy electric guitar licks, pedal steel swells and a steady, punchy drum groove. A warm male country vocal with a gentle Southern twang sings a heartfelt, storytelling lyric, building to a big, singalong chorus with harmony vocals.",
    bpm: 100, key: "G major", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "bluegrass", name: "Bluegrass", group: "Country & Folk",
    style: "A lively, fast bluegrass tune played on acoustic instruments only: rapid banjo rolls, flat-picked acoustic guitar, a driving upright bass on the off-beat, mandolin chops and a fiddle answering each vocal line. A high, clear male lead vocal sings with tight high-lonesome harmony vocals on the chorus, with quick banjo and fiddle breaks between verses.",
    bpm: 128, key: "A major", meter: "2",
    durationS: 150, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Banjo Solo", "Verse 2", "Chorus", "Fiddle Solo", "Chorus", "Outro"],
  },
  {
    id: "indie-folk", name: "Indie folk", group: "Country & Folk",
    style: "An intimate indie folk song with fingerpicked acoustic guitar, soft brushed drums, warm upright piano and a gentle swell of strings. A soft, breathy male vocal sings close to the microphone with tender, layered harmonies, building from a hushed opening to a warm, communal chorus with foot stomps and hand claps.",
    bpm: 92, key: "D major", meter: "3",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Bridge", "Chorus", "Outro"],
  },
  {
    id: "americana", name: "Americana", group: "Country & Folk",
    style: "A rootsy Americana song with a warm, weathered feel: strummed acoustic guitar, a twangy, reverb-soaked electric guitar, upright bass, loose brushed drums and a wheezing harmonica. A husky, lived-in male vocal sings a plainspoken, storytelling lyric with a touch of grit, joined by a female harmony vocal on the chorus.",
    bpm: 84, key: "D major", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Harmonica Solo", "Chorus", "Outro"],
  },
  {
    id: "delta-blues", name: "Delta blues", group: "Blues, Jazz & Soul",
    style: "A raw, slow acoustic delta blues with a resonator guitar played with a bottleneck slide, a stomping foot keeping time and sparse, droning bass notes. A gritty, weathered male vocal moans and sings with deep feeling, with call-and-response slide guitar answers after each line, in a sparse, dusty, front-porch recording.",
    bpm: 66, key: "E minor", meter: "4",
    durationS: 150, instrumental: false,
    structure: ["Intro", "Verse 1", "Verse 2", "Slide Guitar Solo", "Verse 3", "Outro"],
  },
  {
    id: "chicago-blues", name: "Chicago electric blues", group: "Blues, Jazz & Soul",
    style: "A gritty Chicago electric blues shuffle with a stinging, overdriven electric lead guitar, a rolling barrelhouse piano, a wailing amplified harmonica and a steady walking bass over a swinging shuffle drum beat. A powerful, raspy male vocal sings with swagger and soul, answered by guitar fills, with a fiery guitar solo in the middle.",
    bpm: 104, key: "A major", meter: "4",
    durationS: 180, instrumental: false,
    structure: ["Intro", "Verse 1", "Verse 2", "Guitar Solo", "Verse 3", "Harmonica Solo", "Verse 4", "Outro"],
  },
  {
    id: "smooth-jazz", name: "Smooth jazz (instrumental)", group: "Blues, Jazz & Soul",
    style: "A smooth jazz instrumental with a mellow, lyrical soprano saxophone lead, lush electric piano chords, a fretless bass and a soft, polished drum groove with light ride cymbal. Warm, glossy production with gentle guitar comping and a relaxed, late-evening feel; the saxophone carries the melody with tasteful improvised runs, with no vocals.",
    bpm: 92, key: "Bb major", meter: "4",
    durationS: 180, instrumental: true,
    structure: ["Intro", "Theme", "Saxophone Solo", "Theme", "Piano Solo", "Theme", "Outro"],
  },
  {
    id: "sixties-soul", name: "60s soul", group: "Blues, Jazz & Soul",
    style: "A classic 1960s soul song with a tight horn section, a punchy, tambourine-driven drum groove, a melodic bass line, chiming guitar and Hammond organ. A powerful, gospel-tinged female lead vocal sings with passion and grit, backed by call-and-response backing singers, in a warm, vintage analog recording with a big, uplifting chorus.",
    bpm: 112, key: "C major", meter: "4",
    durationS: 165, instrumental: false,
    structure: ["Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Horn Break", "Chorus", "Outro"],
  },
  {
    id: "epic-trailer", name: "Epic trailer orchestral (instrumental)", group: "Cinematic & Ambient",
    style: "An epic cinematic trailer score with thundering taiko and orchestral percussion, driving staccato strings, massive brass stabs and deep, booming low strings. The piece builds from a tense, pulsing opening through rising risers and huge impacts to a triumphant, full-orchestra climax, with no vocals.",
    bpm: 110, key: "D minor", meter: "4",
    durationS: 150, instrumental: true,
    structure: ["Intro", "Build", "Rise", "Climax", "Final Hit", "Outro"],
  },
  {
    id: "synthwave", name: "Synthwave (instrumental)", group: "Cinematic & Ambient",
    style: "A retro synthwave instrumental with a driving, pulsing analog bass arpeggio, big gated-reverb drums, lush detuned polysynth pads and a soaring, bright lead synth melody. A neon-lit, nostalgic eighties atmosphere with shimmering arpeggios and a cinematic night-drive feel, with no vocals.",
    bpm: 105, key: "A minor", meter: "4",
    durationS: 180, instrumental: true,
    structure: ["Intro", "Theme", "Build", "Lead Synth Solo", "Theme", "Breakdown", "Theme", "Outro"],
  },
  {
    id: "ambient", name: "Ambient (instrumental)", group: "Cinematic & Ambient",
    style: "A slow, spacious ambient piece of evolving, warm synth pads, soft granular textures and distant, reverb-drenched piano notes. Gentle field-recording ambience and slow swells drift without drums, creating a calm, meditative, weightless atmosphere, with no vocals.",
    bpm: 60, key: "C major", meter: "4",
    durationS: 240, instrumental: true,
    structure: ["Intro", "Drift", "Swell", "Drift", "Outro"],
  },
  {
    id: "chiptune", name: "Chiptune (instrumental)", group: "Cinematic & Ambient",
    style: "An upbeat chiptune track made entirely of 8-bit video game console sounds: bright square-wave lead melodies, fast arpeggiated chords, a bouncy triangle-wave bass and crunchy noise-channel drums. Energetic, playful and nostalgic, like the soundtrack of a classic platformer level, with no vocals.",
    bpm: 150, key: "C major", meter: "4",
    durationS: 120, instrumental: true,
    structure: ["Intro", "Theme", "Variation", "Bridge", "Theme", "Outro"],
  },
];
