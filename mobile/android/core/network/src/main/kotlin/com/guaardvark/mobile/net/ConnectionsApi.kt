package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path

/**
 * The Connections page (pages/ConnectionsPage.jsx, components/modals/ConnectionModal.jsx,
 * api/connectionsService.js) against backend/api/connections_api.py. Every route is protected
 * (auth_guard PROTECTED_PREFIXES), so a machine with a key refuses them without it.
 */
interface ConnectionsApi {
    /** list_connections_route */
    @GET("api/connections")
    suspend fun list(): Response<ConnectionListDto>

    /** list_providers: the catalog the Add connection menu and the dialog are drawn from. */
    @GET("api/connections/providers")
    suspend fun providers(): Response<ProviderListDto>

    /** list_environment: credentials found in the backend's environment, read-only. */
    @GET("api/connections/environment")
    suspend fun environment(): Response<EnvironmentListDto>

    /** store_health */
    @GET("api/connections/store/health")
    suspend fun storeHealth(): Response<StoreHealthDto>

    /** Each social connection's post count, last post, scheduled count and rate-limit use, keyed by id. */
    @GET("api/connections/usage")
    suspend fun usage(@retrofit2.http.Query("family") family: String = "social"): Response<UsageListDto>

    /** get_publish_settings */
    @GET("api/connections/settings")
    suspend fun settings(): Response<PublishSettingsDto>

    /** set_publish_settings: only publish_enabled can change here. */
    @POST("api/connections/settings")
    suspend fun setSettings(@Body body: JsonObject): Response<PublishSettingsDto>

    /** create_connection_route: 201 with the connection. */
    @POST("api/connections")
    suspend fun create(@Body body: JsonObject): Response<ConnectionFullDto>

