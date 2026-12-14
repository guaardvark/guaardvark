package com.guaardvark.mobile.ui.workpages

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalConfiguration
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.AiDisclosureDto
import com.guaardvark.mobile.net.ProviderCapabilitiesDto
import com.guaardvark.mobile.net.PublishDto
import com.guaardvark.mobile.net.RateLimitDto

/**
 * components/social/platformRules.js: plain-words readings of a provider's declared
 * capabilities, shared by Social Accounts and Social Posts. Nothing here knows a platform.
 */
object SocialRules {
    @Composable
    fun window(seconds: Long?): String {
        val s = seconds ?: return ""
        if (s <= 0) return ""
        return when {
            s % 86400 == 0L -> if (s == 86400L) tr("social.platformRules.window.day") else tr("social.platformRules.window.days", "count" to (s / 86400).toInt())
            s % 3600 == 0L -> if (s == 3600L) tr("social.platformRules.window.hour") else tr("social.platformRules.window.hours", "count" to (s / 3600).toInt())
            else -> tr("social.platformRules.window.minutes", "count" to maxOf(1, Math.round(s / 60.0).toInt()))
        }
    }

    @Composable
    fun rateLimit(limit: RateLimitDto): String {
        val sentence = tr("social.platformRules.rateLimit", "posts" to limit.posts, "window" to window(limit.windowSeconds))
        return if (limit.platformLimit.isNotBlank()) "$sentence ${tr("social.platformRules.platformAllows", "limit" to limit.platformLimit)}" else sentence
    }

    @Composable
    fun disclosure(rule: AiDisclosureDto?): String {
        rule ?: return ""
        val how = if (rule.mechanism == "platform_flag") tr("social.platformRules.disclosureFlag", "flag" to rule.flag)
        else tr("social.platformRules.disclosureLine", "text" to rule.text)
        return when (rule.requiredWhen) {
            "generated_media" -> "${tr("social.platformRules.requiredGeneratedMedia")} ${rule.rule} $how".trim()
            "ai_assisted" -> "${tr("social.platformRules.requiredAiAssisted")} ${rule.rule} $how".trim()
            else -> "${tr("social.platformRules.noPlatformRule")} $how"
        }
    }

    @Composable
    fun scheduling(c: ProviderCapabilitiesDto?): String {
        if (!c?.scheduleRefusal.isNullOrBlank()) return c!!.scheduleRefusal
        val native = c?.nativeScheduling ?: return tr("social.platformRules.scheduledByGuaardvark")
        val locale = LocalConfiguration.current.locales[0]
        val vis = if (native.visibilities.isNotEmpty()) orList(native.visibilities, locale) else ""
        val lead = native.minLeadSeconds?.takeIf { it > 0 }?.let { window(it) }.orEmpty()
        val args = arrayOf("field" to native.field, "visibilities" to vis, "window" to lead)
        val held = when {
            vis.isNotEmpty() && lead.isNotEmpty() -> tr("social.platformRules.heldByPlatformVisibilityLead", *args)
            vis.isNotEmpty() -> tr("social.platformRules.heldByPlatformVisibility", *args)
            lead.isNotEmpty() -> tr("social.platformRules.heldByPlatformLead", *args)
            else -> tr("social.platformRules.heldByPlatform", *args)
        }
        return "$held ${tr("social.platformRules.otherwiseGuaardvark")}"
    }

    @Composable
    fun delete(c: ProviderCapabilitiesDto?): String {
        if (c?.deletable != true) return tr("social.platformRules.notDeletable")
        return c.deleteWindowSeconds?.takeIf { it > 0 }?.let { tr("social.platformRules.deleteWindow", "window" to window(it)) }
            ?: tr("social.platformRules.deleteAlways")
    }

    private val STATUS_KEYS = mapOf(
        "awaiting_approval" to "awaitingApproval", "scheduled" to "scheduled", "queued" to "queued", "processing" to "processing",
        "posted" to "posted", "failed" to "failed", "rejected" to "rejected", "cancelled" to "cancelled", "deleted" to "deleted",
    )

    /** statusLabel: a post the platform holds says so; the rest in the page's words. */
    @Composable
    fun status(record: PublishDto, platformLabel: String?, scheduledNatively: Boolean): String {
        if (record.status == "scheduled" && scheduledNatively) return tr("social.platformRules.heldBy", "platform" to (platformLabel ?: record.platform))
        return STATUS_KEYS[record.status]?.let { tr("social.platformRules.status.$it") } ?: record.status
    }

    /** "a, b or c" in the interface language, as Intl.ListFormat's disjunction. */
    private fun orList(words: List<String>, locale: java.util.Locale): String = runCatching {
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            android.icu.text.ListFormatter.getInstance(locale, android.icu.text.ListFormatter.Type.OR, android.icu.text.ListFormatter.Width.WIDE).format(words)
        } else null
    }.getOrNull() ?: if (words.size < 2) words.joinToString("") else words.dropLast(1).joinToString(", ") + " or " + words.last()
}
