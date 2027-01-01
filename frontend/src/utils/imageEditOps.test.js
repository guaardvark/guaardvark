import { describe, it, expect } from 'vitest';
import {
  cropFromPercent, cropIsAvailable, cropRatio, cropRectFromOperations, cropToPercent, CROP_SHAPES, expandPlan,
  fitScale, fitSides, sizeCrop, startingCrop,
} from './imageEditOps';

describe('cropIsAvailable', () => {
  it('is available with no edits or with crops only', () => {
    expect(cropIsAvailable([])).toBe(true);
    expect(cropIsAvailable(undefined)).toBe(true);
    expect(cropIsAvailable([{ type: 'crop', x: 0, y: 0, width: 10, height: 10 }])).toBe(true);
  });

  it('is not available once a rotate or flip has been applied', () => {
    expect(cropIsAvailable([{ type: 'rotate', angle: 90 }])).toBe(false);
    expect(cropIsAvailable([{ type: 'flip', direction: 'vertical' }])).toBe(false);
    expect(cropIsAvailable([{ type: 'crop', x: 0, y: 0, width: 10, height: 10 }, { type: 'rotate', angle: -90 }])).toBe(false);
  });
});

describe('cropRectFromOperations', () => {
  it('is null with no crop applied', () => {
    expect(cropRectFromOperations([])).toBeNull();
    expect(cropRectFromOperations([{ type: 'rotate', angle: 90 }])).toBeNull();
    expect(cropRectFromOperations(undefined)).toBeNull();
  });

  it('shows the region a crop keeps', () => {
    const ops = [{ type: 'crop', x: 10, y: 20, width: 300, height: 200, unit: 'px' }];
    expect(cropRectFromOperations(ops)).toEqual({ x: 10, y: 20, width: 300, height: 200 });
  });

  it('offsets a second crop by the first, as the backend applies them in order', () => {
    const ops = [
      { type: 'crop', x: 10, y: 20, width: 300, height: 200, unit: 'px' },
      { type: 'flip', direction: 'horizontal' },
      { type: 'crop', x: 5, y: 5, width: 100, height: 50, unit: 'px' },
    ];
    expect(cropRectFromOperations(ops)).toEqual({ x: 15, y: 25, width: 100, height: 50 });
  });

  it('restores the earlier region when the last crop is undone', () => {
    const ops = [
      { type: 'crop', x: 10, y: 20, width: 300, height: 200, unit: 'px' },
      { type: 'crop', x: 5, y: 5, width: 100, height: 50, unit: 'px' },
    ];
    expect(cropRectFromOperations(ops.slice(0, -1))).toEqual({ x: 10, y: 20, width: 300, height: 200 });
    expect(cropRectFromOperations(ops.slice(0, -2))).toBeNull();
  });
});

describe('fitScale', () => {
  it('never enlarges', () => {
    expect(fitScale(100, 100, 2000, 2000)).toBe(1);
  });

  it('fits the wider side within 90% of the viewport width', () => {
    expect(fitScale(1800, 100, 1000, 2000)).toBeCloseTo(0.5);
  });

  it('fits the taller side within the viewport minus the toolbar', () => {
    expect(fitScale(100, 1052, 2000, 578)).toBeCloseTo(0.5);
  });

  it('is 1 for an empty region', () => {
    expect(fitScale(0, 0, 1000, 1000)).toBe(1);
  });
});

