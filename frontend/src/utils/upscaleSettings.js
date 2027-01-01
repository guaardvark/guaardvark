// frontend/src/utils/upscaleSettings.js
// Upscaling a picture: what each setting starts at, the sizes on offer and the
// size that comes out. The Upscaling page and the Image Edit page's Upscale
// both read this, so one cannot start at other values than the other.

export const UPSCALE_DEFAULTS = {
  model: "",
  // "" is the model's own size.
  scale: "",
  twoPass: false,
  faceEnhance: false,
  sharpen: 0.3,
  denoise: 0.0,
};
export const UPSCALE_SCALES = ["2", "3", "4"];

/**
 * The size a picture is upscaled to, by the rule upscale_image in
 * plugins/upscaling/service/upscaler.py renders with: the size asked for, else
 * the model's own, which a second pass multiplies again. Null when it is the
 * model's own and the model does not say what that is (a file added by hand).
 * `tooLarge`: the model's own output, made before it is brought to the size
 * asked for, has more than `maxPixels`.
 */
export function upscaledSize({ width, height }, { scale, twoPass }, modelScale, maxPixels = Infinity) {
  const own = (modelScale || 4) ** (twoPass ? 2 : 1);
  const times = Number(scale) || (modelScale ? own : 0);
  const made = Math.max(own, times);
  return {
    size: times ? { width: width * times, height: height * times } : null,
    tooLarge: width * height * made * made > maxPixels,
  };
}
