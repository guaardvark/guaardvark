package com.guaardvark.mobile.approval

import com.guaardvark.mobile.net.VoiceApprovalDto
import java.io.ByteArrayOutputStream
import java.security.MessageDigest

private const val HEADER = "mcbeak-approval-v1\n"

/**
 * The bytes a key signs to approve [a]: the header line, then `<field>:<UTF-8 length>:<value>` for
 * each field in the order McBeak's docs/APPROVALS.md gives. McBeak builds its own copy, so any
 * difference between what this phone showed and what would run fails the signature. Null when a
 * field is missing or is not valid text: such a request cannot be approved here.
 */
fun approvalStatement(a: VoiceApprovalDto): ByteArray? {
    val expires = a.expires?.takeIf { it > 0 && it % 1.0 == 0.0 }?.toLong()?.toString()
    val fields = listOf(
        "id" to a.id, "nonce" to a.nonce, "member" to a.member, "action" to a.action,
        "folder" to a.folder, "text" to a.text, "expires" to expires,
    )
    val out = ByteArrayOutputStream()
    out.write(HEADER.encodeToByteArray())
    for ((name, value) in fields) {
        val bytes = try {
            (value ?: return null).encodeToByteArray(throwOnInvalidSequence = true)
        } catch (_: CharacterCodingException) {
            return null
        }
        out.write("$name:${bytes.size}:".encodeToByteArray())
        out.write(bytes)
        out.write('\n'.code)
    }
    return out.toByteArray()
}

/** An approver's id: the first 16 hex digits of the SHA-256 of its SubjectPublicKeyInfo. */
fun approverId(publicKeyInfo: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(publicKeyInfo).take(8).joinToString("") { "%02x".format(it) }

/**
 * True when every key the machine lists is one of this phone's own that has ended: nothing can approve
 * the phone's new key, so the list has to be cleared at the machine.
 */
fun onlyEndedKeysListed(listed: Collection<String>, ended: Set<String>): Boolean = listed.isNotEmpty() && listed.all { it in ended }

/**
 * [text] with every character that would not show, or that would reorder the characters around it,
 * written out as ‹U+202E›, so a command cannot look like another one. Line feeds and tabs stay.
 */
fun visibleText(text: String): String = buildString {
    var i = 0
    while (i < text.length) {
        val cp = text.codePointAt(i)
        i += Character.charCount(cp)
        val hidden = when (Character.getType(cp).toByte()) {
            Character.CONTROL -> cp != '\n'.code && cp != '\t'.code
            Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR,
            Character.SURROGATE, Character.PRIVATE_USE, Character.UNASSIGNED -> true
            Character.SPACE_SEPARATOR -> cp != ' '.code
            else -> cp in BLANK_LETTERS
        }
        if (hidden) append("‹U+%04X›".format(cp)) else appendCodePoint(cp)
    }
}

/** Letters and marks that draw nothing: the Hangul fillers, the grapheme joiner, the blank Braille cell, variation selectors. */
private val BLANK_LETTERS: Set<Int> =
    setOf(0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0) + (0xFE00..0xFE0F) + (0xE0100..0xE01EF)

/** The start of [text] when it is too long to show at once, else null. It never ends inside a character. */
fun shortened(text: String, maxChars: Int = 1200, maxLines: Int = 24): String? {
    var end = text.length.coerceAtMost(maxChars)
    var lines = 1
    for (i in 0 until end) if (text[i] == '\n' && ++lines > maxLines) { end = i; break }
    if (end == text.length) return null
    if (end > 0 && text[end - 1].isHighSurrogate()) end--
    return text.substring(0, end)
}
