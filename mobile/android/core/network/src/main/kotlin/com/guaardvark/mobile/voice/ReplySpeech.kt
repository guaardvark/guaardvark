package com.guaardvark.mobile.voice

/**
 * How a chat reply is spoken, as the web UI speaks it: cleaned of markdown
 * (contexts/VoiceContext.jsx cleanTextForSpeech) and split into short chunks so the first
 * words play soon (utils/replySpeech.js chunkForSpeech); the next chunk is synthesized while
 * one plays. Two differences from cleanTextForSpeech: code blocks go before inline markup is
 * touched, and a bullet mark is dropped only at the start of an item, so "well-known" keeps its
 * hyphen (the web UI removes every "-"). The backend cleans the text again
 * (voice_api.py:text_to_speech).
 */
object ReplySpeech {
    private val SENTENCE = Regex("""[^.!?]+[.!?]+["'’”)\]]*\s*|[^.!?]+$""")

    fun clean(text: String): String {
        var t = text
        t = t.replace(Regex("""```[\s\S]*?```"""), "")
        t = t.replace(Regex("""`([^`]+)`"""), "$1")
        t = t.replace(Regex("""!\[[^\]]*]\([^)]*\)"""), "")
        t = t.replace(Regex("""\[([^\]]+)]\([^)]+\)"""), "$1")
        t = t.replace(Regex("""\*{1,3}([^*]+)\*{1,3}"""), "$1")
        t = t.replace(Regex("""_{1,3}([^_]+)_{1,3}"""), "$1")
        t = t.replace(Regex("""#{1,6}\s*([^\n]+)"""), "$1")
        t = t.replace(Regex("""<[^>]*>"""), "")
        t = t.replace(Regex("""\n\s*\n"""), ". ")
        t = t.replace(Regex("""\n"""), ", ")
        t = t.replace(Regex("""\s+"""), " ")
        t = t.replace(Regex("""(^|\s)[•\-*]\s+"""), "$1")
        t = t.replace(Regex("""\s*\.\s*\.\s*\."""), ". ")
        t = t.replace(Regex("""!{2,}"""), "!")
        t = t.replace(Regex("""\?{2,}"""), "?")
        t = t.trim()
        if (t.isNotEmpty() && t.last() !in ".!?") t += "."
        return t
    }

    /** Up to [maxSentences] sentences and about [maxChars] per chunk; one long sentence stays whole. */
    fun chunks(text: String, maxSentences: Int = 3, maxChars: Int = 350): List<String> {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return emptyList()
        val sentences = SENTENCE.findAll(cleaned).map { it.value.trim() }.filter { it.isNotEmpty() }.toList()
            .ifEmpty { listOf(cleaned) }
        val out = mutableListOf<String>()
        val current = mutableListOf<String>()
        var length = 0
        for (s in sentences) {
            val fits = current.size < maxSentences && length + s.length + 1 <= maxChars
            if (current.isNotEmpty() && !fits) {
                out += current.joinToString(" ")
                current.clear()
                length = 0
            }
            current += s
            length += s.length + 1
        }
        if (current.isNotEmpty()) out += current.joinToString(" ")
        return out
    }
}
