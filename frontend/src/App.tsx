import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getAvatarUrl, getSceneUrl } from './assets/artAssets';
import { RetroSanguoBgm } from './audio/retroBgm';
import { AnthologyModal, type AnthologyData } from './components/AnthologyModal';
import { AudioSettingsModal } from './components/AudioSettingsModal';
import { DecisionFeedPanel, type MonarchDecisionCard } from './components/DecisionFeedPanel';
import { EventScrollToast, type EventBannerData } from './components/EventScrollToast';
import { GovernanceModal, type GovTab } from './components/GovernanceModal';
import { MapCanvas } from './components/MapCanvas';
import { PortraitBadge } from './components/PortraitBadge';
import { SavesModal, type SaveSlotItem } from './components/SavesModal';
import { TimelineFooter } from './components/TimelineFooter';
import {
  BLD_CN,
  EVENT_SCENE_META,
  LAW_CN,
  LAYER_TABS,
  SEASON_CN,
  SEASON_HINT,
  SEASON_SCENE_KEY,
  TERRAIN_CN,
  TIER_CN,
  TRAIT_CN,
} from './constants/gameMeta';
import type {
  LayerMode,
  MapGraph,
  Province,
  SimulationSummary,
  TurnSnapshot,
} from './types/map';

type TTSStatus = 'idle' | 'loading' | 'playing' | 'error';

interface TTSQueueItem {
  id: string;
  kind: 'secret_note' | 'chronicle';
  label: string;
  text: string;
  entityId?: string;
  voiceOverride?: string;
  nationId?: string;
}

