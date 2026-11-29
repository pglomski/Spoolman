import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('./config', () => ({ API_BASE: 'http://spoolman.test/api/v1' }));

import { HttpError } from './http';
import { sendLabelPng } from './labelPrint';

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('sendLabelPng', () => {
	it('posts the raw PNG to /print/label', async () => {
		const fetch = vi.fn(async () => Response.json({ message: 'Label sent to the printer.' }));
		vi.stubGlobal('fetch', fetch);
		await sendLabelPng(PNG);
		expect(fetch).toHaveBeenCalledOnce();
		const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
		expect(url).toBe('http://spoolman.test/api/v1/print/label');
		expect(init.method).toBe('POST');
		expect(new Headers(init.headers).get('Content-Type')).toBe('image/png');
		expect(init.body).toBe(PNG);
	});

	it("surfaces the bridge's message and status", async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => Response.json({ message: 'Loaded stock is 4 x 6' }, { status: 409 }))
		);
		const err = await sendLabelPng(PNG).catch((e: unknown) => e);
		expect(err).toBeInstanceOf(HttpError);
		expect((err as HttpError).status).toBe(409);
		expect((err as HttpError).message).toBe('Loaded stock is 4 x 6');
	});

	it('falls back to the status when the error has no JSON body', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('bad gateway', { status: 502 }))
		);
		await expect(sendLabelPng(PNG)).rejects.toThrow('POST /print/label → 502');
	});
});
