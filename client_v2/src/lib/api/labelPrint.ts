import { API_BASE } from './config';
import { HttpError } from './http';

// Send one rendered label to the label printer the backend is configured with
// (SPOOLMAN_LABEL_PRINT_URL). The backend forwards the PNG as-is; the bridge on
// the other side fits it to the loaded stock and prints it, and its error text
// (wrong roll loaded, printer offline) comes back in `message`.

const PATH = '/print/label';

export async function sendLabelPng(png: Uint8Array, signal?: AbortSignal): Promise<void> {
	const res = await fetch(API_BASE + PATH, {
		method: 'POST',
		headers: { 'Content-Type': 'image/png' },
		body: png as BodyInit,
		signal
	});
	if (res.ok) return;
	let message = '';
	try {
		const body = (await res.json()) as { message?: unknown };
		if (typeof body.message === 'string') message = body.message;
	} catch {
		/* no JSON body */
	}
	throw new HttpError(message || `POST ${PATH} → ${res.status}`, res.status);
}
