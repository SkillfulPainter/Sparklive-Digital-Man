export type PriceTier = {
  name: string;
  badge: string;
  credits: string;
  notes: string[];
};

export type Product = {
  id: string;
  name: string;
  category: string;
  summary: string;
  detail: string;
  highlights: string[];
  use_cases: string[];
  audience: string[];
  price_tiers: PriceTier[];
  cta: string;
  talk_minutes: number;
  talk_style: string;
};

export type ViewerComment = {
  id: string;
  user: string;
  text: string;
  created_at: string;
};

export type DirectorPlan = {
  markdown: string;
};

export type LiveSegment = {
  id: string;
  product_id: string;
  speaker: 'host';
  subtitle: string;
  spoken_text: string;
  audio_url: string;
  duration_seconds: number;
  created_at: string;
  gesture: string;
  energy: string;
  director_note: string;
  tts_provider: string;
  avatar_video_url: string;
  avatar_backend: string;
  timeline_epoch: number;
  sequence: number;
};

export type LiveState = {
  running: boolean;
  paused: boolean;
  current_product_id: string;
  current_product_name: string;
  product_index: number;
  product_elapsed_seconds: number;
  product_remaining_seconds: number;
  viewer_count: number;
  comment_count: number;
  last_director_note: string;
  last_host_line: string;
  last_subtitle: string;
  next_audience_in_seconds: number;
  latest_segment: LiveSegment | null;
  queue_depth: number;
  generation_stats: Record<string, number>;
  recent_comments: ViewerComment[];
  current_plan: DirectorPlan | null;
  timeline_epoch: number;
  playback_state: 'playing' | 'paused';
  producer_state: 'running' | 'buffer_full' | 'stopped';
  buffered_seconds: number;
  buffer_target_seconds: number;
  current_segment_id: string;
  current_segment_position_seconds: number;
  upcoming_segments: LiveSegment[];
  playback_controlled: boolean;
};

export type PlaybackEventType = 'started' | 'position' | 'ended';

export type VoiceProfile = {
  id: string;
  label: string;
  voice: string;
  model: string;
  source_path: string;
  sample_path: string;
  transcript: string;
  cloned: boolean;
  system: boolean;
  created_at: string;
};

export type VoiceStatus = {
  active_voice_id: string;
  active_voice: VoiceProfile | null;
  voices: VoiceProfile[];
};

export type AvatarStatus = {
  enabled: boolean;
  configured_backend: string;
  selected_backend: string;
  backend_candidates: string[];
  studio_root: string;
  studio_python_ready: boolean;
  studio_src_ready: boolean;
  portrait_image: string;
  portrait_ready: boolean;
  flashhead_ready: boolean;
  flashhead_missing: string[];
  musetalk_ready: boolean;
  musetalk_missing: string[];
  live2d_ready: boolean;
  live2d_missing: string[];
  flashhead_sample_steps: number;
  browser_video_ready: boolean;
};
