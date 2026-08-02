import type { AvatarStatus, LiveState, PlaybackEventType, Product, VoiceProfile, VoiceStatus } from './types';

const jsonHeaders = {
  'Content-Type': 'application/json',
};

export async function fetchState(): Promise<LiveState> {
  const response = await fetch('/api/state');
  return response.json();
}

export async function fetchProducts(): Promise<{ products: Product[] }> {
  const response = await fetch('/api/products');
  return response.json();
}

export async function fetchAvatarStatus(): Promise<AvatarStatus> {
  const response = await fetch('/api/avatar-status');
  return response.json();
}

export async function fetchVoices(): Promise<VoiceStatus> {
  const response = await fetch('/api/voices');
  return response.json();
}

export async function setAvatarBackend(backend: string) {
  return control('/api/control/avatar-backend', { backend });
}

export async function setVoice(voiceId: string) {
  return control('/api/control/voice', { voice_id: voiceId });
}

export async function cloneVoice(payload: {
  label: string;
  source_path: string;
  start_seconds: number;
  duration_seconds: number;
  text?: string;
  model?: string;
}): Promise<VoiceProfile> {
  return control('/api/voices/clone', payload) as Promise<VoiceProfile>;
}

export async function saveProducts(products: Product[]) {
  const response = await fetch('/api/products', {
    method: 'PUT',
    headers: jsonHeaders,
    body: JSON.stringify({ products }),
  });
  return response.json();
}

export async function sendComment(user: string, text: string) {
  const response = await fetch('/api/comments', {
    method: 'POST',
    headers: jsonHeaders,
    body: JSON.stringify({ user, text }),
  });
  return response.json();
}

export async function control(path: string, body?: unknown) {
  const response = await fetch(path, {
    method: 'POST',
    headers: body !== undefined ? jsonHeaders : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.detail || payload.message || `Request failed: ${response.status}`);
  }
  return payload;
}

export async function reportPlaybackEvent(payload: {
  event: PlaybackEventType;
  segment_id: string;
  timeline_epoch: number;
  client_id: string;
  position_seconds: number;
}) {
  const response = await fetch('/api/playback/events', {
    method: 'POST',
    headers: jsonHeaders,
    body: JSON.stringify(payload),
    keepalive: payload.event === 'ended',
  });
  if (!response.ok) {
    throw new Error(`Playback event failed: ${response.status}`);
  }
}