    /** update_connection_route */
    @PUT("api/connections/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<ConnectionFullDto>

    /** delete_connection_route */
    @DELETE("api/connections/{id}")
    suspend fun delete(@Path("id") id: Int): Response<JsonObject>

    /** test_connection_route: always 200; ok says whether the platform accepted the credential. */
    @POST("api/connections/{id}/test")
    suspend fun test(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<ConnectionTestDto>

    /** oauth_start */
    @POST("api/connections/{id}/oauth/start")
    suspend fun oauthStart(@Path("id") id: Int, @Body body: JsonObject): Response<OAuthStartDto>

    /** oauth_complete: exchanges the code, then tests the connection. */
    @POST("api/connections/{id}/oauth/complete")
    suspend fun oauthComplete(@Path("id") id: Int, @Body body: JsonObject): Response<ConnectionTestDto>
}

@Serializable
data class ConnectionListDto(val connections: List<ConnectionFullDto> = emptyList())

/** backend/models.py:Connection.to_dict, never a secret value. */
@Serializable
data class ConnectionFullDto(
    val id: Int,
    val family: String = "",
    val provider: String = "",
    @SerialName("account_slug") val accountSlug: String = "default",
    @SerialName("display_name") val displayName: String? = null,
    val handle: String? = null,
    @SerialName("auth_kind") val authKind: String? = null,
    @SerialName("credential_source") val credentialSource: String? = null,
    @SerialName("has_credentials") val hasCredentials: Boolean = false,
    @SerialName("credential_hint") val credentialHint: String? = null,
    @SerialName("credential_fields") val credentialFields: List<String> = emptyList(),
    @SerialName("credential_encrypted") val credentialEncrypted: Boolean = false,
    @SerialName("credential_env_key") val credentialEnvKey: String? = null,
    val config: JsonObject = JsonObject(emptyMap()),
    @SerialName("public_opt_in") val publicOptIn: PublicOptInStateDto? = null,
    val status: String = "unconfigured",
    val enabled: Boolean = true,
    @SerialName("token_expires_at") val tokenExpiresAt: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
) {
    /** What the card shows under the provider's name. */
    val accountLabel: String get() = handle?.takeIf { it.isNotBlank() } ?: displayName?.takeIf { it.isNotBlank() } ?: accountSlug

    val postsWithoutApproval: Boolean get() = (config["post_without_approval"] as? JsonPrimitive)?.booleanOrNull == true

    /** A config value as the dialog's text field shows it. */
    fun configText(name: String): String? = (config[name] as? JsonPrimitive)?.contentOrNull
}

/** gates.public_opt_in_state: source is connection, setting or default. */
@Serializable
data class PublicOptInStateDto(val on: Boolean = false, val source: String? = null)

@Serializable
data class ProviderListDto(val providers: List<ProviderSpecDto> = emptyList())

/** services/connections/base.py:ProviderSpec.to_dict, the parts the page and its dialog use. */
@Serializable
data class ProviderSpecDto(
    val provider: String,
    val family: String = "",
    val label: String = "",
    @SerialName("auth_kinds") val authKinds: List<String> = emptyList(),
    @SerialName("credential_fields") val credentialFields: List<ProviderFieldDto> = emptyList(),
    @SerialName("config_fields") val configFields: List<ProviderFieldDto> = emptyList(),
    val capabilities: ProviderCapabilitiesDto = ProviderCapabilitiesDto(),
    @SerialName("docs_url") val docsUrl: String = "",
    @SerialName("setup_help") val setupHelp: String = "",
    @SerialName("setup_steps") val setupSteps: List<String> = emptyList(),
    val notice: String = "",
    @SerialName("review_required") val reviewRequired: Boolean = false,
    val beta: Boolean = false,
    @SerialName("posts_to_owned_channel") val postsToOwnedChannel: Boolean = false,
) {
    val isOAuth: Boolean get() = "oauth2" in authKinds
}

/** CredentialField and ConfigField to_dict share these keys; secret tells them apart. */
@Serializable
data class ProviderFieldDto(
    val name: String,
    val label: String = "",
    val required: Boolean = false,
    val default: String = "",
    val help: String = "",
    val placeholder: String = "",
    val choices: List<String> = emptyList(),
    val secret: Boolean = false,
)

/** base.py:Capabilities.to_dict: what the provider declares, read by Connections, Social Accounts and Social Posts. */
@Serializable
data class ProviderCapabilitiesDto(
    @SerialName("public_opt_in") val publicOptIn: PublicOptInDto? = null,
    @SerialName("rate_limits") val rateLimits: List<RateLimitDto> = emptyList(),
    @SerialName("ai_disclosure") val aiDisclosure: AiDisclosureDto? = null,
    @SerialName("bot_label") val botLabel: BotLabelDto? = null,
    @SerialName("native_scheduling") val nativeScheduling: NativeSchedulingDto? = null,
    @SerialName("schedule_refusal") val scheduleRefusal: String = "",
    val deletable: Boolean = false,
    @SerialName("delete_window_seconds") val deleteWindowSeconds: Long? = null,
    val visibilities: List<String> = emptyList(),
    @SerialName("default_visibility") val defaultVisibility: String = "",
    @SerialName("supports_title") val supportsTitle: Boolean = false,
    @SerialName("supports_link") val supportsLink: Boolean = false,
    @SerialName("supports_tags") val supportsTags: Boolean = false,
    @SerialName("requires_title") val requiresTitle: Boolean = false,
    @SerialName("max_text_chars") val maxTextChars: Int? = null,
    @SerialName("max_title_chars") val maxTitleChars: Int? = null,
)

/** A declared rate limit; usage adds used and the window's name. */
@Serializable
data class RateLimitDto(
    val posts: Int = 0,
    @SerialName("window_seconds") val windowSeconds: Long = 0,
    @SerialName("platform_limit") val platformLimit: String = "",
    val source: String = "",
    val used: Int? = null,
    val window: String? = null,
)

@Serializable
data class AiDisclosureDto(
    val mechanism: String = "",
    val flag: String = "",
    val text: String = "",
    @SerialName("required_when") val requiredWhen: String = "",
    val rule: String = "",
    val source: String = "",
)

@Serializable
data class BotLabelDto(val kind: String = "none", val how: String = "", val readable: Boolean = false, val source: String = "")

@Serializable
data class NativeSchedulingDto(
    val field: String = "",
    val visibilities: List<String> = emptyList(),
    @SerialName("min_lead_seconds") val minLeadSeconds: Long? = null,
    val source: String = "",
)

/** One connection's publish history (connections_api.py usage). */
@Serializable
data class ConnectionUsageDto(
    val posts: Int = 0,
    @SerialName("last_posted_at") val lastPostedAt: String? = null,
    val scheduled: Int = 0,
    @SerialName("rate_limits") val rateLimits: List<RateLimitDto> = emptyList(),
)

@Serializable
data class UsageListDto(val usage: Map<String, ConnectionUsageDto> = emptyMap())

/** base.py:PublicOptIn.to_dict */
@Serializable
data class PublicOptInDto(
    val label: String = "",
    val explanation: String = "",
    val refusal: String = "",
    val sources: List<SourceLinkDto> = emptyList(),
    @SerialName("legacy_setting") val legacySetting: String = "",
    /** The visibilities held back until the connection's switch is on. */
    val visibilities: List<String> = emptyList(),
)

@Serializable
data class SourceLinkDto(val title: String = "", val url: String = "")

@Serializable
data class EnvironmentListDto(val environment: List<EnvironmentEntryDto> = emptyList())

@Serializable
data class EnvironmentEntryDto(
    @SerialName("env_key") val envKey: String,
    val provider: String? = null,
    val label: String? = null,
    val hint: String = "",
)

/** backend/utils/credential_store.py:health */
@Serializable
data class StoreHealthDto(
    val encrypted: Boolean = false,
    @SerialName("record_count") val recordCount: Int = 0,
    val path: String? = null,
    val mode: JsonElement? = null,
) {
    /** The file mode without Python's 0o prefix, as the page shows it. */
    val modeText: String? get() = (mode as? JsonPrimitive)?.contentOrNull?.removePrefix("0o")?.takeIf { it.isNotBlank() }
}

@Serializable
data class PublishSettingsDto(
    @SerialName("publish_enabled") val publishEnabled: Boolean = false,
    @SerialName("posting_stopped") val postingStopped: Boolean = false,
    @SerialName("posting_stop_reason") val postingStopReason: String? = null,
)

@Serializable
data class ConnectionTestDto(val ok: Boolean = false, val message: String? = null, val connection: ConnectionFullDto? = null)

@Serializable
data class OAuthStartDto(
    @SerialName("authorize_url") val authorizeUrl: String,
    val state: String? = null,
    @SerialName("redirect_uri") val redirectUri: String? = null,
)

/** The code from what a person pasted after approving access (components/social/oauthCode.js). */
object OAuthPaste {
    sealed interface Result {
        data class Code(val code: String) : Result
        /** [key] is a social.oauthCode.* translation key; [reason] fills {{reason}}. */
        data class Error(val key: String, val reason: String? = null) : Result
        data object Empty : Result
    }

    fun read(pasted: String, expectedState: String?): Result {
        val text = pasted.trim()
        if (text.isEmpty()) return Result.Empty
        if (!Regex("^https?://", RegexOption.IGNORE_CASE).containsMatchIn(text)) {
            // Some platforms end the redirect with "#_", which a copied code keeps.
            return Result.Code(text.substringBefore('#'))
        }
        val url = text.toHttpUrlOrNull() ?: return Result.Error("social.oauthCode.unreadable")
        url.queryParameter("error")?.takeIf { it.isNotEmpty() }?.let { denied ->
            return Result.Error("social.oauthCode.denied", url.queryParameter("error_description")?.takeIf { it.isNotEmpty() } ?: denied)
        }
        val code = url.queryParameter("code")?.takeIf { it.isNotEmpty() } ?: return Result.Error("social.oauthCode.noCode")
        if (expectedState != null && url.queryParameter("state") != expectedState) return Result.Error("social.oauthCode.otherAttempt")
        return Result.Code(code)
    }
}
