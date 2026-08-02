import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  ArrowLeftRight,
  Bot,
  Check,
  Mic,
  MicOff,
  Pause,
  Play,
  Save,
  Settings2,
  Sparkles,
  Users,
  Wand2,
} from 'lucide-react';
import {
  control,
  fetchAvatarStatus,
  fetchProducts,
  fetchState,
  fetchVoices,
  reportPlaybackEvent,
  saveProducts,
  sendComment,
  setAvatarBackend,
  setVoice,
} from './api';
import { Live2dStage } from './Live2dStage';
import type { AvatarStatus, LiveSegment, LiveState, PlaybackEventType, Product, PriceTier, VoiceStatus } from './types';

type PageName = 'live' | 'admin';

function usePageName(): [PageName, (next: PageName) => void] {
  const get = () => (window.location.pathname.startsWith('/admin') ? 'admin' : 'live') as PageName;
  const [page, setPage] = useState<PageName>(get);
  useEffect(() => {
    const onPop = () => setPage(get());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  const navigate = useCallback((next: PageName) => {
    const nextPath = next === 'admin' ? '/admin' : '/';
    window.history.pushState({}, '', nextPath);
    setPage(next);
  }, []);
  return [page, navigate];
}

function formatSeconds(value: number) {
  const total = Math.max(0, Math.round(value));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}

function compactPath(path: string) {
  const parts = path.replace(/\\/g, '/').split('/').filter(Boolean);
  return parts.slice(-2).join('/') || path;
}

function getPlaybackClientId() {
  const storageKey = 'sparklive-playback-client';
  const existing = window.sessionStorage.getItem(storageKey);
  if (existing) {
    return existing;
  }
  const clientId = window.crypto.randomUUID();
  window.sessionStorage.setItem(storageKey, clientId);
  return clientId;
}

function slugifyProductName(value: string, index: number) {
  const slug = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug || `product-${index + 1}`;
}

function productsToMarkdown(products: Product[]) {
  return products
    .map((product) => {
      const lines = [
        `# ${product.name || '新商品'}`,
        '',
        `- ID：${product.id}`,
        `- 分类：${product.category}`,
        `- 一句话概括：${product.summary}`,
        `- 讲解时长：${product.talk_minutes} 分钟`,
        `- 收口话术：${product.cta}`,
        `- 讲解风格：${product.talk_style}`,
        '',
        '## 详细介绍',
        product.detail,
        '',
        '## 卖点',
        ...(product.highlights.length ? product.highlights.map((item) => `- ${item}`) : ['- ']),
        '',
        '## 适用场景',
        ...(product.use_cases.length ? product.use_cases.map((item) => `- ${item}`) : ['- ']),
        '',
        '## 适用人群',
        ...(product.audience.length ? product.audience.map((item) => `- ${item}`) : ['- ']),
      ];
      if (product.price_tiers.length > 0) {
        lines.push('', '## 价格/档位');
        product.price_tiers.forEach((tier) => {
          lines.push(
            '',
            `### ${tier.name}`,
            `- 标签：${tier.badge}`,
            `- 额度：${tier.credits}`,
            ...tier.notes.map((note) => `- ${note}`),
          );
        });
      }
      return lines.join('\n').trim();
    })
    .join('\n\n---\n\n');
}

function parseMarkdownList(lines: string[]) {
  return lines
    .map((line) => line.trim().replace(/^[-*]\s+/, '').trim())
    .filter(Boolean);
}

function readMetaValue(lines: string[], labels: string[]) {
  for (const line of lines) {
    const clean = line.trim().replace(/^[-*]\s+/, '');
    for (const label of labels) {
      const match = clean.match(new RegExp(`^${label}\\s*[：:]\\s*(.+)$`));
      if (match?.[1]) {
        return match[1].trim();
      }
    }
  }
  return '';
}

function markdownToProducts(markdown: string): Product[] {
  const blocks: Array<{ title: string; body: string[] }> = [];
  let current: { title: string; body: string[] } | null = null;
  markdown.split(/\r?\n/).forEach((rawLine) => {
    const title = rawLine.match(/^#\s+(.+)$/);
    if (title) {
      if (current) {
        blocks.push(current);
      }
      current = { title: title[1].trim(), body: [] };
      return;
    }
    if (current) {
      current.body.push(rawLine);
    }
  });
  if (current) {
    blocks.push(current);
  }

  return blocks
    .map((block, index) => {
      const sections = new Map<string, string[]>();
      const meta: string[] = [];
      let section = '';
      block.body.forEach((line) => {
        const heading = line.match(/^##\s+(.+)$/);
        if (heading) {
          section = heading[1].trim();
          sections.set(section, []);
          return;
        }
        if (section) {
          sections.get(section)?.push(line);
        } else {
          meta.push(line);
        }
      });

      const sectionLines = (keywords: string[]) => {
        for (const [name, lines] of sections) {
          if (keywords.some((keyword) => name.includes(keyword))) {
            return lines;
          }
        }
        return [];
      };

      const detailLines = sectionLines(['详细', '介绍']);
      const detail = detailLines.map((line) => line.trim()).filter(Boolean).join('\n');
      const highlights = parseMarkdownList(sectionLines(['卖点', '亮点']));
      const useCases = parseMarkdownList(sectionLines(['场景', '用途']));
      const audience = parseMarkdownList(sectionLines(['人群', '受众']));
      const priceLines = sectionLines(['价格', '档位']);
      const priceTiers: PriceTier[] = [];
      let tier: PriceTier | null = null;
      priceLines.forEach((line) => {
        const tierTitle = line.match(/^###\s+(.+)$/);
        if (tierTitle) {
          if (tier) {
            priceTiers.push(tier);
          }
          tier = { name: tierTitle[1].trim(), badge: '', credits: '', notes: [] };
          return;
        }
        if (!tier) {
          return;
        }
        const value = line.trim().replace(/^[-*]\s+/, '');
        const badge = value.match(/^标签\s*[：:]\s*(.+)$/);
        const credits = value.match(/^额度\s*[：:]\s*(.+)$/);
        if (badge?.[1]) {
          tier.badge = badge[1].trim();
        } else if (credits?.[1]) {
          tier.credits = credits[1].trim();
        } else if (value) {
          tier.notes.push(value);
        }
      });
      if (tier) {
        priceTiers.push(tier);
      }

      const summary =
        readMetaValue(meta, ['一句话概括', '概括', '摘要', 'summary']) ||
        detail.split(/\n+/)[0] ||
        highlights[0] ||
        block.title;
      const talkMinutes = Number.parseInt(readMetaValue(meta, ['讲解时长', '时长', 'talk_minutes']), 10);
      return {
        id: readMetaValue(meta, ['ID', 'id']) || slugifyProductName(block.title, index),
        name: block.title,
        category: readMetaValue(meta, ['分类', 'category']) || '未分类',
        summary,
        detail: detail || summary,
        highlights,
        use_cases: useCases,
        audience,
        price_tiers: priceTiers,
        cta: readMetaValue(meta, ['收口话术', 'cta']),
        talk_minutes: Number.isFinite(talkMinutes) ? Math.max(1, Math.min(60, talkMinutes)) : 15,
        talk_style: readMetaValue(meta, ['讲解风格', '风格', 'talk_style']),
      };
    })
    .filter((product) => product.name.trim() && product.detail.trim());
}

const LIVE2D_BACKENDS = new Set(['flashhead', 'musetalk', 'live2d', 'auto', 'mock']);

function getBackendLabel(backend: string) {
  switch (backend) {
    case 'flashhead':
      return 'FlashHead';
    case 'musetalk':
      return 'MuseTalk';
    case 'live2d':
      return 'Live2D';
    case 'auto':
      return 'Auto';
    case 'mock':
      return 'Mock';
    default:
      return backend || 'unknown';
  }
}

function isLive2dBackend(backend: string) {
  return backend === 'live2d' || backend === 'mock';
}

function useLiveSocket() {
  const [state, setState] = useState<LiveState | null>(null);
  const [segments, setSegments] = useState<LiveSegment[]>([]);
  const [upcomingSegments, setUpcomingSegments] = useState<LiveSegment[]>([]);
  const [comments, setComments] = useState<string[]>([]);
  const [timelineEpoch, setTimelineEpoch] = useState(0);
  const seenSegmentIdsRef = useRef<Set<string>>(new Set());
  const timelineEpochRef = useRef(0);

  const resetTimeline = useCallback((nextEpoch: number) => {
    if (nextEpoch <= timelineEpochRef.current) {
      return;
    }
    timelineEpochRef.current = nextEpoch;
    seenSegmentIdsRef.current.clear();
    setSegments([]);
    setUpcomingSegments([]);
    setTimelineEpoch(nextEpoch);
  }, []);

  const appendUpcomingSegment = useCallback((segment: LiveSegment) => {
    if (segment.timeline_epoch < timelineEpochRef.current) {
      return;
    }
    if (segment.timeline_epoch > timelineEpochRef.current) {
      resetTimeline(segment.timeline_epoch);
    }
    setUpcomingSegments((current) => {
      if (current.some((item) => item.id === segment.id)) {
        return current;
      }
      return [...current, segment].slice(-6);
    });
  }, [resetTimeline]);

  const appendSegment = useCallback((segment: LiveSegment) => {
    if (segment.timeline_epoch < timelineEpochRef.current) {
      return;
    }
    if (segment.timeline_epoch > timelineEpochRef.current) {
      resetTimeline(segment.timeline_epoch);
    }
    if (seenSegmentIdsRef.current.has(segment.id)) {
      return;
    }
    seenSegmentIdsRef.current.add(segment.id);
    setSegments((current) => [...current.slice(-7), segment]);
  }, [resetTimeline]);

  useEffect(() => {
    let closed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let reconnectAttempts = 0;
    fetchState()
      .then((snapshot) => {
        if (!closed) {
          resetTimeline(snapshot.timeline_epoch);
          setState(snapshot);
          setUpcomingSegments(snapshot.upcoming_segments ?? []);
          if (snapshot.latest_segment) {
            appendSegment(snapshot.latest_segment);
          }
        }
      })
      .catch(() => undefined);

    const handleMessage = (event: MessageEvent<string>) => {
      const payload = JSON.parse(event.data);
      if (payload.type === 'state') {
        resetTimeline(payload.payload.timeline_epoch ?? 0);
        setState(payload.payload);
        setUpcomingSegments(payload.payload.upcoming_segments ?? []);
      }
      if (payload.type === 'segment') {
        const segment = payload.payload as LiveSegment;
        appendSegment(segment);
        setUpcomingSegments((current) => current.filter((item) => item.id !== segment.id));
      }
      if (payload.type === 'segment_ready') {
        appendUpcomingSegment(payload.payload as LiveSegment);
      }
      if (payload.type === 'comment') {
        const comment = payload.payload as { user: string; text: string };
        setComments((current) => [...current.slice(-8), `${comment.user}: ${comment.text}`]);
      }
      if (payload.type === 'timeline_reset') {
        resetTimeline(payload.payload.timeline_epoch ?? 0);
      }
    };

    const connect = () => {
      if (closed) {
        return;
      }
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      socket = new WebSocket(`${protocol}//${window.location.host}/ws/live`);
      socket.onopen = () => {
        reconnectAttempts = 0;
      };
      socket.onmessage = handleMessage;
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (closed) {
          return;
        }
        reconnectAttempts += 1;
        reconnectTimer = window.setTimeout(connect, Math.min(5000, 500 * 2 ** reconnectAttempts));
      };
    };
    connect();
    return () => {
      closed = true;
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      socket?.close();
    };
  }, [appendSegment, appendUpcomingSegment, resetTimeline]);
  return { state, segments, upcomingSegments, comments, setComments, timelineEpoch };
}

function useAvatarStatus() {
  const [avatarStatus, setAvatarStatus] = useState<AvatarStatus | null>(null);
  const [backendBusy, setBackendBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const next = await fetchAvatarStatus();
      setAvatarStatus(next);
      return next;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, 10000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const switchBackend = useCallback(async (backend: string) => {
    if (backendBusy || !LIVE2D_BACKENDS.has(backend)) {
      return;
    }
    setBackendBusy(true);
    try {
      await setAvatarBackend(backend);
      await refresh();
    } finally {
      setBackendBusy(false);
    }
  }, [backendBusy, refresh]);

  return { avatarStatus, refresh, switchBackend, backendBusy };
}

function useVoiceStatus() {
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus | null>(null);
  const [voiceBusy, setVoiceBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const next = await fetchVoices();
      setVoiceStatus(next);
      return next;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const switchVoice = useCallback(async (voiceId: string) => {
    setVoiceBusy(true);
    try {
      await setVoice(voiceId);
      await refresh();
    } finally {
      setVoiceBusy(false);
    }
  }, [refresh]);

  return { voiceStatus, refresh, switchVoice, voiceBusy };
}

function VoicePicker({
  voiceStatus,
  busy,
  onChange,
}: {
  voiceStatus: VoiceStatus | null;
  busy: boolean;
  onChange: (voiceId: string) => void;
}) {
  const voices = voiceStatus?.voices ?? [];
  const activeVoiceId = voiceStatus?.active_voice_id ?? '';
  return (
    <label className="select-field">
      <span>主播音色</span>
      <select
        value={activeVoiceId}
        onChange={(event) => onChange(event.target.value)}
        disabled={busy || voices.length === 0}
      >
        {voices.length === 0 ? <option value="">检测中</option> : null}
        {voices.map((voice) => (
          <option key={voice.id} value={voice.id}>
            {voice.label}{voice.cloned ? ' · 复刻' : ''}
          </option>
        ))}
      </select>
    </label>
  );
}

type PlaybackReporter = (event: PlaybackEventType, segment: LiveSegment, positionSeconds: number) => void;

function usePlaybackQueue(
  onSubtitle: (subtitle: string) => void,
  onVideoSegment: (segment: LiveSegment | null) => void,
  onPlaybackEvent: PlaybackReporter,
  videoEnabled: boolean,
) {
  const [soundEnabled, setSoundEnabled] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [mouth, setMouth] = useState(0);
  const [playbackPaused, setPlaybackPaused] = useState(false);
  const queueRef = useRef<LiveSegment[]>([]);
  const currentRef = useRef<HTMLAudioElement | null>(null);
  const currentVideoRef = useRef<LiveSegment | null>(null);
  const currentSegmentRef = useRef<LiveSegment | null>(null);
  const soundEnabledRef = useRef(false);
  const playbackPausedRef = useRef(false);
  const busyRef = useRef(false);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const animationRef = useRef<number | null>(null);
  const timerRef = useRef<number | null>(null);
  const timerDeadlineRef = useRef<number | null>(null);
  const pausedTimerRemainingRef = useRef<number | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const synthRef = useRef<SpeechSynthesisUtterance | null>(null);
  const queuedIdsRef = useRef<Set<string>>(new Set());
  const playedIdsRef = useRef<Set<string>>(new Set());
  const preloadedMediaRef = useRef<Map<string, HTMLMediaElement>>(new Map());

  useEffect(() => {
    soundEnabledRef.current = soundEnabled;
    if (currentRef.current) {
      currentRef.current.muted = !soundEnabled;
    }
  }, [soundEnabled]);

  const clearFinishTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    timerDeadlineRef.current = null;
  }, []);

  const stopMeter = useCallback(() => {
    if (animationRef.current !== null) {
      cancelAnimationFrame(animationRef.current);
      animationRef.current = null;
    }
    setMouth(0);
  }, []);

  const releasePreloadedMedia = useCallback((segmentId: string) => {
    const media = preloadedMediaRef.current.get(segmentId);
    if (!media) {
      return;
    }
    media.pause();
    media.removeAttribute('src');
    media.load();
    preloadedMediaRef.current.delete(segmentId);
  }, []);

  const preloadSegment = useCallback((segment: LiveSegment) => {
    if (segment.avatar_video_url) {
      return;
    }
    if (preloadedMediaRef.current.has(segment.id)) {
      return;
    }
    const source = segment.avatar_video_url || segment.audio_url;
    if (!source) {
      return;
    }
    const media = segment.avatar_video_url ? document.createElement('video') : new Audio();
    media.preload = 'auto';
    media.muted = true;
    media.src = source;
    media.load();
    preloadedMediaRef.current.set(segment.id, media);
    while (preloadedMediaRef.current.size > 6) {
      const oldestId = preloadedMediaRef.current.keys().next().value as string | undefined;
      if (!oldestId) {
        break;
      }
      releasePreloadedMedia(oldestId);
    }
  }, [releasePreloadedMedia]);

  const finishCurrent = useCallback((options: { keepVideo?: boolean } = {}) => {
    const finishedSegmentId = currentSegmentRef.current?.id;
    clearFinishTimer();
    pausedTimerRemainingRef.current = null;
    currentRef.current = null;
    currentVideoRef.current = null;
    currentSegmentRef.current = null;
    busyRef.current = false;
    setSpeaking(false);
    stopMeter();
    onSubtitle('');
    if (!options.keepVideo) {
      onVideoSegment(null);
    }
    if (finishedSegmentId) {
      releasePreloadedMedia(finishedSegmentId);
    }
    if (!playbackPausedRef.current) {
      void pumpRef.current();
    }
  }, [clearFinishTimer, onSubtitle, onVideoSegment, releasePreloadedMedia, stopMeter]);

  const startSyntheticMouth = useCallback(() => {
    const startedAt = performance.now();
    const animateSyntheticMouth = () => {
      const elapsed = (performance.now() - startedAt) / 1000;
      setMouth(0.18 + Math.abs(Math.sin(elapsed * 10.5)) * 0.72);
      animationRef.current = requestAnimationFrame(animateSyntheticMouth);
    };
    animateSyntheticMouth();
  }, []);

  const finishByDuration = useCallback((segment: LiveSegment, remainingMs?: number) => {
    const durationMs = remainingMs ?? Math.max(1800, Math.round((segment.duration_seconds || 4) * 1000));
    timerDeadlineRef.current = performance.now() + durationMs;
    pausedTimerRemainingRef.current = null;
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      timerDeadlineRef.current = null;
      onPlaybackEvent('ended', segment, segment.duration_seconds);
      finishCurrent();
    }, durationMs);
  }, [finishCurrent, onPlaybackEvent]);

  const pump = useCallback(async () => {
    if (playbackPausedRef.current || busyRef.current || currentRef.current || queueRef.current.length === 0) {
      return;
    }
    const segment = queueRef.current.shift()!;
    queuedIdsRef.current.delete(segment.id);
    playedIdsRef.current.add(segment.id);
    currentSegmentRef.current = segment;
    onSubtitle(segment.subtitle);
    busyRef.current = true;
    if (videoEnabled && segment.avatar_video_url) {
      currentVideoRef.current = segment;
      onVideoSegment(segment);
      setSpeaking(true);
      return;
    }
    if (!segment.audio_url) {
      setSpeaking(true);
      if (!soundEnabledRef.current) {
        onPlaybackEvent('started', segment, 0);
        startSyntheticMouth();
        finishByDuration(segment);
        return;
      }
      const utterance = new SpeechSynthesisUtterance(segment.spoken_text);
      utterance.lang = 'zh-CN';
      utterance.rate = 1.02;
      utterance.pitch = 1.0;
      const voices = window.speechSynthesis.getVoices();
      const zhVoice = voices.find((voice) => voice.lang.toLowerCase().startsWith('zh')) ?? voices[0];
      if (zhVoice) {
        utterance.voice = zhVoice;
      }
      synthRef.current = utterance;
      onPlaybackEvent('started', segment, 0);
      startSyntheticMouth();
      utterance.onend = () => {
        synthRef.current = null;
        onPlaybackEvent('ended', segment, segment.duration_seconds);
        finishCurrent();
      };
      utterance.onerror = () => {
        synthRef.current = null;
        finishCurrent();
      };
      window.speechSynthesis.speak(utterance);
      return;
    }
    const audio = new Audio(segment.audio_url);
    audio.preload = 'auto';
    audio.muted = !soundEnabledRef.current;
    audioRefCurrent(audio, currentRef);
    setSpeaking(true);
    let lastPositionReportAt = 0;
    try {
      if (soundEnabledRef.current) {
        const audioContext = audioContextRef.current ?? new AudioContext();
        audioContextRef.current = audioContext;
        await audioContext.resume();
        const source = audioContext.createMediaElementSource(audio);
        const analyser = audioContext.createAnalyser();
        analyser.fftSize = 128;
        source.connect(analyser);
        analyser.connect(audioContext.destination);
        analyserRef.current = analyser;
        const frame = () => {
          const buffer = new Uint8Array(analyser.frequencyBinCount);
          analyser.getByteFrequencyData(buffer);
          const average = buffer.reduce((sum, value) => sum + value, 0) / buffer.length / 255;
          setMouth(Math.min(1, Math.max(0.05, average * 1.8)));
          animationRef.current = requestAnimationFrame(frame);
        };
        frame();
      } else {
        startSyntheticMouth();
      }
      audio.onended = () => {
        onPlaybackEvent('ended', segment, audio.duration || segment.duration_seconds);
        finishCurrent();
      };
      audio.onerror = () => {
        finishCurrent();
      };
      audio.onplaying = () => {
        onPlaybackEvent('started', segment, audio.currentTime);
      };
      audio.ontimeupdate = () => {
        const now = performance.now();
        if (now - lastPositionReportAt >= 2000) {
          lastPositionReportAt = now;
          onPlaybackEvent('position', segment, audio.currentTime);
        }
      };
      await audio.play();
    } catch {
      onPlaybackEvent('started', segment, 0);
      startSyntheticMouth();
      finishByDuration(segment);
    }
  }, [finishByDuration, finishCurrent, onPlaybackEvent, onSubtitle, onVideoSegment, startSyntheticMouth, videoEnabled]);

  const pumpRef = useRef(pump);
  useEffect(() => {
    pumpRef.current = pump;
  }, [pump]);

  const enqueue = useCallback(
    (segment: LiveSegment) => {
      if (queuedIdsRef.current.has(segment.id) || playedIdsRef.current.has(segment.id)) {
        return;
      }
      queuedIdsRef.current.add(segment.id);
      queueRef.current = [...queueRef.current, segment].slice(-10);
      void pump();
    },
    [pump],
  );

  const toggleSound = useCallback(async () => {
    const next = !soundEnabledRef.current;
    soundEnabledRef.current = next;
    setSoundEnabled(next);
    if (currentRef.current) {
      currentRef.current.muted = !next;
    }
    if (next) {
      if (!audioContextRef.current) {
        audioContextRef.current = new AudioContext();
      }
      await audioContextRef.current.resume();
    }
  }, []);

  const pausePlayback = useCallback(() => {
    if (playbackPausedRef.current) {
      return {
        segmentId: currentSegmentRef.current?.id ?? '',
        positionSeconds: currentRef.current?.currentTime,
      };
    }
    playbackPausedRef.current = true;
    setPlaybackPaused(true);
    if (timerDeadlineRef.current !== null) {
      pausedTimerRemainingRef.current = Math.max(0, timerDeadlineRef.current - performance.now());
    }
    clearFinishTimer();
    const audio = currentRef.current;
    audio?.pause();
    if (synthRef.current) {
      window.speechSynthesis.pause();
    }
    stopMeter();
    setSpeaking(false);
    return {
      segmentId: currentSegmentRef.current?.id ?? '',
      positionSeconds: audio?.currentTime,
    };
  }, [clearFinishTimer, stopMeter]);

  const resumePlayback = useCallback(async () => {
    if (!playbackPausedRef.current) {
      return;
    }
    playbackPausedRef.current = false;
    setPlaybackPaused(false);
    if (pausedTimerRemainingRef.current !== null && currentSegmentRef.current) {
      const remainingMs = pausedTimerRemainingRef.current;
      setSpeaking(true);
      startSyntheticMouth();
      finishByDuration(currentSegmentRef.current, remainingMs);
      return;
    }
    if (currentRef.current) {
      setSpeaking(true);
      try {
        await currentRef.current.play();
      } catch {
        startSyntheticMouth();
        if (currentSegmentRef.current) {
          finishByDuration(currentSegmentRef.current);
        }
      }
      return;
    }
    if (synthRef.current) {
      setSpeaking(true);
      startSyntheticMouth();
      window.speechSynthesis.resume();
      return;
    }
    if (currentVideoRef.current) {
      setSpeaking(true);
      return;
    }
    void pumpRef.current();
  }, [finishByDuration, startSyntheticMouth]);

  const resetPlayback = useCallback(() => {
    queueRef.current = [];
    queuedIdsRef.current.clear();
    playedIdsRef.current.clear();
    if (currentRef.current) {
      currentRef.current.pause();
      currentRef.current = null;
    }
    if (synthRef.current) {
      window.speechSynthesis.cancel();
      synthRef.current = null;
    }
    clearFinishTimer();
    pausedTimerRemainingRef.current = null;
    currentVideoRef.current = null;
    currentSegmentRef.current = null;
    playbackPausedRef.current = false;
    setPlaybackPaused(false);
    busyRef.current = false;
    setSpeaking(false);
    stopMeter();
    onSubtitle('');
    onVideoSegment(null);
    for (const segmentId of [...preloadedMediaRef.current.keys()]) {
      releasePreloadedMedia(segmentId);
    }
  }, [clearFinishTimer, onSubtitle, onVideoSegment, releasePreloadedMedia, stopMeter]);

  const finishVideo = useCallback((segmentId: string) => {
    if (currentVideoRef.current?.id !== segmentId) {
      return;
    }
    finishCurrent({ keepVideo: true });
  }, [finishCurrent]);

  const abortCurrentVideo = useCallback(() => {
    const segment = currentVideoRef.current;
    if (!segment) {
      return;
    }
    clearFinishTimer();
    pausedTimerRemainingRef.current = null;
    releasePreloadedMedia(segment.id);
    currentVideoRef.current = null;
    currentSegmentRef.current = null;
    busyRef.current = false;
    setSpeaking(false);
    stopMeter();
    onSubtitle('');
    onVideoSegment(null);
    if (!playbackPausedRef.current) {
      void pumpRef.current();
    }
  }, [clearFinishTimer, onSubtitle, onVideoSegment, releasePreloadedMedia, stopMeter]);

  return {
    soundEnabled,
    toggleSound,
    speaking,
    mouth,
    playbackPaused,
    preloadSegment,
    enqueue,
    finishVideo,
    pausePlayback,
    resumePlayback,
    resetPlayback,
    abortCurrentVideo,
  };
}

function audioRefCurrent(audio: HTMLAudioElement, ref: React.MutableRefObject<HTMLAudioElement | null>) {
  ref.current = audio;
}

type AvatarVideoStageProps = {
  segment: LiveSegment | null;
  standbySegment: LiveSegment | null;
  soundEnabled: boolean;
  playbackPaused: boolean;
  initialPositionSeconds: number;
  onPlaying: (segmentId: string, seconds: number) => void;
  onEnded: (segmentId: string, completed: boolean) => void;
  onPosition: (segmentId: string, seconds: number) => void;
};

function AvatarVideoStage({
  segment,
  standbySegment,
  soundEnabled,
  playbackPaused,
  initialPositionSeconds,
  onPlaying,
  onEnded,
  onPosition,
}: AvatarVideoStageProps) {
  const [slots, setSlots] = useState<[LiveSegment | null, LiveSegment | null]>([null, null]);
  const [visibleSlot, setVisibleSlot] = useState(0);
  const [displayedSegmentId, setDisplayedSegmentId] = useState('');
  const videoRefs = useRef<[HTMLVideoElement | null, HTMLVideoElement | null]>([null, null]);
  const slotsRef = useRef<[LiveSegment | null, LiveSegment | null]>([null, null]);
  const visibleSlotRef = useRef(0);
  const requestedSegmentRef = useRef<LiveSegment | null>(null);
  const positionedIdsRef = useRef<Set<string>>(new Set());

  const assignSlot = useCallback((index: number, candidate: LiveSegment) => {
    if (slotsRef.current[index]?.id === candidate.id) {
      return;
    }
    const next: [LiveSegment | null, LiveSegment | null] = [...slotsRef.current];
    next[index] = candidate;
    slotsRef.current = next;
    setSlots(next);
  }, []);

  const preparePosition = useCallback((index: number, candidate: LiveSegment) => {
    const video = videoRefs.current[index];
    if (!video || positionedIdsRef.current.has(candidate.id)) {
      return;
    }
    const target = segment?.id === candidate.id ? initialPositionSeconds : 0;
    if (target > 0 && Number.isFinite(video.duration)) {
      video.currentTime = Math.min(target, video.duration || target);
    }
    positionedIdsRef.current.add(candidate.id);
  }, [initialPositionSeconds, segment?.id]);

  const startRequestedSlot = useCallback((index: number, candidate: LiveSegment) => {
    const video = videoRefs.current[index];
    if (!video || requestedSegmentRef.current?.id !== candidate.id || playbackPaused) {
      return;
    }
    preparePosition(index, candidate);
    video.muted = !soundEnabled;
    void video.play().catch(() => {
      video.muted = true;
      return video.play().catch(() => undefined);
    });
  }, [playbackPaused, preparePosition, soundEnabled]);

  useEffect(() => {
    requestedSegmentRef.current = segment?.avatar_video_url ? segment : null;
    if (!segment?.avatar_video_url) {
      return;
    }
    const existingIndex = slotsRef.current.findIndex((item) => item?.id === segment.id);
    if (existingIndex >= 0) {
      startRequestedSlot(existingIndex, segment);
      return;
    }
    const activeHasMedia = Boolean(slotsRef.current[visibleSlotRef.current]);
    const targetIndex = activeHasMedia ? 1 - visibleSlotRef.current : visibleSlotRef.current;
    assignSlot(targetIndex, segment);
  }, [assignSlot, segment, startRequestedSlot]);

  useEffect(() => {
    if (!standbySegment?.avatar_video_url || standbySegment.id === segment?.id) {
      return;
    }
    if (slotsRef.current.some((item) => item?.id === standbySegment.id)) {
      return;
    }
    const requestedId = requestedSegmentRef.current?.id;
    const targetIndex = [0, 1].find(
      (index) => index !== visibleSlotRef.current && slotsRef.current[index]?.id !== requestedId,
    );
    if (targetIndex !== undefined) {
      assignSlot(targetIndex, standbySegment);
    }
  }, [assignSlot, segment?.id, standbySegment, visibleSlot]);

  useEffect(() => {
    slots.forEach((candidate, index) => {
      const video = videoRefs.current[index];
      if (!video || !candidate) {
        return;
      }
      const isRequested = candidate.id === requestedSegmentRef.current?.id;
      video.muted = isRequested ? !soundEnabled : true;
      if (playbackPaused && isRequested) {
        video.pause();
        onPosition(candidate.id, video.currentTime);
      } else if (isRequested) {
        startRequestedSlot(index, candidate);
      }
    });
  }, [onPosition, playbackPaused, slots, soundEnabled, startRequestedSlot]);

  const handlePlaying = useCallback((index: number, candidate: LiveSegment) => {
    if (requestedSegmentRef.current?.id !== candidate.id) {
      return;
    }
    const previousIndex = visibleSlotRef.current;
    visibleSlotRef.current = index;
    setVisibleSlot(index);
    setDisplayedSegmentId(candidate.id);
    if (previousIndex !== index) {
      videoRefs.current[previousIndex]?.pause();
    }
    onPlaying(candidate.id, videoRefs.current[index]?.currentTime ?? 0);
  }, [onPlaying]);

  return (
    <div className="avatar-video-wrap">
      {slots.map((candidate, index) => (
        <video
          key={index}
          ref={(node) => { videoRefs.current[index] = node; }}
          className={`avatar-video deck ${candidate?.id === displayedSegmentId ? 'visible' : ''}`}
          src={candidate?.avatar_video_url || undefined}
          muted={candidate?.id === segment?.id ? !soundEnabled : true}
          playsInline
          preload="auto"
          onLoadedMetadata={() => candidate && preparePosition(index, candidate)}
          onLoadedData={() => candidate && startRequestedSlot(index, candidate)}
          onTimeUpdate={(event) => {
            if (candidate && candidate.id === requestedSegmentRef.current?.id) {
              onPosition(candidate.id, event.currentTarget.currentTime);
            }
          }}
          onPause={(event) => {
            if (candidate && candidate.id === requestedSegmentRef.current?.id) {
              onPosition(candidate.id, event.currentTarget.currentTime);
            }
          }}
          onPlaying={() => candidate && handlePlaying(index, candidate)}
          onEnded={() => candidate && candidate.id === requestedSegmentRef.current?.id && onEnded(candidate.id, true)}
          onError={() => candidate && candidate.id === requestedSegmentRef.current?.id && onEnded(candidate.id, false)}
        />
      ))}
      {segment?.avatar_video_url ? (
        <span className="avatar-backend-pill">{segment.avatar_backend || 'avatar'}</span>
      ) : null}
    </div>
  );
}

function LiveRoom() {
  const { state, segments, upcomingSegments, comments, setComments, timelineEpoch } = useLiveSocket();
  const { avatarStatus, switchBackend: switchAvatarBackend, backendBusy: avatarBusy } = useAvatarStatus();
  const { voiceStatus, switchVoice, voiceBusy } = useVoiceStatus();
  const [commentText, setCommentText] = useState('');
  const [userName, setUserName] = useState('观众A');
  const [notice, setNotice] = useState('');
  const [currentVideo, setCurrentVideo] = useState<LiveSegment | null>(null);
  const [controlBusy, setControlBusy] = useState(false);
  const videoPositionRef = useRef<{ segmentId: string; seconds: number }>({ segmentId: '', seconds: 0 });
  const currentVideoRef = useRef<LiveSegment | null>(null);
  const lastVideoPositionReportRef = useRef<{ segmentId: string; reportedAt: number }>({ segmentId: '', reportedAt: 0 });
  const playbackClientIdRef = useRef(getPlaybackClientId());
  const activeAvatarBackend = avatarStatus?.selected_backend || avatarStatus?.configured_backend || 'mock';
  const useLive2d = isLive2dBackend(activeAvatarBackend);
  const videoEnabled = !useLive2d;

  const handleSubtitle = useCallback((subtitle: string) => {
    setNotice(subtitle);
  }, []);

  const handleVideoSegment = useCallback((segment: LiveSegment | null) => {
    currentVideoRef.current = segment;
    setCurrentVideo(segment);
  }, []);

  const handlePlaybackEvent = useCallback<PlaybackReporter>((event, segment, positionSeconds) => {
    void reportPlaybackEvent({
      event,
      segment_id: segment.id,
      timeline_epoch: segment.timeline_epoch,
      client_id: playbackClientIdRef.current,
      position_seconds: Math.max(0, positionSeconds),
    }).catch(() => undefined);
  }, []);

  const {
    soundEnabled,
    toggleSound,
    speaking,
    mouth,
    playbackPaused,
    preloadSegment,
    enqueue,
    finishVideo,
    abortCurrentVideo,
    pausePlayback,
    resumePlayback,
    resetPlayback,
  } = usePlaybackQueue(handleSubtitle, handleVideoSegment, handlePlaybackEvent, videoEnabled);

  const paused = state?.paused ?? false;

  const trackVideoPosition = useCallback((segmentId: string, seconds: number) => {
    if (segmentId) {
      videoPositionRef.current = { segmentId, seconds };
      const segment = currentVideoRef.current;
      const now = performance.now();
      const lastReport = lastVideoPositionReportRef.current;
      if (segment?.id === segmentId && (lastReport.segmentId !== segmentId || now - lastReport.reportedAt >= 2000)) {
        lastVideoPositionReportRef.current = { segmentId, reportedAt: now };
        handlePlaybackEvent('position', segment, seconds);
      }
    }
  }, [handlePlaybackEvent]);

  const handleVideoPlaying = useCallback((segmentId: string, seconds: number) => {
    const segment = currentVideoRef.current;
    if (segment?.id === segmentId) {
      handlePlaybackEvent('started', segment, seconds);
    }
  }, [handlePlaybackEvent]);

  const handleVideoEnded = useCallback((segmentId: string, completed: boolean) => {
    const segment = currentVideoRef.current;
    if (completed && segment?.id === segmentId) {
      handlePlaybackEvent('ended', segment, segment.duration_seconds);
    }
    finishVideo(segmentId);
  }, [finishVideo, handlePlaybackEvent]);

  useEffect(() => {
    resetPlayback();
    videoPositionRef.current = { segmentId: '', seconds: 0 };
    lastVideoPositionReportRef.current = { segmentId: '', reportedAt: 0 };
  }, [resetPlayback, timelineEpoch]);

  useEffect(() => {
    if (videoEnabled) {
      return;
    }
    abortCurrentVideo();
    currentVideoRef.current = null;
    setCurrentVideo(null);
    videoPositionRef.current = { segmentId: '', seconds: 0 };
    lastVideoPositionReportRef.current = { segmentId: '', reportedAt: 0 };
  }, [abortCurrentVideo, videoEnabled]);

  useEffect(() => {
    if (paused) {
      pausePlayback();
    } else {
      void resumePlayback();
    }
  }, [pausePlayback, paused, resumePlayback]);

  useEffect(() => {
    segments.forEach(enqueue);
  }, [segments, enqueue]);

  useEffect(() => {
    upcomingSegments.forEach(preloadSegment);
  }, [preloadSegment, upcomingSegments]);

  useEffect(() => {
    if (!paused && state?.latest_segment) {
      setNotice(state.latest_segment.subtitle);
    }
  }, [paused, state?.latest_segment]);

  const pauseLive = useCallback(async () => {
    if (controlBusy) {
      return;
    }
    setControlBusy(true);
    const current = pausePlayback();
    const videoPosition = videoPositionRef.current;
    const positionSeconds = current.positionSeconds
      ?? (videoPosition.segmentId === current.segmentId ? videoPosition.seconds : undefined);
    try {
      await control('/api/control/pause', {
        segment_id: current.segmentId,
        position_seconds: positionSeconds,
        timeline_epoch: state?.timeline_epoch,
        client_id: playbackClientIdRef.current,
      });
    } catch {
      await resumePlayback();
      setNotice('暂停失败');
    } finally {
      setControlBusy(false);
    }
  }, [controlBusy, pausePlayback, resumePlayback, state?.timeline_epoch]);

  const resumeLive = useCallback(async () => {
    if (controlBusy) {
      return;
    }
    setControlBusy(true);
    try {
      await control('/api/control/resume');
      await resumePlayback();
    } catch {
      setNotice('继续失败');
    } finally {
      setControlBusy(false);
    }
  }, [controlBusy, resumePlayback]);

  const toggleLive = useCallback(async () => {
    if (paused) {
      await resumeLive();
      return;
    }
    await pauseLive();
  }, [pauseLive, paused, resumeLive]);

  const submitComment = useCallback(async () => {
    if (!commentText.trim()) {
      return;
    }
    await sendComment(userName, commentText.trim());
    setComments((current) => [...current, `${userName}: ${commentText.trim()}`].slice(-8));
    setCommentText('');
  }, [commentText, userName, setComments]);

  const selectAvatarBackend = useCallback(async (backend: string) => {
    await switchAvatarBackend(backend);
  }, [switchAvatarBackend]);

  const selectVoice = useCallback(async (voiceId: string) => {
    await switchVoice(voiceId);
    setNotice('音色已切换，正在刷新待播内容');
  }, [switchVoice]);

  const product = state?.current_product_name ?? '直播未启动';
  const subtitle = notice || state?.last_subtitle || '等待主播开口...';
  const bufferedSeconds = state?.buffered_seconds ?? 0;
  const standbyVideoSegment = upcomingSegments.find(
    (candidate) => videoEnabled && candidate.avatar_video_url && candidate.id !== currentVideo?.id,
  ) ?? null;

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <Sparkles size={16} />
          <span>SparkLive Digital Man</span>
        </div>
        <nav className="nav">
          <button className="ghost" onClick={() => window.location.assign('/')}>直播间</button>
          <button className="ghost" onClick={() => window.location.assign('/admin')}>管理页</button>
        </nav>
      </header>

      <main className="room-layout">
        <section className="stage-panel">
          <div className="phone-frame">
            <div className="phone-top">
              <span className="live-badge"><Activity size={12} /> LIVE</span>
              <span className="mini-meta">{product}</span>
              <span className="mini-meta">{state ? `${state.viewer_count} 人在线` : '等待连接'}</span>
            </div>

            <div className={`avatar-stage ${speaking ? 'speaking' : ''}`}>
              {useLive2d ? (
                <Live2dStage speaking={speaking} mouth={mouth} backendLabel={getBackendLabel(activeAvatarBackend)} />
              ) : (
                <>
                  <div className="stage-light left" />
                  <div className="stage-light right" />
                  <div className="avatar-wrap">
                    <div className="avatar-hair" />
                    <div className="avatar-face">
                      <span className="eye left" />
                      <span className="eye right" />
                      <span className="nose" />
                      <span className="mouth" style={{ transform: `scaleY(${0.45 + mouth * 1.5})` }} />
                    </div>
                    <div className="avatar-neck" />
                    <div className="avatar-body" />
                  </div>
                  <AvatarVideoStage
                    key={timelineEpoch}
                    segment={currentVideo}
                    standbySegment={standbyVideoSegment}
                    soundEnabled={soundEnabled}
                    playbackPaused={playbackPaused}
                    initialPositionSeconds={
                      currentVideo && state?.current_segment_id === currentVideo.id
                        ? state.current_segment_position_seconds
                        : 0
                    }
                    onPlaying={handleVideoPlaying}
                    onEnded={handleVideoEnded}
                    onPosition={trackVideoPosition}
                  />
                </>
              )}
              <div className="subtitle-bar">
                <span className="subtitle-label">字幕</span>
                <p>{subtitle}</p>
              </div>
            </div>

            <div className="phone-bottom">
              <div>
                <div className="meta-label">当前商品</div>
                <div className="meta-value">{product}</div>
              </div>
              <div>
                <div className="meta-label">后台缓冲</div>
                <div className="meta-value">{formatSeconds(bufferedSeconds)}</div>
              </div>
            </div>
          </div>
        </section>

        <aside className="side-panel">
          <section className="panel">
            <div className="panel-head">
              <h2>直播控制</h2>
              <span className={`status-pill ${soundEnabled ? 'on' : 'off'}`}>{soundEnabled ? '声音已开启' : '声音已关闭'}</span>
            </div>
            <div className="button-row">
              <button className="primary" onClick={toggleSound}>
                {soundEnabled ? <MicOff size={16} /> : <Mic size={16} />}
                {soundEnabled ? '关闭声音' : '开启声音'}
              </button>
              <button className="secondary" onClick={() => void toggleLive()} disabled={controlBusy}>
                {paused ? <Play size={16} /> : <Pause size={16} />}
                {paused ? '继续' : '暂停'}
              </button>
            </div>
            <div className="backend-switch">
              <div className="meta-label">Avatar 后端</div>
              <div className="button-row wrap">
                {(avatarStatus?.backend_candidates?.length ? avatarStatus.backend_candidates : ['flashhead', 'musetalk', 'live2d', 'auto', 'mock']).map((backend) => (
                  <button
                    key={backend}
                    className={`secondary backend-chip ${backend === activeAvatarBackend ? 'active' : ''}`}
                    onClick={() => void selectAvatarBackend(backend)}
                    disabled={avatarBusy}
                  >
                    {backend === activeAvatarBackend ? <Check size={14} /> : null}
                    {getBackendLabel(backend)}
                  </button>
                ))}
              </div>
            </div>
            <div className="backend-switch">
              <VoicePicker
                voiceStatus={voiceStatus}
                busy={voiceBusy}
                onChange={(voiceId) => void selectVoice(voiceId)}
              />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>弹幕</h2>
              <Users size={16} />
            </div>
            <div className="comment-list">
              {comments.length === 0 ? <div className="empty">还没有弹幕，先发一条。</div> : comments.map((item) => <div key={item} className="comment-item">{item}</div>)}
            </div>
            <div className="comment-form">
              <input value={userName} onChange={(event) => setUserName(event.target.value)} placeholder="昵称" />
              <input value={commentText} onChange={(event) => setCommentText(event.target.value)} placeholder="发一条弹幕" onKeyDown={(event) => event.key === 'Enter' && void submitComment()} />
              <button className="primary" onClick={() => void submitComment()}>
                <Check size={16} />
                发送
              </button>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>直播状态</h2>
              <Bot size={16} />
            </div>
            <div className="state-grid">
              <div><span>在线</span><strong>{state?.viewer_count ?? 0}</strong></div>
              <div><span>弹幕</span><strong>{state?.comment_count ?? 0}</strong></div>
              <div><span>剩余</span><strong>{formatSeconds(state?.product_remaining_seconds ?? 0)}</strong></div>
              <div><span>生成</span><strong>{state?.producer_state === 'buffer_full' ? '缓冲已满' : state?.producer_state === 'running' ? '生成中' : '已停止'}</strong></div>
              <div><span>导播</span><strong>{state?.last_director_note || '待生成'}</strong></div>
            </div>
          </section>
        </aside>
      </main>
    </div>
  );
}

function AdminPage() {
  const [state, setState] = useState<LiveState | null>(null);
  const [productMarkdown, setProductMarkdown] = useState('');
  const [debugLine, setDebugLine] = useState('大家稍等，我先给你们看一下重点卖点。');
  const [commentText, setCommentText] = useState('这个能跑多大模型？');
  const [message, setMessage] = useState('');
  const { avatarStatus, refresh: refreshAvatarStatus, switchBackend: switchAvatarBackend, backendBusy: avatarBusy } = useAvatarStatus();
  const { voiceStatus, refresh: refreshVoices, switchVoice, voiceBusy } = useVoiceStatus();

  useEffect(() => {
    fetchState().then(setState);
    fetchProducts().then((payload) => setProductMarkdown(productsToMarkdown(payload.products)));
  }, []);

  const addProduct = useCallback(() => {
    setProductMarkdown((current) => {
      const nextIndex = markdownToProducts(current).length + 1;
      const template = productsToMarkdown([
        {
          id: `product-${nextIndex}`,
          name: '新商品',
          category: '未分类',
          summary: '这里填写一句话概括。',
          detail: '这里填写商品详细信息。',
          highlights: ['核心卖点'],
          use_cases: ['适用场景'],
          audience: ['适用人群'],
          price_tiers: [],
          cta: '这里填写收口话术。',
          talk_minutes: 15,
          talk_style: '自然、清晰。',
        },
      ]);
      return `${current.trim()}\n\n---\n\n${template}`.trim();
    });
  }, []);

  const onSave = useCallback(async () => {
    const products = markdownToProducts(productMarkdown);
    if (products.length === 0) {
      setMessage('没有可保存的商品');
      return;
    }
    await saveProducts(products);
    setProductMarkdown(productsToMarkdown(products));
    setMessage(`已保存 ${products.length} 个商品`);
  }, [productMarkdown]);

  const runAdminControl = useCallback(async (url: string, payload?: unknown) => {
    await control(url, payload);
    setState(await fetchState());
  }, []);

  const changeAvatarBackend = useCallback(async (backend: string) => {
    await switchAvatarBackend(backend);
  }, [switchAvatarBackend]);

  const changeVoice = useCallback(async (voiceId: string) => {
    await switchVoice(voiceId);
    setState(await fetchState());
    setMessage('音色已切换，已刷新待播缓存');
  }, [switchVoice]);

  const adminPaused = state?.paused ?? false;

  return (
    <div className="shell admin-shell">
      <header className="topbar">
        <div className="brand">
          <Settings2 size={16} />
          <span>管理页</span>
        </div>
        <nav className="nav">
          <button className="ghost" onClick={() => window.location.assign('/')}>返回直播间</button>
          <button className="ghost" onClick={() => window.location.reload()}>刷新</button>
        </nav>
      </header>

      <main className="admin-layout">
        <section className="panel">
          <div className="panel-head">
            <h2>调试控制</h2>
            <ArrowLeftRight size={16} />
          </div>
          <div className="button-row wrap">
            <button className="primary" onClick={() => runAdminControl('/api/control/start')}>
              <Play size={16} />
              启动
            </button>
            <button className="secondary" onClick={() => runAdminControl(adminPaused ? '/api/control/resume' : '/api/control/pause')}>
              {adminPaused ? <Play size={16} /> : <Pause size={16} />}
              {adminPaused ? '继续' : '暂停'}
            </button>
            <button className="secondary" onClick={() => runAdminControl('/api/control/next-product')}>
              <ArrowLeftRight size={16} />
              切下一个商品
            </button>
            <button className="secondary" onClick={() => runAdminControl('/api/control/reset')}>
              <Bot size={16} />
              清空上下文
            </button>
          </div>
          <div className="debug-grid">
            <label>
              <span>强制播报</span>
              <input value={debugLine} onChange={(event) => setDebugLine(event.target.value)} />
            </label>
            <button className="primary" onClick={() => runAdminControl('/api/control/force-line', { mode: 'host', text: debugLine })}>
              <Wand2 size={16} />
              发送一句
            </button>
            <label>
              <span>模拟弹幕</span>
              <input value={commentText} onChange={(event) => setCommentText(event.target.value)} />
            </label>
            <button className="secondary" onClick={() => void sendComment('测试观众', commentText)}>
              <Mic size={16} />
              插入弹幕
            </button>
          </div>
          <div className="message-line">{message || state?.current_product_name || '等待状态'}</div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>数字人渲染</h2>
            <span className={`status-pill ${avatarStatus?.enabled ? 'on' : 'off'}`}>
              {avatarStatus?.selected_backend ? getBackendLabel(avatarStatus.selected_backend) : '检测中'}
            </span>
          </div>
          <div className="state-grid">
            <div><span>开关</span><strong>{avatarStatus?.enabled ? '开启' : '关闭'}</strong></div>
            <div><span>配置</span><strong>{avatarStatus?.configured_backend ?? 'auto'}</strong></div>
            <div><span>FlashHead</span><strong>{avatarStatus?.flashhead_ready ? 'ready' : 'missing'}</strong></div>
            <div><span>MuseTalk</span><strong>{avatarStatus?.musetalk_ready ? 'ready' : 'missing'}</strong></div>
            <div><span>Live2D</span><strong>{avatarStatus?.live2d_ready ? 'ready' : 'missing'}</strong></div>
            <div><span>候选</span><strong>{avatarStatus?.backend_candidates?.length ?? 0}</strong></div>
          </div>
          <div className="message-line">Studio：{avatarStatus?.studio_root ? compactPath(avatarStatus.studio_root) : '未检测'}</div>
          <div className="button-row wrap">
            {(avatarStatus?.backend_candidates?.length ? avatarStatus.backend_candidates : ['flashhead', 'musetalk', 'live2d', 'auto', 'mock']).map((backend) => (
              <button
                key={backend}
                className={`secondary backend-chip ${backend === avatarStatus?.selected_backend ? 'active' : ''}`}
                onClick={() => void changeAvatarBackend(backend)}
                disabled={avatarBusy}
              >
                {backend === avatarStatus?.selected_backend ? <Check size={14} /> : null}
                {getBackendLabel(backend)}
              </button>
            ))}
          </div>
          <div className="missing-list">
            {avatarStatus && !avatarStatus.flashhead_ready ? (
              <details>
                <summary>FlashHead 缺失 {avatarStatus.flashhead_missing.length} 个文件</summary>
                {avatarStatus.flashhead_missing.slice(0, 8).map((item) => <div key={item}>{compactPath(item)}</div>)}
              </details>
            ) : null}
            {avatarStatus && !avatarStatus.musetalk_ready ? (
              <details>
                <summary>MuseTalk 缺失 {avatarStatus.musetalk_missing.length} 个文件</summary>
                {avatarStatus.musetalk_missing.slice(0, 8).map((item) => <div key={item}>{compactPath(item)}</div>)}
              </details>
            ) : null}
            {avatarStatus && !avatarStatus.live2d_ready ? (
              <details>
                <summary>Live2D 缺失 {avatarStatus.live2d_missing.length} 个文件</summary>
                {avatarStatus.live2d_missing.slice(0, 8).map((item) => <div key={item}>{compactPath(item)}</div>)}
              </details>
            ) : null}
          </div>
          <div className="button-row">
            <button className="secondary" onClick={() => void refreshAvatarStatus()}>
              <Activity size={16} />
              重新检测
            </button>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>主播音色</h2>
            <span className={`status-pill ${voiceStatus?.active_voice ? 'on' : 'off'}`}>
              {voiceStatus?.active_voice?.label ?? '检测中'}
            </span>
          </div>
          <div className="state-grid">
            <div><span>当前</span><strong>{voiceStatus?.active_voice?.label ?? '未加载'}</strong></div>
            <div><span>音色数</span><strong>{voiceStatus?.voices.length ?? 0}</strong></div>
            <div><span>缓存策略</span><strong>切换后刷新</strong></div>
          </div>
          <div className="voice-control">
            <VoicePicker
              voiceStatus={voiceStatus}
              busy={voiceBusy}
              onChange={(voiceId) => void changeVoice(voiceId)}
            />
          </div>
          <div className="button-row wrap">
            <button className="secondary" onClick={() => void refreshVoices()} disabled={voiceBusy}>
              <Activity size={16} />
              重新检测
            </button>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>商品编辑</h2>
            <button className="primary" onClick={addProduct}>
              <Sparkles size={16} />
              新增商品
            </button>
          </div>
          <div className="product-editor">
            <label>
              <span>商品 Markdown</span>
              <textarea
                className="product-markdown"
                value={productMarkdown}
                onChange={(event) => setProductMarkdown(event.target.value)}
                spellCheck={false}
              />
            </label>
          </div>
          <div className="button-row">
            <button className="primary" onClick={() => void onSave()}>
              <Save size={16} />
              保存全部商品
            </button>
          </div>
        </section>
      </main>
    </div>
  );
}

export function App() {
  const [page] = usePageName();
  return page === 'admin' ? <AdminPage /> : <LiveRoom />;
}
