// Helpers for the image editor's operation list, which the backend applies
// in order (/api/files/image/edit), and the crop and expand arithmetic of the
// Image Edit page.
import { translate } from "../i18n";

// The part of the original image the applied crops leave, in natural pixels,
// or null when nothing is cropped. Each crop op is relative to the image as
// the previous ops left it, so a second crop is offset by the first.
export function cropRectFromOperations(operations) {
  let rect = null;
  for (const op of operations || []) {
    if (op.type !== 'crop') continue;
    rect = {
      x: (rect ? rect.x : 0) + op.x,
      y: (rect ? rect.y : 0) + op.y,
      width: op.width,
      height: op.height,
    };
  }
  return rect;
}

// The backend applies operations in order, so a crop recorded after a rotate
// or flip is applied to the rotated or flipped image, while the editor draws
// the crop on the image as loaded. Until the preview follows that order, a
// crop is offered only while no rotate or flip has been applied; this says why.
export const cropAfterTransformReason = () => translate('messages.imageEdit.cropAfterTransform');

export function cropIsAvailable(operations) {
  return !(operations || []).some((op) => op.type === 'rotate' || op.type === 'flip');
}

// Display scale that fits a width x height region of natural pixels in the
// editor canvas without enlarging it: the same limits the uncropped preview
// gets from CSS (90vw wide, the viewport minus the 52px toolbar high).
export function fitScale(width, height, viewportWidth, viewportHeight) {
  if (!width || !height) return 1;
  return Math.min(1, (viewportWidth * 0.9) / width, (viewportHeight - 52) / height);
}

// Width over height of each crop shape; "free" has none and "original" is the photo's own.
export const CROP_SHAPES = {
  free: null,
  original: null,
  '1:1': 1,
  '4:5': 4 / 5,
  '5:4': 5 / 4,
  '3:4': 3 / 4,
  '4:3': 4 / 3,
  '2:3': 2 / 3,
  '3:2': 3 / 2,
  '9:16': 9 / 16,
  '16:9': 16 / 9,
};

/** The width over height a crop is held to, or undefined when it is free. */
export function cropRatio(shape, width, height) {
  if (shape === 'original') return width / height;
  return CROP_SHAPES[shape] || undefined;
}

const clampTo = (value, low, high) => Math.min(high, Math.max(low, value));

/** `rect` as whole pixels inside a width x height photo, held to `ratio` when given. */
export function fitCrop(rect, width, height, { ratio, minSide = 1 } = {}) {
  let w = clampTo(Math.round(rect.width), Math.min(minSide, width), width);
  let h = clampTo(Math.round(ratio ? w / ratio : rect.height), Math.min(minSide, height), height);
  if (ratio && Math.abs(w / ratio - h) > 1) {
    // The height hit an edge, so the width follows it instead.
    w = clampTo(Math.round(h * ratio), Math.min(minSide, width), width);
    h = clampTo(Math.round(w / ratio), Math.min(minSide, height), height);
  }
  return {
    x: clampTo(Math.round(rect.x), 0, width - w),
    y: clampTo(Math.round(rect.y), 0, height - h),
    width: w,
    height: h,
  };
}

/**
 * The crop a shape starts with, in the middle of the photo: the largest that
 * fits, or 80% of the photo when it is free or has the photo's own shape.
 */
export function startingCrop(shape, width, height) {
  const ratio = cropRatio(shape, width, height);
  let w = ratio ? Math.min(width, height * ratio) : width;
  let h = ratio ? w / ratio : height;
  if (Math.round(w) === width && Math.round(h) === height) {
    w *= 0.8;
    h *= 0.8;
  }
  return fitCrop({ x: (width - w) / 2, y: (height - h) / 2, width: w, height: h }, width, height, { ratio });
}

/** `rect` with one side set to an exact number of pixels, grown or cut around its middle. */
export function sizeCrop(rect, side, pixels, width, height, { ratio, minSide } = {}) {
  let w = side === 'width' ? pixels : rect.width;
  let h = side === 'height' ? pixels : rect.height;
  if (ratio && side === 'width') h = w / ratio;
  if (ratio && side === 'height') w = h * ratio;
  if (ratio && w > width) [w, h] = [width, width / ratio];
  if (ratio && h > height) [w, h] = [height * ratio, height];
  const sized = fitCrop({ x: 0, y: 0, width: w, height: h }, width, height, { ratio, minSide });
  return fitCrop({
    ...sized,
    x: rect.x + (rect.width - sized.width) / 2,
    y: rect.y + (rect.height - sized.height) / 2,
  }, width, height, { ratio, minSide });
}

/** A crop in the photo's pixels as react-image-crop's percent crop, and back. */
export const cropToPercent = (rect, width, height) => ({
  unit: '%',
  x: (rect.x / width) * 100,
  y: (rect.y / height) * 100,
  width: (rect.width / width) * 100,
  height: (rect.height / height) * 100,
});

export const cropFromPercent = (crop, width, height, options) => fitCrop({
  x: (crop.x / 100) * width,
  y: (crop.y / 100) * height,
  width: (crop.width / 100) * width,
  height: (crop.height / 100) * height,
}, width, height, options);

const EXPAND_SIDES = ['left', 'right', 'top', 'bottom'];

/**
 * What an expand adds and the size it ends at, by the rule expand_pad in
 * backend/api/image_edit_api.py renders with.
 *
 * `amounts` are the four sides in pixels, or in percent of the picture's width
 * (left, right) and height (top, bottom) when `unit` is "percent". `problem`
 * is null, or { kind: 'none' | 'side' | 'wide' | 'tall', side?, max? }.
 */
export function expandPlan({ width, height }, unit, amounts, {
  maxPx = 1024, grid = 8, maxRatio = 2.5, addsCanvas = true,
} = {}) {
  const added = {};
  let problem = null;
  EXPAND_SIDES.forEach((side) => {
    const amount = Math.max(0, Number(amounts[side]) || 0);
    const along = side === 'left' || side === 'right' ? width : height;
    added[side] = unit === 'percent'
      ? Math.floor((along * amount) / 100 / grid + 0.5) * grid
      : Math.floor(amount / grid) * grid;
    if (added[side] > maxPx && !problem) {
      problem = { kind: 'side', side, max: unit === 'percent' ? Math.floor((maxPx * 100) / along) : maxPx };
    }
  });
  const newWidth = width + added.left + added.right;
  const newHeight = height + added.top + added.bottom;
  if (!problem && !EXPAND_SIDES.some((side) => added[side] > 0)) problem = { kind: 'none' };
  if (!problem && addsCanvas && Math.max(newWidth / newHeight, newHeight / newWidth) > maxRatio) {
    problem = { kind: newWidth > newHeight ? 'wide' : 'tall', max: maxRatio };
  }
  return { added, width: newWidth, height: newHeight, problem };
}

/** `sides` scaled down until the model can fill the result, or null when no amount of them can be added. */
export function fitSides(size, unit, sides, limits = {}) {
  const step = unit === 'percent' ? 1 : limits.grid || 8;
  for (let share = 100; share > 0; share -= 5) {
    const scaled = Object.fromEntries(EXPAND_SIDES.map((side) => {
      return [side, Math.floor((sides[side] * share) / 100 / step) * step];
    }));
    if (!expandPlan(size, unit, scaled, limits).problem) return scaled;
  }
  return null;
}