export const App: React.FC = () => {
  const [sim, setSim] = useState<SimulationSummary | null>(null);
  const [viewedSnap, setViewedSnap] = useState<TurnSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [stepping, setStepping] = useState(false);
  const [autoRunning, setAutoRunning] = useState(false);
  const [winnerBanner, setWinnerBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [seedInput, setSeedInput] = useState('');
  const [nationCount, setNationCount] = useState(7);
  const [layer, setLayer] = useState<LayerMode>('political');
  const [showLabels, setShowLabels] = useState(true);
  const [showRoutes, setShowRoutes] = useState(false);
  const [showBattles, setShowBattles] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [rightPanelOpen, setRightPanelOpen] = useState(true);
  const [selectedProvId, setSelectedProvId] = useState<string | null>(null);
  const [selectedNationId, setSelectedNationId] = useState<string | null>(null);
  const [govOpen, setGovOpen] = useState(false);
  const [govTab, setGovTab] = useState<GovTab>('profiles');
  const [govFocusEntity, setGovFocusEntity] = useState<string | null>(null);
  const [mainLlmLabel, setMainLlmLabel] = useState('默认本地');
  const [resolvedModels, setResolvedModels] = useState<Record<string, { profile: string; model: string; inherited: boolean }>>({});
  const [latestChronicle, setLatestChronicle] = useState<string>('');
  const [llmFailures, setLlmFailures] = useState<{ nation_name: string; error: string }[]>([]);
  const [decisionCards, setDecisionCards] = useState<MonarchDecisionCard[]>([]);
  const [liveReports, setLiveReports] = useState<{ text: string; major: boolean }[]>([]);
  const [thinkingActor, setThinkingActor] = useState<{ label: string; profile: string; model: string } | null>(null);
  const [savesOpen, setSavesOpen] = useState(false);
  const [saveList, setSaveList] = useState<SaveSlotItem[]>([]);
  const [sysMenuOpen, setSysMenuOpen] = useState(false);
  const [audioModalOpen, setAudioModalOpen] = useState(false);
  const [eventBanner, setEventBanner] = useState<EventBannerData | null>(null);
  const [focusTarget, setFocusTarget] = useState<{ x: number; y: number; key: number } | null>(null);
  const [anthologyOpen, setAnthologyOpen] = useState(false);
  const [anthologyLoading, setAnthologyLoading] = useState(false);
  const [anthologyData, setAnthologyData] = useState<AnthologyData | null>(null);
  const eventTimerRef = useRef<number | null>(null);
  const sysMenuRef = useRef<HTMLDivElement | null>(null);
  const [voiceMasterEnabled, setVoiceMasterEnabled] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('canglan_voice_master_enabled');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [voiceVolume, setVoiceVolume] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem('canglan_voice_volume'));
      return Number.isFinite(saved) && saved >= 0 && saved <= 100 && window.localStorage.getItem('canglan_voice_volume') !== null
        ? saved
        : 50;
    } catch {
      return 50;
    }
  });
  const [bgmEnabled, setBgmEnabled] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('canglan_bgm_enabled');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [bgmVolume, setBgmVolume] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem('canglan_bgm_volume'));
      return Number.isFinite(saved) && saved >= 0 && saved <= 100 && window.localStorage.getItem('canglan_bgm_volume') !== null
        ? saved
        : 50;
    } catch {
      return 50;
    }
  });
  const [ttsEnabled, setTtsEnabled] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('canglan_tts_enabled');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [secretTtsEnabled, setSecretTtsEnabled] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('canglan_secret_tts_enabled');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [ttsVoice, setTtsVoice] = useState<string>(() => {
    try {
      return window.localStorage.getItem('canglan_tts_voice') || 'zh-CN-YunjianNeural';
    } catch {
      return 'zh-CN-YunjianNeural';
    }
  });
  const [ttsStatus, setTtsStatus] = useState<TTSStatus>('idle');
  const [ttsError, setTtsError] = useState<string | null>(null);
  const [activeTtsItem, setActiveTtsItem] = useState<TTSQueueItem | null>(null);
  const [ttsQueueCount, setTtsQueueCount] = useState<number>(0);

  const simRef = useRef<SimulationSummary | null>(null);
  simRef.current = sim;
  const autoRunRef = useRef(false);
  autoRunRef.current = autoRunning;
  const ttsEnabledRef = useRef(ttsEnabled);
  ttsEnabledRef.current = ttsEnabled;
  const voiceMasterEnabledRef = useRef(voiceMasterEnabled);
  voiceMasterEnabledRef.current = voiceMasterEnabled;
  const voiceVolumeRef = useRef(voiceVolume);
  voiceVolumeRef.current = voiceVolume;
  const secretTtsEnabledRef = useRef(secretTtsEnabled);
  secretTtsEnabledRef.current = secretTtsEnabled;
  const bgmRef = useRef<RetroSanguoBgm | null>(null);
  const ttsVoiceRef = useRef(ttsVoice);
  ttsVoiceRef.current = ttsVoice;
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const ttsSeqRef = useRef(0);
  const ttsQueueRef = useRef<TTSQueueItem[]>([]);
  const ttsProcessingRef = useRef(false);
  const ttsPlayResolveRef = useRef<(() => void) | null>(null);

  const ttsBusy =
    ttsStatus === 'loading' ||
    ttsStatus === 'playing' ||
    ttsQueueCount > 0 ||
    activeTtsItem !== null;

  const stopTts = useCallback(() => {
    ttsSeqRef.current += 1;
    ttsQueueRef.current = [];
    ttsProcessingRef.current = false;
    if (ttsAbortRef.current) {
      ttsAbortRef.current.abort();
      ttsAbortRef.current = null;
    }
    if (ttsPlayResolveRef.current) {
      const resolve = ttsPlayResolveRef.current;
      ttsPlayResolveRef.current = null;
      resolve();
    }
    if (audioRef.current) {
      audioRef.current.onended = null;
      audioRef.current.onerror = null;
      audioRef.current.pause();
      try {
        audioRef.current.currentTime = 0;
      } catch {
        // ignore if audio not ready
      }
      audioRef.current.removeAttribute('src');
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
    setActiveTtsItem(null);
    setTtsQueueCount(0);
    setTtsStatus('idle');
    setTtsError(null);
  }, []);

  const drainTtsQueue = useCallback(async () => {
    if (ttsProcessingRef.current) return;
    ttsProcessingRef.current = true;
    const seq = ttsSeqRef.current;

    try {
      while (ttsQueueRef.current.length > 0 && seq === ttsSeqRef.current) {
        const item = ttsQueueRef.current.shift()!;
        setActiveTtsItem(item);
        setTtsQueueCount(ttsQueueRef.current.length);
        setTtsStatus('loading');
        setTtsError(null);

        const controller = new AbortController();
        ttsAbortRef.current = controller;

        try {
          const payload: Record<string, string> = { text: item.text };
          if (item.entityId) payload.entity_id = item.entityId;
          if (item.voiceOverride) payload.voice = item.voiceOverride;

          const resp = await fetch('/api/tts/speak', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
            signal: controller.signal,
          });
          if (!resp.ok) {
            let detail = `HTTP ${resp.status}`;
            try {
              const errJson = await resp.json();
              if (errJson?.detail) detail = String(errJson.detail);
            } catch {
              // ignore non-json error body
            }
            throw new Error(detail);
          }

          const blob = await resp.blob();
          if (seq !== ttsSeqRef.current) break;

          const url = URL.createObjectURL(blob);
          audioUrlRef.current = url;
          if (!audioRef.current) {
            audioRef.current = new Audio();
          }
          const audio = audioRef.current;

          await new Promise<void>((resolve, reject) => {
            const cleanup = () => {
              audio.onended = null;
              audio.onerror = null;
              if (ttsPlayResolveRef.current === finish) {
                ttsPlayResolveRef.current = null;
              }
              if (audioUrlRef.current === url) {
                URL.revokeObjectURL(url);
                audioUrlRef.current = null;
              }
            };
            const finish = () => {
              cleanup();
              resolve();
            };
            ttsPlayResolveRef.current = finish;
            audio.onended = finish;
            audio.onerror = () => {
              cleanup();
              reject(new Error('音频播放失败'));
            };
            audio.src = url;
            audio.volume = voiceMasterEnabledRef.current
              ? Math.max(0, Math.min(1, voiceVolumeRef.current / 100))
              : 0;
            audio
              .play()
              .then(() => {
                if (seq !== ttsSeqRef.current) {
                  audio.pause();
                  finish();
                  return;
                }
                setTtsStatus('playing');
              })
              .catch((playErr) => {
                cleanup();
                reject(playErr);
              });
          });
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') break;
          if (seq !== ttsSeqRef.current) break;
          setTtsError(err instanceof Error ? err.message : '语音朗读失败');
          if (ttsQueueRef.current.length === 0) {
            setTtsStatus('error');
          }
        } finally {
          if (ttsAbortRef.current === controller) {
            ttsAbortRef.current = null;
          }
        }
      }
    } finally {
      if (seq === ttsSeqRef.current) {
        ttsProcessingRef.current = false;
        setActiveTtsItem(null);
        setTtsQueueCount(0);
        setTtsStatus((prev) => (prev === 'error' ? 'error' : 'idle'));
      }
    }
  }, []);

  const enqueueTts = useCallback(
    (item: TTSQueueItem, interrupt = false) => {
      if (!voiceMasterEnabledRef.current) return;
      const trimmed = item.text.trim();
      if (!trimmed) return;
      if (interrupt) {
        stopTts();
      }
      ttsQueueRef.current.push({ ...item, text: trimmed });
      setTtsQueueCount(ttsQueueRef.current.length);
      if (!ttsProcessingRef.current) {
        setTtsStatus('loading');
        void drainTtsQueue();
      }
    },
    [stopTts, drainTtsQueue],
  );

  const speakChronicle = useCallback(
    (text: string, voiceOverride?: string, interrupt = true) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      const chosenVoice = voiceOverride ?? ttsVoiceRef.current;
      enqueueTts(
        {
          id: `chronicle-${Date.now()}`,
          kind: 'chronicle',
          label: '《沧澜编年史》',
          text: trimmed,
          entityId: 'chronicler',
          voiceOverride: chosenVoice,
        },
        interrupt,
      );
    },
    [enqueueTts],
  );

  const speakSecretNote = useCallback(
    (nationId: string, nationName: string, toName: string, noteText: string, interrupt = false) => {
      const cleaned = noteText.trim();
      if (!cleaned) return;
      enqueueTts(
        {
          id: `secret-${nationId}-${Date.now()}`,
          kind: 'secret_note',
          label: `${nationName}密致${toName}`,
          text: `${nationName}密致${toName}：${cleaned}`,
          entityId: nationId,
          nationId,
        },
        interrupt,
      );
    },
    [enqueueTts],
  );

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_voice_master_enabled', String(voiceMasterEnabled));
    } catch {
      // ignore storage errors
    }
    if (!voiceMasterEnabled) {
      stopTts();
    } else if (audioRef.current) {
      audioRef.current.volume = Math.max(0, Math.min(1, voiceVolume / 100));
    }
  }, [voiceMasterEnabled, voiceVolume, stopTts]);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_voice_volume', String(voiceVolume));
    } catch {
      // ignore storage errors
    }
    if (audioRef.current) {
      audioRef.current.volume = voiceMasterEnabled ? Math.max(0, Math.min(1, voiceVolume / 100)) : 0;
    }
  }, [voiceVolume, voiceMasterEnabled]);

  // Initialize 8-bit ROTK-style BGM synthesizer & unlock on first user interaction
  useEffect(() => {
    const bgm = new RetroSanguoBgm();
    bgmRef.current = bgm;
    bgm.setVolume(bgmVolume / 100);
    bgm.setEnabled(bgmEnabled);

    const unlock = () => {
      bgm.tryStart();
    };
    window.addEventListener('pointerdown', unlock, { passive: true });
    window.addEventListener('keydown', unlock, { passive: true });
    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
      bgm.dispose();
      bgmRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_bgm_enabled', String(bgmEnabled));
    } catch {
      // ignore storage errors
    }
    bgmRef.current?.setEnabled(bgmEnabled);
  }, [bgmEnabled]);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_bgm_volume', String(bgmVolume));
    } catch {
      // ignore storage errors
    }
    bgmRef.current?.setVolume(bgmVolume / 100);
  }, [bgmVolume]);

  useEffect(() => {
    bgmRef.current?.setDucked(ttsBusy);
  }, [ttsBusy]);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_tts_enabled', String(ttsEnabled));
    } catch {
      // ignore storage errors
    }
  }, [ttsEnabled]);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_secret_tts_enabled', String(secretTtsEnabled));
    } catch {
      // ignore storage errors
    }
  }, [secretTtsEnabled]);

  useEffect(() => {
    try {
      window.localStorage.setItem('canglan_tts_voice', ttsVoice);
    } catch {
      // ignore storage errors
    }
  }, [ttsVoice]);

  useEffect(() => () => stopTts(), [stopTts]);

  useEffect(() => {
    if (!sysMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (sysMenuRef.current && !sysMenuRef.current.contains(e.target as Node)) {
        setSysMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSysMenuOpen(false);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [sysMenuOpen]);

  const focusMapAt = useCallback((pos: number[] | null | undefined) => {
    if (!pos || pos.length < 2) return;
    setFocusTarget({ x: pos[0], y: pos[1], key: Date.now() + Math.random() });
  }, []);

  const triggerEventScrollBanner = useCallback((summary: SimulationSummary) => {
    const snap = summary.latest;
    const majorCands = (snap.events || [])
      .filter((e) => {
        if (!e.major || !EVENT_SCENE_META[e.kind]) return false;
        if (e.kind === 'capture') {
          return e.text.includes('夺取') || e.text.includes('合击');
        }
        return true;
      })
      .sort((a, b) => (EVENT_SCENE_META[b.kind]?.priority ?? 0) - (EVENT_SCENE_META[a.kind]?.priority ?? 0));
    if (majorCands.length === 0) return;
    const top = majorCands[0];
    const meta = EVENT_SCENE_META[top.kind];

    // Resolve event focus coordinates (prefer matching battle coordinate, fallback to involved nation label_pos)
    let focusPos: number[] | null = null;
    for (const b of snap.battles || []) {
      if (b.target_name && top.text.includes(b.target_name) && b.to_pos?.length >= 2) {
        focusPos = b.to_pos;
        break;
      }
    }
    if (!focusPos && top.nation_ids?.length) {
      const targetNat = snap.nations.find((n) => top.nation_ids.includes(n.id));
      if (targetNat && Array.isArray(targetNat.label_pos) && targetNat.label_pos.length >= 2) {
        focusPos = targetNat.label_pos;
      }
    }
    if (focusPos) {
      focusMapAt(focusPos);
    }

    if (eventTimerRef.current !== null) {
      window.clearTimeout(eventTimerRef.current);
    }
    setEventBanner({
      id: `${snap.turn}-${top.kind}-${Date.now()}`,
      scene: meta.scene,
      seal: meta.seal,
      title: `第 ${snap.year} 年 · ${SEASON_CN[snap.season]}`,
      text: top.text,
      focusPos,
    });
    eventTimerRef.current = window.setTimeout(() => {
      setEventBanner(null);
      eventTimerRef.current = null;
    }, 7500);
  }, [focusMapAt]);

  const checkHegemony = useCallback((summary: SimulationSummary): string | null => {
    const alive = summary.latest.nations.filter((n) => n.is_alive !== false && n.province_count > 0);
    if (alive.length === 1) {
      return `【天下称霸】${alive[0].name}统一全部存续势力，称霸沧澜域！（第 ${summary.latest.year} 年${SEASON_CN[summary.latest.season]}）`;
    }
    const totalLand = summary.map.provinces.filter((p) => p.kind === 'land').length;
    const dominant = alive.find((n) => totalLand > 0 && n.province_count / totalLand >= 0.75);
    if (dominant) {
      return `【天下称霸】${dominant.name}占据全图 ${dominant.province_count}/${totalLand} 郡（超 75%），提前确立霸权！（第 ${summary.latest.year} 年${SEASON_CN[summary.latest.season]}）`;
    }
    return null;
  }, []);

  const createNewSim = useCallback(async (seed?: number, count = nationCount) => {
    setAutoRunning(false);
    stopTts();
    setWinnerBanner(null);
    setLoading(true);
    setError(null);
    try {
      const resp = await fetch('/api/sim/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ seed: seed ?? null, nation_count: count }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data: SimulationSummary = await resp.json();
      setSim(data);
      setViewedSnap(data.latest);
      setSeedInput(String(data.seed));
      setSelectedProvId(null);
      setSelectedNationId(null);
      setDecisionCards([]);
      setLatestChronicle('');
      setLlmFailures([]);
      setThinkingActor(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : '初始化沙盘失败');
    } finally {
      setLoading(false);
    }
  }, [nationCount]);

  const fetchSaveList = useCallback(async () => {
    try {
      const r = await fetch('/api/sim/saves');
      if (!r.ok) return;
      const d = await r.json();
      setSaveList(d.saves || []);
    } catch {
      // ignore
    }
  }, []);

  const loadSaveById = useCallback(async (simId: string) => {
    setAutoRunning(false);
    stopTts();
    setWinnerBanner(null);
    setLoading(true);
    setError(null);
    try {
      const r = await fetch(`/api/sim/saves/${encodeURIComponent(simId)}/load`, { method: 'POST' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      setSim(d.summary);
      setViewedSnap(d.summary.latest);
      setSeedInput(String(d.summary.seed));
      setSelectedProvId(null);
      setSelectedNationId(null);
      setDecisionCards(d.decisions || []);
      setLatestChronicle(d.chronicle || '');
      setLiveReports([]);
      setLlmFailures([]);
      setSavesOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取存档失败');
    } finally {
      setLoading(false);
    }
  }, []);

  const deleteSaveById = useCallback(async (simId: string) => {
    try {
      const r = await fetch(`/api/sim/saves/${encodeURIComponent(simId)}`, { method: 'DELETE' });
      if (r.ok) {
        const d = await r.json();
        setSaveList(d.saves || []);
      }
    } catch {
      // ignore
    }
  }, []);

  // Boot: load the latest saved game at its latest turn; if no save exists, create a fresh game
  useEffect(() => {
    const boot = async () => {
      setLoading(true);
      try {
        const r = await fetch('/api/sim/saves/latest');
        if (r.ok) {
          const d = await r.json();
          if (d.found && d.summary) {
            setSim(d.summary);
            setViewedSnap(d.summary.latest);
            setSeedInput(String(d.summary.seed));
            setDecisionCards(d.decisions || []);
            setLatestChronicle(d.chronicle || '');
            setLoading(false);
            return;
          }
        }
      } catch {
        // fallback to creating a new sim
      }
      await createNewSim(undefined, 7);
    };
    void boot();
  }, [createNewSim]);

  // Load initial LLM routing summary for nation cards & top bar
  useEffect(() => {
    const loadRouting = async () => {
      try {
        const eids = ['chronicler', 'memory_summarizer', 'nation:default:nation_1', 'nation:default:nation_2', 'nation:default:nation_3', 'nation:default:nation_4', 'nation:default:nation_5', 'nation:default:nation_6', 'nation:default:nation_7', 'nation:default:nation_8'].join(',');
        const r = await fetch(`/api/config?entities=${encodeURIComponent(eids)}`);
        if (!r.ok) return;
        const d = await r.json();
        const mp = d.profiles?.[d.main_profile];
        setMainLlmLabel(`${d.main_profile} (${mp?.model ?? ''})`);
        if (d.resolved) setResolvedModels(d.resolved);
      } catch {
        // ignore startup race
      }
    };
    void loadRouting();
  }, []);

  const stepSimLLM = useCallback(async (): Promise<SimulationSummary | null> => {
    const curr = simRef.current;
    if (!curr || stepping) return null;
    stopTts();
    setStepping(true);
    setRightPanelOpen(true);
    setError(null);
    setLlmFailures([]);
    setDecisionCards([]);
    setLiveReports([]);
    setLatestChronicle('');
    setThinkingActor({ label: '正在等待各国国主做决定...', profile: '', model: '' });

    let finalSummary: SimulationSummary | null = null;
    let streamedChronicle = '';
    let triggeredTts = false;
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/step-llm-stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ include_chronicler: true }),
      });
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split('\n\n');
        buffer = chunks.pop() ?? '';

        for (const chunk of chunks) {
          const line = chunk.split('\n').find((ln) => ln.startsWith('data: '));
          if (!line) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === 'nation_start') {
            setThinkingActor({ label: `${ev.nation_name} 正在思考决策`, profile: ev.profile, model: ev.model });
          } else if (ev.type === 'nation_done' || ev.type === 'nation_error') {
            setDecisionCards((prev) => [...prev, ev as MonarchDecisionCard]);
            if (
              ev.type === 'nation_done' &&
              secretTtsEnabledRef.current &&
              ev.secret_note?.to_name &&
              ev.secret_note?.text
            ) {
              speakSecretNote(
                ev.nation_id,
                ev.nation_name,
                ev.secret_note.to_name,
                ev.secret_note.text,
                false,
              );
            }
          } else if (ev.type === 'live_report') {
            setLiveReports((prev) => [...prev, { text: ev.text, major: Boolean(ev.major) }]);
          } else if (ev.type === 'quarter_settled') {
            if (ev.summary) {
              setSim(ev.summary);
              setViewedSnap(ev.summary.latest);
              setLiveReports([]);
              triggerEventScrollBanner(ev.summary);
            }
          } else if (ev.type === 'chronicler_start') {
            setThinkingActor({ label: '史官正在撰写本季编年史', profile: ev.profile, model: ev.model });
            streamedChronicle = '';
            setLatestChronicle('');
          } else if (ev.type === 'chronicler_delta') {
            const delta = ev.delta || '';
            streamedChronicle += delta;
            setLatestChronicle((prev) => prev + delta);
          } else if (ev.type === 'chronicler_done') {
            const finalChronicle = (ev.chronicle || streamedChronicle || '').trim();
            if (ev.chronicle) setLatestChronicle(ev.chronicle);
            if (finalChronicle && ttsEnabledRef.current) {
              triggeredTts = true;
              speakChronicle(finalChronicle, undefined, false);
            }
          } else if (ev.type === 'quarter_complete') {
            if (ev.summary) {
              finalSummary = ev.summary;
              setSim(ev.summary);
              setViewedSnap(ev.summary.latest);
            }
            if (Array.isArray(ev.llm_report?.failures)) {
              setLlmFailures(ev.llm_report.failures);
            }
          }
        }
      }
      if (!triggeredTts && streamedChronicle.trim() && ttsEnabledRef.current) {
        triggeredTts = true;
        speakChronicle(streamedChronicle.trim(), undefined, false);
      }
    } catch (err) {
      setAutoRunning(false);
      setError(err instanceof Error ? err.message : 'LLM 季度推演失败');
    } finally {
      setThinkingActor(null);
      setStepping(false);
    }

    if (finalSummary) {
      const winMsg = checkHegemony(finalSummary);
      if (winMsg) {
        setWinnerBanner(winMsg);
        setAutoRunning(false);
      }
    }
    return finalSummary;
  }, [stepping, checkHegemony, stopTts, speakChronicle, speakSecretNote, triggerEventScrollBanner]);

  // Continuous auto-simulation loop: waits for chronicle TTS narration to finish before advancing next quarter
  useEffect(() => {
    if (!autoRunning || stepping || loading || !sim || ttsBusy) return;
    const winMsg = checkHegemony(sim);
    if (winMsg) {
      setWinnerBanner(winMsg);
      setAutoRunning(false);
      return;
    }
    const timer = window.setTimeout(() => {
      if (autoRunRef.current) {
        void stepSimLLM();
      }
    }, 350);
    return () => window.clearTimeout(timer);
  }, [autoRunning, stepping, loading, sim, ttsBusy, stepSimLLM, checkHegemony]);

  const jumpToTurn = useCallback(async (turn: number) => {
    const curr = simRef.current;
    if (!curr) return;
    setAutoRunning(false);
    stopTts();
    if (turn === curr.latest.turn) {
      setViewedSnap(curr.latest);
      return;
    }
    try {
      const [resp, decResp] = await Promise.all([
        fetch(`/api/sim/${curr.sim_id}/turn/${turn}`),
        fetch(`/api/sim/${curr.sim_id}/decisions/${turn}`),
      ]);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const snap: TurnSnapshot = await resp.json();
      setViewedSnap(snap);
      if (decResp.ok) {
        const decData = await decResp.json();
        setDecisionCards(decData.decisions || []);
        setLatestChronicle(decData.chronicle || '');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取历史快照失败');
    }
  }, []);

  const forkAtViewedTurn = useCallback(async () => {
    const curr = simRef.current;
    if (!curr || !viewedSnap) return;
    setAutoRunning(false);
    stopTts();
    setWinnerBanner(null);
    setStepping(true);
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/fork`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ turn: viewedSnap.turn }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data: SimulationSummary = await resp.json();
      setSim(data);
      setViewedSnap(data.latest);
    } catch (err) {
      setError(err instanceof Error ? err.message : '分叉重演失败');
    } finally {
      setStepping(false);
    }
  }, [viewedSnap]);

  const exportChronicle = useCallback(async () => {
    const curr = simRef.current;
    if (!curr) return;
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/chronicle`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data: { filename: string; markdown: string } = await resp.json();
      const blob = new Blob([data.markdown], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = data.filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : '导出编年史失败');
    }
  }, []);

  const openAnthology = useCallback(async () => {
    const curr = simRef.current;
    if (!curr) return;
    setAnthologyOpen(true);
    setAnthologyLoading(true);
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/anthology`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data: AnthologyData = await resp.json();
      setAnthologyData(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载《沧澜通鉴》失败');
    } finally {
      setAnthologyLoading(false);
    }
  }, []);

  const handleAnthologyJump = useCallback(
    (turn: number | null, focusPos: number[] | null) => {
      setAnthologyOpen(false);
      if (turn !== null) {
        void jumpToTurn(turn);
      }
      if (focusPos && focusPos.length >= 2) {
        window.setTimeout(() => focusMapAt(focusPos), 120);
      }
    },
    [jumpToTurn, focusMapAt],
  );

  // Merge active snapshot dynamic data onto static map geometry
  const effectiveMap: MapGraph | null = useMemo(() => {
    if (!sim || !viewedSnap) return null;
    const mergedProvs = sim.map.provinces.map((p) => {
      const dyn = viewedSnap.provinces[p.id];
      if (!dyn) return p;
      return {
        ...p,
        owner_id: dyn.owner_id,
        is_capital: dyn.is_capital,
        development: dyn.development,
        control: dyn.control,
        unrest: dyn.unrest,
        garrison: dyn.garrison,
        is_isolated: dyn.is_isolated,
      };
    });
    return {
      ...sim.map,
      provinces: mergedProvs,
      nations: viewedSnap.nations,
    };
  }, [sim, viewedSnap]);

  const nationById = useMemo(() => {
    const m = new Map<string, MapGraph['nations'][number]>();
    viewedSnap?.nations.forEach((n) => m.set(n.id, n));
    return m;
  }, [viewedSnap]);

  const sortedNations = useMemo(() => {
    if (!viewedSnap) return [];
    return [...viewedSnap.nations].sort((a, b) => {
      if ((a.is_alive ?? true) !== (b.is_alive ?? true)) return a.is_alive ? -1 : 1;
      if (b.province_count !== a.province_count) return b.province_count - a.province_count;
      return b.manpower - a.manpower;
    });
  }, [viewedSnap]);

  const selectedProv: Province | null = useMemo(() => {
    if (!effectiveMap || !selectedProvId) return null;
    return effectiveMap.provinces.find((p) => p.id === selectedProvId) ?? null;
  }, [effectiveMap, selectedProvId]);

  const isViewingHistory = Boolean(sim && viewedSnap && viewedSnap.turn < sim.current_turn);

  const handleSeedSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = parseInt(seedInput.trim(), 10);
    void createNewSim(Number.isFinite(parsed) ? parsed : undefined, nationCount);
  };

  const handleConfigUpdated = useCallback(
    (label: string, resolved: Record<string, { profile: string; model: string; inherited: boolean }>) => {
      setMainLlmLabel(label);
      setResolvedModels(resolved);
    },
    [],
  );

  return (
    <div className="app-shell">
      {effectiveMap ? (
        <MapCanvas
          map={effectiveMap}
          layer={layer}
          showLabels={showLabels}
          showRoutes={showRoutes}
          selectedProvinceId={selectedProvId}
          selectedNationId={selectedNationId}
          leftInset={sidebarOpen ? 326 : 20}
          rightInset={rightPanelOpen ? 344 : 20}
          battles={showBattles ? viewedSnap?.battles : []}
          focusTarget={focusTarget}
          onSelectProvince={(p) => {
            setSelectedNationId(null);
            setSelectedProvId(p ? p.id : null);
          }}
        />
      ) : (
        <div className="map-placeholder">
          {error ? `加载失败：${error}` : '正在推演沧澜域海陆地形...'}
        </div>
      )}

      {/* ROTK-style Historical Major Event Scroll Banner */}
      <EventScrollToast
        banner={eventBanner}
        onFocus={focusMapAt}
        onClose={() => setEventBanner(null)}
      />

      {/* Top Floating Layer Bar */}
      <header className="top-bar">
        <div className="tab-group">
          {LAYER_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              className={`pill-btn ${layer === t.key ? 'active' : ''}`}
              onClick={() => setLayer(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="top-actions">
          <button
            type="button"
            className={`pill-btn ${showLabels ? 'active' : ''}`}
            onClick={() => setShowLabels((v) => !v)}
          >
            地名
          </button>
          <button
            type="button"
            className={`pill-btn ${showBattles ? 'active' : ''}`}
            onClick={() => setShowBattles((v) => !v)}
          >
            战线
          </button>
          <button
            type="button"
            className={`pill-btn ${showRoutes ? 'active' : ''}`}
            onClick={() => setShowRoutes((v) => !v)}
          >
            航线
          </button>
          {sim && (
            <span className="perf-badge" title={`当前主 LLM：${mainLlmLabel}`}>
              存活 {viewedSnap?.nations.filter((n) => n.is_alive !== false).length ?? 0} 国
            </span>
          )}
          <div className="sys-menu-wrap" ref={sysMenuRef}>
            <button
              type="button"
              className={`pill-btn sys-menu-trigger ${sysMenuOpen ? 'active' : ''}`}
              onClick={() => setSysMenuOpen((v) => !v)}
              aria-expanded={sysMenuOpen}
            >
              系统菜单
            </button>
            {sysMenuOpen && (
              <div className="sys-menu-dropdown" role="menu">
                <div className="sys-menu-group">
                  <div className="sys-menu-heading">沙盘与存档</div>
                  <button
                    type="button"
                    className="sys-menu-item"
                    onClick={() => {
                      setSysMenuOpen(false);
                      void fetchSaveList();
                      setSavesOpen(true);
                    }}
                  >
                    <span>存档管理</span>
                    <span className="sys-menu-hint">读取 / 删除</span>
                  </button>
                  <button
                    type="button"
                    className="sys-menu-item"
                    disabled={!sim}
                    onClick={() => {
                      setSysMenuOpen(false);
                      void openAnthology();
                    }}
                  >
                    <span>翻阅《沧澜通鉴》</span>
                    <span className="sys-menu-hint">兴衰 / 列传 / 名战</span>
                  </button>
                  <button
                    type="button"
                    className="sys-menu-item"
                    disabled={!sim}
                    onClick={() => {
                      setSysMenuOpen(false);
                      void exportChronicle();
                    }}
                  >
                    <span>导出编年史</span>
                    <span className="sys-menu-hint">Markdown</span>
                  </button>
                </div>

                <div className="sys-menu-divider" />

                <div className="sys-menu-group">
                  <div className="sys-menu-heading">AI 与世界设定</div>
                  <button
                    type="button"
                    className="sys-menu-item"
                    onClick={() => {
                      setSysMenuOpen(false);
                      setGovTab('profiles');
                      setGovOpen(true);
                    }}
                  >
                    <span>LLM 路由与模型</span>
                    <span className="sys-menu-hint sys-menu-ellipsis" title={mainLlmLabel}>
                      {mainLlmLabel}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="sys-menu-item"
                    onClick={() => {
                      setSysMenuOpen(false);
                      setGovTab('soul_memory');
                      setGovOpen(true);
                    }}
                  >
                    <span>灵魂与记忆</span>
                    <span className="sys-menu-hint">SOUL / MEMORY</span>
                  </button>
                  <button
                    type="button"
                    className="sys-menu-item"
                    onClick={() => {
                      setSysMenuOpen(false);
                      setGovTab('lore_writer');
                      setGovOpen(true);
                    }}
                  >
                    <span>世界书与史官笔法</span>
                    <span className="sys-menu-hint">Lore / 写手</span>
                  </button>
                </div>

                <div className="sys-menu-divider" />

                <div className="sys-menu-group">
                  <div className="sys-menu-heading">系统偏好</div>
                  <button
                    type="button"
                    className="sys-menu-item"
                    onClick={() => {
                      setSysMenuOpen(false);
                      setAudioModalOpen(true);
                    }}
                  >
                    <span>音量音效</span>
                    <span className="sys-menu-hint">
                      语音{voiceMasterEnabled ? `${voiceVolume}%` : '关'} · BGM{bgmEnabled ? `${bgmVolume}%` : '关'}
                    </span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </header>

      {/* Left Collapsible Sidebar */}
      <aside className={`sidebar ${sidebarOpen ? 'open' : 'collapsed'}`}>
        <div className="sidebar-header">
          <div>
            <h1>沧澜域 · 国战沙盘</h1>
            <p className="subtitle">
              {sim ? `种子 ${sim.seed} · 局号 ${sim.sim_id} · ${sim.map.sea_name}` : '初始化中...'}
            </p>
          </div>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setSidebarOpen((v) => !v)}
            title={sidebarOpen ? '收起侧栏' : '展开侧栏'}
          >
            {sidebarOpen ? '«' : '»'}
          </button>
        </div>

        {sidebarOpen && (
          <div className="sidebar-body">
            {viewedSnap && (
              <section className={`season-banner season-${viewedSnap.season}`}>
                <img
                  key={viewedSnap.season}
                  src={getSceneUrl(SEASON_SCENE_KEY[viewedSnap.season])}
                  alt={SEASON_CN[viewedSnap.season]}
                  className="season-banner-img"
                  decoding="async"
                  onError={(e) => {
                    e.currentTarget.style.display = 'none';
                  }}
                />
                <div className="season-banner-overlay">
                  <div className="season-banner-title">
                    第 {viewedSnap.year} 年 · {SEASON_CN[viewedSnap.season]}
                    {viewedSnap.era && <span className="era-pill">{viewedSnap.era}</span>}
                  </div>
                  <div className="season-banner-sub">{SEASON_HINT[viewedSnap.season]}</div>
                </div>
              </section>
            )}

            <section className="card">
              <div className="card-title">开局与地图种子</div>
              <form className="gen-form" onSubmit={handleSeedSubmit}>
                <input
                  type="text"
                  value={seedInput}
                  onChange={(e) => setSeedInput(e.target.value)}
                  placeholder="输入种子号"
                  aria-label="地图种子"
                />
                <select
                  value={nationCount}
                  onChange={(e) => setNationCount(Number(e.target.value))}
                  aria-label="国家数量"
                >
                  {[4, 5, 6, 7, 8].map((n) => (
                    <option key={n} value={n}>
                      {n} 国
                    </option>
                  ))}
                </select>
                <button type="submit" className="btn-secondary" disabled={loading}>
                  按种开局
                </button>
              </form>
              <button
                type="button"
                className="btn-primary full-width"
                disabled={loading}
                onClick={() => void createNewSim(undefined, nationCount)}
              >
                {loading ? '正在重绘山河...' : '换一张随机地图开新局'}
              </button>
              {error && <div className="error-msg">{error}</div>}
            </section>

            {winnerBanner && (
              <section className="victory-banner">
                <img
                  src={getSceneUrl('hegemony_victory')}
                  alt="天下大定"
                  className="victory-banner-img"
                  decoding="async"
                  onError={(e) => {
                    e.currentTarget.style.display = 'none';
                  }}
                />
                <div className="victory-banner-overlay">
                  <div className="victory-banner-title">天下大定</div>
                  <div className="victory-banner-text">{winnerBanner}</div>
                  <button
                    type="button"
                    className="btn-primary victory-anthology-btn"
                    onClick={() => void openAnthology()}
                  >
                    翻阅《沧澜通鉴》
                  </button>
                </div>
              </section>
            )}

            {/* Current Quarter Events / Live Streaming Battle Reports (TOP) */}
            {viewedSnap && (
              <section className="card">
                <div className="card-title">
                  <span>
                    {liveReports.length > 0
                      ? '本季实时战报（推演中）'
                      : `第 ${viewedSnap.year} 年 ${SEASON_CN[viewedSnap.season]} · 战报大事`}
                  </span>
                  <span className="muted-tag">
                    {liveReports.length > 0 ? `${liveReports.length} 条动态` : `交战 ${viewedSnap.battles.length} 场`}
                  </span>
                </div>
                <div className="event-list">
                  {liveReports.length > 0 ? (
                    [...liveReports].reverse().map((ev, idx) => (
                      <div key={idx} className={`event-item ${ev.major ? 'major' : ''}`}>
                        {ev.text}
                      </div>
                    ))
                  ) : viewedSnap.events.length === 0 ? (
                    <div className="event-empty">本季各国整军备战，暂未爆发重大变故。</div>
                  ) : (
                    [...viewedSnap.events].reverse().map((ev, idx) => (
                      <div key={idx} className={`event-item ${ev.major ? 'major' : ''}`}>
                        {ev.text}
                      </div>
                    ))
                  )}
                </div>
              </section>
            )}

            {/* Canglan Council Resolution Card (when a council convened this quarter) */}
            {viewedSnap?.council && (
              <section className={`card council-card ${viewedSnap.council.passed ? 'passed' : 'rejected'}`}>
                <div className="card-title">
                  <span>沧澜会盟 · {viewedSnap.council.title}</span>
                  <span className={`council-result-tag ${viewedSnap.council.passed ? 'passed' : 'rejected'}`}>
                    {viewedSnap.council.passed ? '表决通过' : '表决否决'}
                  </span>
                </div>
                <div className="council-outcome">{viewedSnap.council.outcome_text}</div>
                <div className="council-votes">
                  {Object.entries(viewedSnap.council.votes).map(([nid, vote]) => (
                    <span key={nid} className={`vote-chip vote-${vote}`}>
                      {nationById.get(nid)?.name ?? nid}:
                      {vote === 'yes' ? '赞成' : vote === 'no' ? '反对' : '弃权'}
                    </span>
                  ))}
                </div>
              </section>
            )}

            {/* Active & Pending Secret Pacts (God-view Diplomacy tracker) */}
            {viewedSnap?.pacts && viewedSnap.pacts.some((p) => p.status === 'active' || p.status === 'pending') && (
              <section className="card pact-card">
                <div className="card-title">
                  <span>暗流密约（上帝视角）</span>
                  <span className="muted-tag">
                    {viewedSnap.pacts.filter((p) => p.status === 'active').length} 生效 ·{' '}
                    {viewedSnap.pacts.filter((p) => p.status === 'pending').length} 待答复
                  </span>
                </div>
                <div className="pact-list">
                  {viewedSnap.pacts
                    .filter((p) => p.status === 'active' || p.status === 'pending')
                    .map((p) => {
                      const aName = nationById.get(p.proposer_id)?.name ?? p.proposer_id;
                      const bName = nationById.get(p.partner_id)?.name ?? p.partner_id;
                      const tName = p.target_id ? (nationById.get(p.target_id)?.name ?? p.target_id) : '';
                      const remain = Math.max(1, p.due_turn - viewedSnap.turn);
                      const isPending = p.status === 'pending';
                      return (
                        <div key={p.id} className="pact-item">
                          <span className={`pact-tag ${isPending ? 'pending' : ''}`}>
                            {isPending ? '待答复·' : ''}
                            {p.kind === 'joint_attack' ? `共击${tName}` : '互不侵犯'}
                          </span>
                          <span>
                            {aName} {isPending ? '→' : '↔'} {bName}
                            {isPending ? '（待对方下季表态）' : `（余 ${remain} 季）`}
                          </span>
                        </div>
                      );
                    })}
                </div>
              </section>
            )}

            {/* Latest Chronicler Entry (BELOW Battle Reports, streams token-by-token!) */}
            {latestChronicle && (
              <section className="card chronicle-card">
                <div className="card-title chronicle-title">
                  <span className="chronicle-head-left">
                    <PortraitBadge
                      entityId="chronicler"
                      fallbackText="史"
                      accentColor="#5c6f73"
                      size={28}
                      title="沧澜史官"
                    />
                    <span>《沧澜编年史》</span>
                  </span>
                  <div className="chronicle-tts-controls">
                    {activeTtsItem?.kind === 'chronicle' && ttsStatus === 'playing' && (
                      <span className="tts-status-tag playing">
                        {autoRunning ? '[朗读中·完进下季]' : '[朗读中]'}
                      </span>
                    )}
                    {ttsStatus === 'loading' && activeTtsItem?.kind === 'chronicle' && (
                      <span className="tts-status-tag loading">[合成中]</span>
                    )}
                    {ttsStatus === 'error' && ttsError && (
                      <span className="tts-status-tag error" title={ttsError}>
                        [朗读异常]
                      </span>
                    )}
                    <button
                      type="button"
                      className={`tts-mini-btn ${ttsBusy ? 'active' : ''}`}
                      onClick={() => {
                        if (ttsBusy) {
                          stopTts();
                        } else {
                          void speakChronicle(latestChronicle);
                        }
                      }}
                      title={ttsBusy ? '停止朗读当前编年史' : '朗读当前编年史（更多语音选项见顶栏「系统菜单」）'}
                    >
                      {ttsStatus === 'loading' ? '合成中' : ttsStatus === 'playing' ? '停止' : '朗读'}
                    </button>
                  </div>
                </div>
                <div className="chronicle-text">{latestChronicle}</div>
              </section>
            )}

            {llmFailures.length > 0 && (
              <section className="card">
                <div className="card-title">本季模型调用异常归因</div>
                {llmFailures.map((f, i) => (
                  <div key={i} className="error-msg">
                    {f.nation_name}：{f.error}
                  </div>
                ))}
              </section>
            )}

            {selectedProv && (
              <section className="card inspector-card">
                <div className="card-title">
                  <span>
                    {selectedProv.name}
                    {selectedProv.is_capital && <em className="tag-cap">都城</em>}
                    {selectedProv.is_isolated && <em className="tag-cap">孤立断补</em>}
                    {selectedProv.landmark_name && <em className="tag-choke">★{selectedProv.landmark_name}</em>}
                    {selectedProv.resource_name && <em className="tag-port">{selectedProv.resource_name}</em>}
                    {selectedProv.is_chokepoint && <em className="tag-choke">名关</em>}
                    {selectedProv.is_port && <em className="tag-port">良港</em>}
                  </span>
                  <button type="button" className="link-btn" onClick={() => setSelectedProvId(null)}>
                    关闭
                  </button>
                </div>
                <div className="meta-grid">
                  <div>
                    <label>归属</label>
                    <span>
                      {selectedProv.owner_id
                        ? nationById.get(selectedProv.owner_id)?.name ?? selectedProv.owner_id
                        : selectedProv.kind === 'sea'
                          ? '公海航道'
                          : '无主之地'}
                    </span>
                  </div>
                  <div>
                    <label>地形</label>
                    <span>{TERRAIN_CN[selectedProv.terrain] ?? selectedProv.terrain}</span>
                  </div>
                  {selectedProv.kind === 'land' && (
                    <>
                      <div>
                        <label>发展度</label>
                        <span>{selectedProv.development}</span>
                      </div>
                      <div>
                        <label>中央控制力</label>
                        <span>{selectedProv.control}%</span>
                      </div>
                      <div>
                        <label>动荡度</label>
                        <span>{selectedProv.unrest}%</span>
                      </div>
                      <div>
                        <label>驻军</label>
                        <span>{selectedProv.garrison.toLocaleString()}</span>
                      </div>
                      <div>
                        <label>季产钱 / 粮</label>
                        <span>
                          {selectedProv.gold_yield} / {selectedProv.food_yield}
                        </span>
                      </div>
                    </>
                  )}
                  <div>
                    <label>连通陆 / 海</label>
                    <span>
                      {selectedProv.neighbors.length} / {selectedProv.sea_neighbors.length}
                    </span>
                  </div>
                </div>
              </section>
            )}

            <section className="card">
              <div className="card-title">
                <span>天下诸侯排行</span>
                <button
                  type="button"
                  className="link-btn"
                  onClick={() => { setGovFocusEntity(null); setGovTab('entities'); setGovOpen(true); }}
                >
                  分配各国 LLM
                </button>
              </div>
              <div className="nation-list">
                {sortedNations.map((n) => {
                  const routeKey = `nation:default:${n.id}`;
                  const routeMeta = resolvedModels[routeKey];
                  return (
                    <div
                      key={n.id}
                      className={`nation-item ${n.is_alive === false ? 'dead' : ''} ${selectedNationId === n.id ? 'selected' : ''}`}
                      onClick={() => {
                        if (n.is_alive === false) return;
                        setSelectedProvId(null);
                        setSelectedNationId((prev) => (prev === n.id ? null : n.id));
                      }}
                    >
                      <PortraitBadge
                        entityId={n.id}
                        fallbackText={n.short_name}
                        accentColor={n.color}
                        size={40}
                        dead={n.is_alive === false}
                        title={`${n.name} · ${n.archetype}`}
                      />
                      <div className="nation-info">
                        <div className="nation-row">
                          <strong>{n.name}</strong>
                          <div className="nation-badges">
                            {routeMeta && (
                              routeMeta.profile === '【规则】' ? (
                                <span className="llm-rule-badge" title="由系统内置规则引擎控制">
                                  【规则】
                                </span>
                              ) : (
                                <span
                                  className="llm-active-badge"
                                  title={`LLM 控制 · 档案：${routeMeta.profile} · 模型：${routeMeta.model}（${routeMeta.inherited ? '继承主LLM' : '独立档案'}）`}
                                >
                                  {routeMeta.model || routeMeta.profile}
                                </span>
                              )
                            )}
                            <span className={`tier-badge tier-${n.tier}`}>
                              {n.is_alive === false ? '已亡国' : TIER_CN[n.tier]}
                            </span>
                            <button
                              type="button"
                              className="btn-mini-llm"
                              title="配置该国独立 LLM 或继承主模型"
                              onClick={(e) => {
                                e.stopPropagation();
                                setGovFocusEntity(routeKey);
                                setGovTab('entities');
                                setGovOpen(true);
                              }}
                            >
                              LLM
                            </button>
                          </div>
                        </div>
                        <div className="nation-sub">
                          {n.province_count} 郡 · 兵 {n.manpower.toLocaleString()} · 钱 {n.treasury}
                          {typeof n.gold_delta === 'number' && n.gold_delta !== 0 && (
                            <span className={n.gold_delta > 0 ? 'delta-pos' : 'delta-neg'}>
                              ({n.gold_delta > 0 ? `+${n.gold_delta}` : n.gold_delta})
                            </span>
                          )}{' '}
                          · 粮 {n.food}
                        </div>
                        {n.monarch && n.is_alive !== false && (
                          <div className="nation-monarch-row">
                            <span className="monarch-name">
                              第{n.monarch.generation}代 {n.monarch.name} · {n.monarch.age}岁
                            </span>
                            {n.monarch.traits.map((tid) => (
                              <span
                                key={tid}
                                className={`trait-monarch ${TRAIT_CN[tid]?.negative ? 'negative' : ''}`}
                                title={TRAIT_CN[tid]?.desc ?? tid}
                              >
                                {TRAIT_CN[tid]?.name ?? tid}
                              </span>
                            ))}
                            {typeof n.reputation === 'number' && (
                              <span
                                className={`rep-badge ${n.reputation < 75 ? 'low' : n.reputation >= 95 ? 'high' : ''}`}
                                title="天下信誉（履约上升，背刺/爽约暴跌）"
                              >
                                信誉{n.reputation}
                              </span>
                            )}
                          </div>
                        )}
                        {n.is_alive !== false && viewedSnap?.heroes && (() => {
                          const ownHeroes = viewedSnap.heroes.filter(
                            (h) => h.status === 'active' && h.nation_id === n.id,
                          );
                          const prisoners = viewedSnap.heroes.filter(
                            (h) => h.status === 'captured' && h.captor_id === n.id,
                          );
                          if (ownHeroes.length === 0 && prisoners.length === 0) return null;
                          return (
                            <div className="nation-heroes-row">
                              {ownHeroes.map((h) => (
                                <span
                                  key={h.id}
                                  className={`hero-chip ${h.role} ${h.loyalty <= 68 ? 'wavering' : ''}`}
                                  title={`${h.title} · ${h.role === 'general' ? `武略 ${h.valor}` : `谋略 ${h.wit}`} · 忠诚 ${h.loyalty}${h.wins > 0 ? ` · 胜绩 ${h.wins}` : ''}${h.loyalty <= 68 ? '（忠诚动摇，易被敌国策反）' : ''}`}
                                >
                                  <img
                                    src={getAvatarUrl(h.id)}
                                    alt={h.name}
                                    className="hero-mini-avatar"
                                    loading="lazy"
                                    onError={(e) => {
                                      e.currentTarget.style.display = 'none';
                                    }}
                                  />
                                  <span>
                                    {h.role === 'general' ? '将' : '谋'}·{h.name}({h.loyalty})
                                  </span>
                                </span>
                              ))}
                              {prisoners.map((p) => (
                                <span
                                  key={p.id}
                                  className="hero-chip prisoner"
                                  title={`关押敌俘：${p.title}${p.name}（忠诚 ${p.loyalty}，可劝降/斩杀/索赎）`}
                                >
                                  <img
                                    src={getAvatarUrl(p.id)}
                                    alt={p.name}
                                    className="hero-mini-avatar"
                                    loading="lazy"
                                    onError={(e) => {
                                      e.currentTarget.style.display = 'none';
                                    }}
                                  />
                                  <span>俘·{p.name}</span>
                                </span>
                              ))}
                            </div>
                          );
                        })()}
                        {((n.laws && n.laws.length > 0) || (n.buildings && n.buildings.length > 0)) && (
                          <div className="nation-traits">
                            {n.laws?.map((lid) => (
                              <span key={lid} className="trait-law">{LAW_CN[lid] ?? lid}</span>
                            ))}
                            {n.buildings?.map((bid) => (
                              <span key={bid} className="trait-bld">{BLD_CN[bid] ?? bid}</span>
                            ))}
                          </div>
                        )}
                        {n.last_edict && n.is_alive !== false && (
                          <div className="nation-edict">{n.last_edict}</div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          </div>
        )}
      </aside>

      {/* Right Collapsible Live Monarch Decision Feed */}
      <DecisionFeedPanel
        open={rightPanelOpen}
        onToggle={() => setRightPanelOpen((v) => !v)}
        viewedSnap={viewedSnap}
        decisionCards={decisionCards}
        thinkingActor={thinkingActor}
        activeTtsItem={activeTtsItem}
        ttsQueueCount={ttsQueueCount}
        onStopTts={stopTts}
        onSpeakSecretNote={speakSecretNote}
      />

      {/* Bottom Interactive Quarterly Timeline Bar */}
      <TimelineFooter
        hasSim={Boolean(sim)}
        loading={loading}
        stepping={stepping}
        autoRunning={autoRunning}
        ttsBusy={ttsBusy}
        currentTurn={sim?.current_turn ?? 0}
        viewedSnap={viewedSnap}
        isViewingHistory={isViewingHistory}
        onToggleAuto={() => {
          setAutoRunning((v) => {
            if (v) stopTts();
            return !v;
          });
        }}
        onStepLLM={() => void stepSimLLM()}
        onJumpTurn={(turn) => void jumpToTurn(turn)}
        onFork={() => void forkAtViewedTurn()}
      />

      <GovernanceModal
        open={govOpen}
        initialTab={govTab}
        focusEntityId={govFocusEntity}
        saveId={sim?.sim_id ?? 'default'}
        nations={viewedSnap?.nations ?? []}
        onClose={() => setGovOpen(false)}
        onConfigUpdated={handleConfigUpdated}
      />

      <AnthologyModal
        open={anthologyOpen}
        loading={anthologyLoading}
        data={anthologyData}
        onClose={() => setAnthologyOpen(false)}
        onJumpToEvent={handleAnthologyJump}
      />

      <AudioSettingsModal
        open={audioModalOpen}
        voiceMasterEnabled={voiceMasterEnabled}
        voiceVolume={voiceVolume}
        ttsEnabled={ttsEnabled}
        secretTtsEnabled={secretTtsEnabled}
        ttsVoice={ttsVoice}
        bgmEnabled={bgmEnabled}
        bgmVolume={bgmVolume}
        onClose={() => setAudioModalOpen(false)}
        onVoiceMasterChange={setVoiceMasterEnabled}
        onVoiceVolumeChange={setVoiceVolume}
        onTtsEnabledChange={(checked) => {
          setTtsEnabled(checked);
          if (!checked && activeTtsItem?.kind === 'chronicle') stopTts();
        }}
        onSecretTtsEnabledChange={(checked) => {
          setSecretTtsEnabled(checked);
          if (!checked && activeTtsItem?.kind === 'secret_note') stopTts();
        }}
        onTtsVoiceChange={(nextVoice) => {
          setTtsVoice(nextVoice);
          if (activeTtsItem?.kind === 'chronicle' && ttsStatus === 'playing') {
            void speakChronicle(latestChronicle, nextVoice, true);
          }
        }}
        onBgmEnabledChange={(next) => {
          setBgmEnabled(next);
          if (next) bgmRef.current?.tryStart();
        }}
        onBgmVolumeChange={(v) => {
          setBgmVolume(v);
          bgmRef.current?.tryStart();
        }}
      />

      <SavesModal
        open={savesOpen}
        saveList={saveList}
        currentSimId={sim?.sim_id ?? null}
        loading={loading}
        onClose={() => setSavesOpen(false)}
        onLoad={(id) => void loadSaveById(id)}
        onDelete={(id) => void deleteSaveById(id)}
      />
    </div>
  );
};
export default App;
