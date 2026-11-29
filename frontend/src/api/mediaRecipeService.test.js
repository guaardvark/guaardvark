import { describe, it, expect, vi, afterEach } from 'vitest';
import { regenerateMedia } from './mediaRecipeService';

const respond = (status, body) => vi.fn().mockResolvedValue({
  ok: status < 400,
  status,
  json: () => Promise.resolve(body),
});

describe('regenerateMedia', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('returns the queued item', async () => {
    vi.stubGlobal('fetch', respond(201, { success: true, queue: 'image', batch_id: 'b1', page: '/batch-images' }));
    await expect(regenerateMedia({ document_id: 3 })).resolves.toMatchObject({ queue: 'image', batch_id: 'b1' });
  });

  it('keeps the failure record and the install page of a refusal', async () => {
    const failure = { kind: 'model_not_installed', label: 'Model not installed', message: 'Krea 2 is not installed.', action: 'Open Manage Image Models and install it.' };
    vi.stubGlobal('fetch', respond(409, {
      success: false, error: 'Krea 2 is not installed.', failure, install: { queue: 'image', page: '/batch-images?models=1' },
    }));
    const err = await regenerateMedia({ document_id: 3 }).catch((e) => e);
    expect(err.message).toBe('Krea 2 is not installed.');
    expect(err.failure).toEqual(failure);
    expect(err.install).toEqual({ queue: 'image', page: '/batch-images?models=1' });
  });

  it('a refusal without a record has none', async () => {
    vi.stubGlobal('fetch', respond(400, { success: false, error: 'Name a document_id, or a batch_id and item_id.' }));
    const err = await regenerateMedia({}).catch((e) => e);
    expect(err.failure).toBeNull();
    expect(err.install).toBeNull();
  });
});
