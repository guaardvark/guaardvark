"""The video LoRA options shared by the music-video, film-crew and long-take commands."""

LORA_HELP = ("Video LoRA id for the animated clips, optionally id:strength (repeat for more). "
             "Ids are listed in Manage Video Models; the server refuses one that is not installed "
             "or not made for the video model.")
ENCODER_HELP = "Text encoder id you added in Manage Video Models, used in place of the model's own"


def lora_settings(loras, text_encoder) -> dict:
    """Settings keys for the picked LoRAs and text encoder; empty when none was given.

    Each LoRA is ``id`` or ``id:strength``. A strength that is not a number is
    left in the id, so the server names the entry it could not find."""
    picked = []
    for raw in loras or []:
        text = (raw or "").strip()
        if not text:
            continue
        head, sep, tail = text.rpartition(":")
        try:
            picked.append({"id": head.strip(), "strength": float(tail)} if sep else {"id": text})
        except ValueError:
            picked.append({"id": text})
    settings = {}
    if picked:
        settings["video_adapters"] = picked
    if (text_encoder or "").strip():
        settings["video_text_encoder"] = text_encoder.strip()
    return settings