describe('crop shapes', () => {
  it('starts each shape as the largest that fits, inside the photo', () => {
    expect(startingCrop('free', 4000, 3000)).toEqual({ x: 400, y: 300, width: 3200, height: 2400 });
    expect(startingCrop('1:1', 4000, 3000)).toEqual({ x: 500, y: 0, width: 3000, height: 3000 });
    expect(startingCrop('16:9', 4000, 3000)).toEqual({ x: 0, y: 375, width: 4000, height: 2250 });
    expect(startingCrop('9:16', 4000, 3000)).toEqual({ x: 1156, y: 0, width: 1688, height: 3000 });
  });

  it('starts smaller than the photo when the shape is the photo\'s own', () => {
    expect(startingCrop('original', 4000, 3000)).toEqual({ x: 400, y: 300, width: 3200, height: 2400 });
    expect(startingCrop('4:3', 4000, 3000)).toEqual({ x: 400, y: 300, width: 3200, height: 2400 });
  });

  it('keeps every shape inside photos of odd sizes, within a pixel of its ratio', () => {
    [[1365, 2047], [999, 333], [641, 640]].forEach(([w, h]) => {
      Object.keys(CROP_SHAPES).filter((s) => CROP_SHAPES[s]).forEach((shape) => {
        const c = startingCrop(shape, w, h);
        expect(c.x + c.width).toBeLessThanOrEqual(w);
        expect(c.y + c.height).toBeLessThanOrEqual(h);
        expect(Math.abs(c.width / cropRatio(shape, w, h) - c.height)).toBeLessThanOrEqual(1);
      });
    });
  });

  it('sets an exact size around the middle of the crop', () => {
    const rect = { x: 1000, y: 1000, width: 1000, height: 1000 };
    expect(sizeCrop(rect, 'width', 1080, 4000, 3000)).toEqual({ x: 960, y: 1000, width: 1080, height: 1000 });
    expect(sizeCrop(rect, 'width', 1920, 4000, 3000, { ratio: 16 / 9 }))
      .toEqual({ x: 540, y: 960, width: 1920, height: 1080 });
    expect(sizeCrop(rect, 'height', 9000, 4000, 3000, { ratio: 1 })).toEqual({ x: 0, y: 0, width: 3000, height: 3000 });
    expect(sizeCrop(rect, 'width', 1, 4000, 3000, { minSide: 16 }).width).toBe(16);
  });

  it('comes back from percent as the same pixels', () => {
    const rect = { x: 123, y: 457, width: 1081, height: 607 };
    expect(cropFromPercent(cropToPercent(rect, 4032, 3024), 4032, 3024)).toEqual(rect);
  });
});

describe('expandPlan', () => {
  // The same table as EXPAND_CASES in backend/tests/services/test_image_edit_page.py.
  it.each([
    [[1000, 600], 'percent', [25, 25, 25, 25], [248, 248, 152, 152]],
    [[1920, 1080], 'percent', [10, 10, 10, 10], [192, 192, 112, 112]],
    [[2048, 1365], 'percent', [50, 50, 50, 50], [1024, 1024, 680, 680]],
    [[768, 1024], 'percent', [12.5, 0, 0, 0], [96, 0, 0, 0]],
    [[1024, 768], 'px', [384, 384, 0, 0], [384, 384, 0, 0]],
    [[1000, 600], 'px', [100, 7, 0, 0], [96, 0, 0, 0]],
  ])('%j by %s %j adds %j', ([width, height], unit, [left, right, top, bottom], [l, r, u, d]) => {
    const plan = expandPlan({ width, height }, unit, { left, right, top, bottom });
    expect(plan.added).toEqual({ left: l, right: r, top: u, bottom: d });
    expect([plan.width, plan.height]).toEqual([width + l + r, height + u + d]);
    expect(plan.problem).toBeNull();
  });

  it('says what the model cannot fill', () => {
    const none = { left: 0, right: 0, top: 0, bottom: 0 };
    expect(expandPlan({ width: 2048, height: 1365 }, 'percent', { ...none, left: 60 }).problem)
      .toEqual({ kind: 'side', side: 'left', max: 50 });
    expect(expandPlan({ width: 1360, height: 768 }, 'px', { ...none, left: 384, right: 384 }).problem.kind).toBe('wide');
    expect(expandPlan({ width: 512, height: 1024 }, 'px', { ...none, top: 384, bottom: 384 }).problem.kind).toBe('tall');
    expect(expandPlan({ width: 1000, height: 600 }, 'percent', { ...none, left: 0.1 }).problem.kind).toBe('none');
    expect(expandPlan({ width: 1360, height: 768 }, 'px', { ...none, left: 384, right: 384 }, { addsCanvas: false }).problem)
      .toBeNull();
  });

  it('scales a preset down to what the model can fill', () => {
    const wider = { left: 384, right: 384, top: 0, bottom: 0 };
    expect(fitSides({ width: 1024, height: 1024 }, 'px', wider)).toEqual(wider);
    const fitted = fitSides({ width: 1360, height: 768 }, 'px', wider);
    expect(fitted).toEqual({ left: 264, right: 264, top: 0, bottom: 0 });
    expect(expandPlan({ width: 1360, height: 768 }, 'px', fitted).problem).toBeNull();
    expect(fitSides({ width: 2000, height: 700 }, 'px', wider)).toBeNull();
  });
});
