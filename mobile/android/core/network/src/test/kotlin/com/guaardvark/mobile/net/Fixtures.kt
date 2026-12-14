package com.guaardvark.mobile.net

/**
 * Response bodies copied from the backend's route code. Each names the function
 * that produces it; refusal_* files are written by tools/make_fixtures.py from
 * the backend's own message constants.
 */
enum class Fixture(val file: String, val status: Int, val source: String) {
    VERSION("version.json", 200, "backend/app.py:get_version"),
    AUTH_NO_KEY("auth_status_no_key.json", 200, "backend/api/auth_api.py:auth_status"),
    AUTH_KEY_OK("auth_status_key_ok.json", 200, "backend/api/auth_api.py:auth_status"),
    AUTH_KEY_WRONG("auth_status_key_wrong.json", 200, "backend/api/auth_api.py:auth_status"),
    SESSION_OK("session_ok.json", 200, "backend/api/auth_api.py:sign_in"),
    SIGN_IN_NO_KEY("sign_in_no_key.json", 409, "backend/api/auth_api.py:sign_in"),
    SIGN_IN_WRONG_KEY("sign_in_wrong_key.json", 401, "backend/api/auth_api.py:sign_in"),
    GPU("gpu_memory_status.json", 200, "backend/api/gpu_orchestrator_api.py:gpu_status (gpu_memory_orchestrator.py:get_registry_snapshot)"),
    GPU_UNQUERIED("gpu_memory_status_unqueried.json", 200, "backend/api/gpu_orchestrator_api.py:gpu_status (no GPU: numbers null)"),
    JOBS("jobs.json", 200, "backend/api/unified_jobs_resource_api.py:list_jobs (job_types.py:Job.to_dict)"),
    DOCUMENTS("documents.json", 200, "backend/api/docs_api.py:list_documents"),
    LOCAL_ONLY("refusal_local_only.json", 403, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal LOCAL_ONLY)"),
    API_KEY_REQUIRED("refusal_api_key_required.json", 401, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal API_KEY)"),
    API_KEY_REJECTED("refusal_api_key_rejected.json", 401, "backend/utils/auth_guard.py:check_endpoint_auth (credential_rejected)"),
    OUTSIDE_NETWORK("refusal_outside_local_network.json", 403, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal OUTSIDE_NETWORK)"),
    RUNS_CODE("refusal_runs_code_key_required.json", 403, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal RUNS_CODE)"),
    FLEET("refusal_fleet_key_required.json", 403, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal FLEET)"),
    SCREENSHOT("refusal_screenshot_link_invalid.json", 403, "backend/utils/auth_guard.py:check_endpoint_auth (_refusal SCREENSHOT_LINK)"),
    HOST_NOT_ALLOWED("refusal_host_not_allowed.json", 421, "backend/utils/host_check.py:refusal_body"),
    CROSS_SITE("refusal_cross_site.json", 403, "backend/utils/cross_site_guard.py:refuse_cross_site_request"),
    ;

    val body: String
        get() = Fixture::class.java.getResource("/fixtures/$file")?.readText()
            ?: error("missing fixture $file")

    companion object {
        /** backend/utils/api_session.py:set_session_cookie for an install whose cookie_name() tag is 0123456789. */
        const val SESSION_SET_COOKIE =
            "guaardvark_session_0123456789=abc_token; Expires=Fri, 29 Oct 2027 12:00:00 GMT; Max-Age=31536000; HttpOnly; Path=/; SameSite=Strict"
    }
}
