"""The LoRA options shared by the commands that render with an image or a video model."""

LORA_HELP = ("Video LoRA id for the animated clips, optionally id:strength (repeat for more). "
             "Ids are listed in Manage Video Models; the server refuses one that is not installed "
             "or not made for the video model.")
ENCODER_HELP = "Text encoder id you added in Manage Video Models, used in place of the model's own"


IMAGE_LORA_HELP = ("Image LoRA id for the keyframe and storyboard stills, optionally id:strength "
                   "(repeat for more). Ids are listed in Manage Image Models; the server refuses one "
                   "that is not installed or not made for the model the stills render on.")


IMAGE_GEN_LORA_HELP = ("Image LoRA id, optionally id:strength (repeat for more). Ids are listed in "
                       "Manage Image Models; the server refuses one that is not installed or not made "
                       "for the model that renders.")
VIDEO_GEN_LORA_HELP = ("Video LoRA id, optionally id:strength (repeat for more). Ids are listed in "
                       "Manage Video Models; the server refuses one that is not installed or not made "
                       "for the video model.")


def picks(loras) -> list:
    """``[{"id", "strength"?}]`` from ``id`` or ``id:strength`` entries. A
    strength that is not a number is left in the id, so the server names the
    entry it could not find."""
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
    return picked


def lora_settings(loras, text_encoder, image_loras=None) -> dict:
    """Settings keys for the picked video LoRAs, text encoder and image LoRAs;
    empty when none was given."""
    settings = {}
    if picks(loras):
        settings["video_adapters"] = picks(loras)
    if (text_encoder or "").strip():
        settings["video_text_encoder"] = text_encoder.strip()
    if picks(image_loras):
        settings["image_loras"] = picks(image_loras)
    return settings
