package com.guaardvark.mobile.net

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put

/*
 * The Video Editor's working state as VideoEditorPage.jsx keeps it and video_editor_projects.py
 * stores it: a timeline (the bin and legacy text elements), the scan mode, the style recipe,
 * the Director's Notes overrides and the last plan's result. Bin clips and text elements are
 * kept as their JSON so fields this app does not use survive a save.
 */

private fun JsonObject.s(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull
private fun JsonObject.d(key: String): Double? = (this[key] as? JsonPrimitive)?.doubleOrNull
private fun JsonObject.i(key: String): Int? = (this[key] as? JsonPrimitive)?.intOrNull ?: d(key)?.toInt()
private fun JsonObject.b(key: String): Boolean? = (this[key] as? JsonPrimitive)?.booleanOrNull
private fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject
private fun JsonObject.arr(key: String): JsonArray? = this[key] as? JsonArray

private fun JsonObject.with(vararg pairs: Pair<String, JsonElement>): JsonObject = JsonObject(this + pairs)

/** A bin clip: {clipId, documentId, filename, kind, keptRanges, durationSeconds, isMasterSong?, volume?}. */
data class BinClip(val raw: JsonObject) {
    val clipId: String get() = raw.s("clipId").orEmpty()
    val documentId: Int? get() = raw.i("documentId")
    val filename: String get() = raw.s("filename").orEmpty()
    val kind: String get() = raw.s("kind") ?: "video"
    val isMasterSong: Boolean get() = raw.b("isMasterSong") == true
    val volume: Double get() = raw.d("volume") ?: 1.0
    val keptRanges: List<Pair<Double, Double>>? get() = ranges(raw["keptRanges"])
    val durationSeconds: Double? get() = raw.d("durationSeconds")

    fun withMaster(on: Boolean) = BinClip(raw.with("isMasterSong" to JsonPrimitive(on)))
    fun withVolume(v: Double) = BinClip(raw.with("volume" to JsonPrimitive(v)))

    companion object {
        /** VideoEditorPage.jsx:handleAddMedia: a library item becomes a clip keyed doc<id>. */
        fun of(documentId: Int, filename: String, kind: String) = BinClip(buildJsonObject {
            put("clipId", "doc$documentId")
            put("documentId", documentId)
            put("filename", filename)
            put("kind", kind)
            put("keptRanges", JsonNull)
            put("durationSeconds", JsonNull)
        })
    }
}

internal fun ranges(e: JsonElement?): List<Pair<Double, Double>>? = (e as? JsonArray)?.mapNotNull { r ->
    val a = r as? JsonArray ?: return@mapNotNull null
    val start = (a.getOrNull(0) as? JsonPrimitive)?.doubleOrNull ?: return@mapNotNull null
    val end = (a.getOrNull(1) as? JsonPrimitive)?.doubleOrNull ?: return@mapNotNull null
    start to end
}

/** A legacy text overlay ({id, text, fontSize, fontColor, rotation, x, y}); the page edits and deletes them, it adds none. */
data class TextElement(val raw: JsonObject) {
    val id: String get() = raw["id"]?.let { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
    val text: String get() = raw.s("text").orEmpty()
    val fontSize: Int get() = raw.i("fontSize") ?: 48
    val fontColor: String get() = raw.s("fontColor").orEmpty()
    val rotation: Int get() = raw.i("rotation") ?: 0
    val x: Int get() = raw.i("x") ?: 0
    val y: Int get() = raw.i("y") ?: 0

    fun patch(vararg pairs: Pair<String, JsonElement>) = TextElement(raw.with(*pairs))
}

data class EditorMeta(val id: String?, val name: String, val isDirty: Boolean)

/** What buildEditable() sends: the editable part of a project. */
data class EditorWork(
    val bin: List<BinClip> = emptyList(),
    val textElements: List<TextElement> = emptyList(),
    val scanMode: String = "both-and",
    val styleRecipeName: String = "Default",
    val clipOverrides: Map<String, JsonObject> = emptyMap(),
    val planResult: JsonObject? = null,
) {
    val videoClips: List<BinClip> get() = bin.filter { it.kind == "video" }
    val masterSong: BinClip? get() = bin.firstOrNull { it.kind == "audio" && it.isMasterSong }

    /** buildPlanRequest.js:getPlanInputs().canPlan */
    val canPlan: Boolean get() = videoClips.isNotEmpty() && masterSong != null

    fun editable(): JsonObject = buildJsonObject {
        put("timeline", buildJsonObject {
            put("bin", JsonArray(bin.map { it.raw }))
            put("textElements", JsonArray(textElements.map { it.raw }))
        })
        put("scanMode", scanMode)
        put("styleRecipeName", styleRecipeName)
        put("clipOverrides", JsonObject(clipOverrides))
        put("plan", planResult?.let { buildJsonObject { put("result", it) } } ?: JsonNull)
    }

    /** buildPlanRequest.js:buildPlanRequest with a new random seed. */
    fun planRequest(seed: Int = (0 until 1_000_000).random()): JsonObject = buildJsonObject {
        put("bin_clips", JsonArray(videoClips.mapNotNull { c ->
            c.documentId?.let { id -> buildJsonObject { put("clip_id", c.clipId); put("document_id", id) } }
        }))
        masterSong?.documentId?.let { put("song_document_id", it) }
        put("scan_mode", scanMode)
        put("style_recipe_name", styleRecipeName)
        put("seed", seed)
        put("clip_overrides", JsonObject(clipOverrides))
    }

    val plan: PlanResult? get() = planResult?.let(::PlanResult)
}

/**
 * normalizeTimeline.js: bin items without a kind are video; a legacy `song` slot becomes the
 * flagged audio clip; at most one clip is the master soundtrack.
 */
fun normalizeTimeline(t: JsonObject?): Pair<List<BinClip>, List<TextElement>> {
    if (t == null) return emptyList<BinClip>() to emptyList()
    val bin = (t.arr("bin") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
        .map { c -> BinClip(if (c.s("kind") == null) c.with("kind" to JsonPrimitive("video")) else c) }.toMutableList()
    t.obj("song")?.let { song ->
        val docId = song.i("documentId") ?: return@let
        val vol = song.d("volume") ?: 1.0
        val at = bin.indexOfFirst { it.documentId == docId }
        if (at >= 0) {
            bin[at] = BinClip(bin[at].raw.with("kind" to JsonPrimitive("audio"), "isMasterSong" to JsonPrimitive(true), "volume" to JsonPrimitive(vol)))
        } else {
            bin += BinClip(buildJsonObject {
                put("clipId", "doc$docId"); put("documentId", docId); put("filename", song.s("filename") ?: "(song)")
                put("kind", "audio"); put("isMasterSong", true); put("volume", vol)
                put("keptRanges", JsonNull); put("durationSeconds", JsonNull)
            })
        }
    }
    var seen = false
    val single = bin.map { c ->
        if (!c.isMasterSong) c else if (seen) c.withMaster(false) else { seen = true; c }
    }
    val texts = (t.arr("textElements") ?: JsonArray(emptyList())).mapNotNull { (it as? JsonObject)?.let(::TextElement) }
    return single to texts
}

/** A project as /projects/current, /projects/<id> or a create answers it: its work and _meta. */
fun parseEditorProject(p: JsonObject): Pair<EditorWork, EditorMeta> {
    val (bin, texts) = normalizeTimeline(p.obj("timeline"))
    val overrides = p.obj("clipOverrides")?.mapNotNull { (k, v) -> (v as? JsonObject)?.let { k to it } }?.toMap().orEmpty()
    val work = EditorWork(
        bin = bin, textElements = texts,
        scanMode = p.s("scanMode") ?: "both-and",
        styleRecipeName = p.s("styleRecipeName") ?: "Default",
        clipOverrides = overrides,
        planResult = p.obj("plan")?.obj("result"),
    )
    val m = p.obj("_meta")
    val meta = EditorMeta(
        id = m?.s("id") ?: p.s("id"),
        name = m?.s("name") ?: p.s("name") ?: "Untitled",
        isDirty = m?.b("isDirty") == true,
    )
    return work to meta
}

/** One cut of the arrangement (ArrangementPreview.jsx). */
data class ArrangedClip(
    val clipId: String, val section: String, val start: Double, val end: Double,
    val filter: String?, val transitionToNext: String?,
)

/** The plugin's plan result: the arrangement, the Art Director's read of each clip, warnings, kept ranges. */
class PlanResult(val raw: JsonObject) {
    val arrangement: JsonObject? get() = raw.obj("arrangement")
    val arranged: List<ArrangedClip>
        get() = arrangement?.arr("clips")?.mapNotNull { e ->
            val c = e as? JsonObject ?: return@mapNotNull null
            ArrangedClip(
                clipId = c.s("clip_id").orEmpty(), section = c.s("section_label").orEmpty(),
                start = c.d("timeline_start") ?: 0.0, end = c.d("timeline_end") ?: 0.0,
                filter = c.s("filter_preset"), transitionToNext = c.s("transition_to_next"),
            )
        }.orEmpty()
    val styleName: String? get() = arrangement?.s("style_recipe_name")
    val seed: String? get() = arrangement?.get("seed")?.let { (it as? JsonPrimitive)?.contentOrNull }
    val warnings: List<String> get() = raw.arr("warnings")?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
    val songDuration: Double? get() = raw.obj("song")?.d("duration_seconds")
    val analyses: List<JsonObject> get() = raw.arr("clip_analyses")?.mapNotNull { it as? JsonObject }.orEmpty()

    fun analysis(clipId: String): JsonObject? = analyses.firstOrNull { it.s("clip_id") == clipId }

    /** buildPlanRequest.js:getKeptRangeDecorations: the kept ranges and their end as the clip's length. */
    fun keptRanges(clipId: String): Pair<List<Pair<Double, Double>>, Double?>? {
        val r = ranges(raw.obj("kept_ranges_by_clip")?.get(clipId)) ?: return null
        return r to r.maxOfOrNull { it.second }
    }

    /** VideoEditorPage.jsx:warningsByClipId: a warning "filename: text" belongs to the clip of that file. */
    fun warningFor(filename: String): String? {
        val base = filename.substringAfterLast('/').ifEmpty { return null }
        return warnings.firstOrNull { it.startsWith("$base:") }?.removePrefix("$base:")?.trim()
    }

    /** usePlanJob.js:updateClipAnalysis: a re-analyzed clip's read replaces its entry. */
    fun withAnalysis(clipId: String, analysis: JsonObject): JsonObject {
        val list = raw.arr("clip_analyses") ?: return raw
        val next = list.map { e ->
            val a = e as? JsonObject ?: return@map e
            if (a.s("clip_id") == clipId) JsonObject(a + analysis + ("clip_id" to JsonPrimitive(clipId))) else a
        }
        return raw.with("clip_analyses" to JsonArray(next))
    }
}

/** usePlanJob.js's states. */
enum class PlanStatus { IDLE, SUBMITTING, QUEUED, RUNNING, DONE, FAILED;
    val active: Boolean get() = this == SUBMITTING || this == QUEUED || this == RUNNING
}

/** usePlanJob.js:normalizeJobStatus */
fun planStatusOf(jobStatus: String?): PlanStatus = when (jobStatus) {
    "done" -> PlanStatus.DONE
    "failed" -> PlanStatus.FAILED
    "queued" -> PlanStatus.QUEUED
    else -> PlanStatus.RUNNING
}

/** A plan job as GET /jobs/<id> answers: status, progress 0..1, the stage message, the result or error. */
data class PlanJobDto(val status: String?, val progress: Double?, val message: String?, val result: JsonObject?, val error: String?)

fun parsePlanJob(o: JsonObject): PlanJobDto = PlanJobDto(
    status = o.s("status"), progress = o.d("progress"), message = o.s("message"),
    result = o.obj("result"), error = o["error"]?.let { e -> (e as? JsonPrimitive)?.contentOrNull ?: (e as? JsonObject)?.let { it.s("message") ?: it.toString() } },
)

/** The Director's Notes choices (DirectorsNotesPanel.jsx). */
object DirectorsNotes {
    val SUBJECTS = listOf("wide-landscape", "character-closeup", "object-detail", "crowd", "text-or-ui", "abstract")
    val ENERGIES = listOf("calm", "medium", "high", "frenetic")
    val PALETTES = listOf("warm", "cool", "neutral", "high-contrast")
    val MOTIONS = listOf("static", "slow", "medium", "fast")
    val MOODS = listOf("uplifting", "tense", "nostalgic", "aggressive", "mysterious", "playful")
    val SECTIONS = listOf("intro", "build", "drop", "outro", "any")
    /** Category key (videoEditor.notes.filter<Key>) to its filters. */
    val FILTERS = listOf(
        "Color" to listOf("warm-tint", "cool-tint", "high-contrast-bw", "sepia", "desaturate"),
        "Motion" to listOf("slow-zoom-in", "vertigo", "pan-left"),
        "Stylize" to listOf("oldfilm", "vignette", "glow"),
        "Glitch" to listOf("pixelate", "wave-distort"),
    )

    /** CycleChip: the option after [value], wrapping. */
    fun next(options: List<String>, value: String?): String = options[(options.indexOf(value).coerceAtLeast(0) + 1) % options.size]

    /** The best-fit toggle: on or off, and "any" when nothing is left. */
    fun toggleSection(current: List<String>, s: String): List<String> {
        val next = if (s in current) current - s else current + s
        return next.ifEmpty { listOf("any") }
    }
}

/** The four detection modes (ScanModeSelector.jsx): value and its videoEditor.scanMode key. */
val SCAN_MODES = listOf("audio" to "audio", "motion" to "motion", "both-and" to "bothAnd", "both-or" to "bothOr")

/** Readers for the plan JSON the editor screen shows (a clip analysis). */
fun JsonObject.editorStr(key: String): String? = s(key)
fun JsonObject.editorStrings(key: String): List<String> = arr(key)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
fun JsonObject.editorFlag(key: String): Boolean = b(key) == true
