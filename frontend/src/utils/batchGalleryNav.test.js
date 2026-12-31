import { describe, expect, it } from 'vitest';
import { neighbourBatch } from './batchGalleryNav';

const job = (batch_id, status = 'completed', completed_images = 1) => ({ batch_id, status, completed_images });

describe('neighbourBatch', () => {
  const history = [job('A'), job('B'), job('C')];

  it('steps to the next and previous listed job', () => {
    expect(neighbourBatch(history, 'B', 1).batch_id).toBe('C');
    expect(neighbourBatch(history, 'B', -1).batch_id).toBe('A');
  });

  it('has nothing past either end of the list', () => {
    expect(neighbourBatch(history, 'C', 1)).toBeNull();
    expect(neighbourBatch(history, 'A', -1)).toBeNull();
  });

  it('skips jobs without images', () => {
    const h = [job('A'), job('B', 'completed', 0), job('C', 'queued', 0), job('D', 'error', 0), job('E')];
    expect(neighbourBatch(h, 'A', 1).batch_id).toBe('E');
    expect(neighbourBatch(h, 'E', -1).batch_id).toBe('A');
  });

  it('goes back into a job that is still rendering or was stopped', () => {
    const h = [job('A', 'running', 2), job('B'), job('C', 'cancelled', 3), job('D')];
    expect(neighbourBatch(h, 'A', 1).batch_id).toBe('B');
    expect(neighbourBatch(h, 'B', -1).batch_id).toBe('A');
    expect(neighbourBatch(h, 'D', -1).batch_id).toBe('C');
  });

  it('does nothing when the open job is not listed', () => {
    expect(neighbourBatch(history, 'Z', 1)).toBeNull();
    expect(neighbourBatch(history, null, 1)).toBeNull();
    expect(neighbourBatch(undefined, 'A', 1)).toBeNull();
  });
});
