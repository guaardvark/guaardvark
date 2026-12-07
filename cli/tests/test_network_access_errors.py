"""A Network Access refusal reaches the person with the command that clears
it, chosen by the error code the server sent, not by its wording."""

import httpx
import pytest

from llx import output
from llx.client import LlxClient, LlxError

REFUSAL = {
    "error": "Network Access is off, so Guaardvark cannot reach huggingface.co to install this model. "
             "Set Network Access to Internet in Settings to allow it.",
    "code": "network_access_off",
    "needed": "internet",
    "purpose": "model-install",
    "mode": "off",
    "host": "huggingface.co",
}


def _client():
    return LlxClient.__new__(LlxClient)


def test_the_client_error_keeps_the_code_and_body():
    with pytest.raises(LlxError) as caught:
        _client()._handle_response(httpx.Response(409, json=REFUSAL))
    assert caught.value.status_code == 409
    assert caught.value.code == "network_access_off"
    assert caught.value.data["needed"] == "internet"
    assert str(caught.value) == REFUSAL["error"]


def test_the_code_of_a_nested_error_is_kept_too():
    body = {"success": False, "error": {"code": "network_control_key_required", "message": "Change it on studio."}}
    with pytest.raises(LlxError) as caught:
        _client()._handle_response(httpx.Response(403, json=body))
    assert caught.value.code == "network_control_key_required"
    assert str(caught.value) == "Change it on studio."


def test_fail_names_the_refusal_and_exits_denied(capsys):
    error = LlxError(REFUSAL["error"], 409, code=REFUSAL["code"], data=REFUSAL)
    output.set_json_mode(True)
    try:
        exit_ = output.fail(error)
    finally:
        output.set_json_mode(False)
    assert exit_.exit_code == output.EXIT_DENIED
    assert '"NETWORK_ACCESS_OFF"' in capsys.readouterr().out
