import { useCallback, useEffect, useRef, useState } from 'react';

export type NarrationStatus = 'idle' | 'loading' | 'playing' | 'error';

export interface PresentationStep {
  id: string;
  kind: 'secret_note' | 'chronicle' | 'event';
  label: string;
  /** 待朗读台词；为空表示纯状态/结算事件 */
  text?: string;
  /** 说话人或行动者标识，用于匹配 /api/tts/speak 音色 */
  entityId?: string;
  voiceOverride?: string;
  /** 用于 UI 高亮当前发言国家 */
  nationId?: string;
  /** 唯一揭晓钩子：仅当队列消费到本条时执行 */
  onReveal?: () => void;
  /** 无语音事件的默认演出停顿（毫秒），默认 0 */
  pauseAfterMs?: number;
}

interface InternalStep extends PresentationStep {
  audioPromise?: Promise<Blob | null>;
  abortController?: AbortController;
}

export interface ActiveNarrationItem {
  id: string;
  kind: 'secret_note' | 'chronicle';
  label: string;
  text: string;
  entityId?: string;
  voiceOverride?: string;
  nationId?: string;
}

interface UseNarrationOptions {
  /** 总语音开关（关闭时 enqueueStep 零延迟直通 onReveal） */
  enabled: boolean;
  /** 音量 0~100 */
  volume: number;
}

const INITIAL_PLAY_TIMEOUT_MS = 20_000;

async function fetchTtsAudioBlob(
  text: string,
  entityId: string | undefined,
  voiceOverride: string | undefined,
  signal: AbortSignal,
): Promise<Blob> {
  const payload: Record<string, string> = { text };
  if (entityId) payload.entity_id = entityId;
  if (voiceOverride) payload.voice = voiceOverride;

  const resp = await fetch('/api/tts/speak', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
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
  return await resp.blob();
}

/**
 * 音画同步导演队列 Hook：
 * - 语音关闭时零延迟直通 onReveal；
 * - 语音开启时入队瞬间后台并发预取 TTS 音频，按 FIFO 顺序在播放同一帧执行 onReveal；
 * - 严格区分 flushAndStop（跳过演出/关语音：刷出所有剩余 onReveal）与 stop（切局/卸载：丢弃旧队列）；
 * - 单条播放带超时兜底，绝不卡死整局。
 */
export function useNarration({ enabled, volume }: UseNarrationOptions) {
  const [ttsStatus, setTtsStatus] = useState<NarrationStatus>('idle');
  const [ttsError, setTtsError] = useState<string | null>(null);
  const [activeItem, setActiveItem] = useState<ActiveNarrationItem | null>(null);
  const [queueCount, setQueueCount] = useState<number>(0);
  const [presenting, setPresenting] = useState<boolean>(false);

  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const volumeRef = useRef(volume);
  volumeRef.current = volume;

  const queueRef = useRef<InternalStep[]>([]);
  const processingRef = useRef(false);
  const generationRef = useRef(0);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const activeStepFinishRef = useRef<(() => void) | null>(null);
  const idleWaitersRef = useRef<(() => void)[]>([]);

  const notifyIdleWaiters = useCallback(() => {
    const waiters = idleWaitersRef.current.splice(0);
    for (const resolve of waiters) {
      resolve();
    }
  }, []);

  const stopActivePlayback = useCallback(() => {
    if (activeStepFinishRef.current) {
      const fn = activeStepFinishRef.current;
      activeStepFinishRef.current = null;
      fn();
    }
    if (audioRef.current) {
      audioRef.current.onloadedmetadata = null;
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
  }, []);

  /** 开新局 / 切会话 / 卸载：递增代次并丢弃全部剩余队列（绝不执行旧会话 onReveal） */
  const stop = useCallback(() => {
    generationRef.current += 1;
    const dropped = queueRef.current.splice(0);
    for (const st of dropped) {
      st.abortController?.abort();
    }
    processingRef.current = false;
    stopActivePlayback();
    setActiveItem(null);
    setQueueCount(0);
    setPresenting(false);
    setTtsStatus('idle');
    setTtsError(null);
    notifyIdleWaiters();
  }, [stopActivePlayback, notifyIdleWaiters]);

  /** 跳过当前演出 / 关闭语音：立即停止播音，依次执行剩余条目的 onReveal 刷出全文与终态 */
  const flushAndStop = useCallback(() => {
    generationRef.current += 1;
    const remaining = queueRef.current.splice(0);
    processingRef.current = false;
    stopActivePlayback();
    for (const st of remaining) {
      st.abortController?.abort();
      try {
        st.onReveal?.();
      } catch {
        // 保证单条回调异常不阻塞其余条目刷出
      }
    }
    setActiveItem(null);
    setQueueCount(0);
    setPresenting(false);
    setTtsStatus('idle');
    setTtsError(null);
    notifyIdleWaiters();
  }, [stopActivePlayback, notifyIdleWaiters]);

  const waitForIdle = useCallback((): Promise<void> => {
    if (!processingRef.current && queueRef.current.length === 0) {
      return Promise.resolve();
    }
    return new Promise<void>((resolve) => {
      idleWaitersRef.current.push(resolve);
    });
  }, []);

  const drainQueue = useCallback(async () => {
    if (processingRef.current) return;
    processingRef.current = true;
    setPresenting(true);
    const gen = generationRef.current;

    try {
      while (queueRef.current.length > 0 && gen === generationRef.current) {
        const step = queueRef.current.shift()!;
        setQueueCount(queueRef.current.length);

        const trimmedText = (step.text || '').trim();
        // 1. 纯状态/结算事件（无台词）：揭晓并短暂停顿以保留节奏
        if (!trimmedText || !enabledRef.current) {
          if (gen !== generationRef.current) break;
          try {
            step.onReveal?.();
          } catch {
            // ignore reveal error
          }
          const pauseMs = enabledRef.current ? (step.pauseAfterMs ?? 0) : 0;
          if (pauseMs > 0 && gen === generationRef.current) {
            await new Promise<void>((resolve) => {
              const timer = window.setTimeout(() => {
                if (activeStepFinishRef.current === cancelPause) {
                  activeStepFinishRef.current = null;
                }
                resolve();
              }, pauseMs);
              const cancelPause = () => {
                window.clearTimeout(timer);
                resolve();
              };
              activeStepFinishRef.current = cancelPause;
            });
          }
          continue;
        }

        // 2. 有台词的演出条目：等待后台预取的音频 Promise，然后同一帧揭晓文字 + 播放语音
        const narrationItem: ActiveNarrationItem = {
          id: step.id,
          kind: step.kind === 'chronicle' ? 'chronicle' : 'secret_note',
          label: step.label,
          text: trimmedText,
          entityId: step.entityId,
          voiceOverride: step.voiceOverride,
          nationId: step.nationId,
        };
        setActiveItem(narrationItem);
        setTtsStatus('loading');
        setTtsError(null);

        let blob: Blob | null = null;
        let fetchErrMsg: string | null = null;
        try {
          if (step.audioPromise) {
            blob = await step.audioPromise;
          } else {
            const ctrl = new AbortController();
            step.abortController = ctrl;
            blob = await fetchTtsAudioBlob(trimmedText, step.entityId, step.voiceOverride, ctrl.signal);
          }
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') {
            if (gen !== generationRef.current) break;
          } else {
            fetchErrMsg = err instanceof Error ? err.message : '语音合成失败';
          }
        }

        if (gen !== generationRef.current) break;

        // 同一帧揭晓文字与角色高亮，绝不提前剧透，也不因 TTS 失败丢失文字
        try {
          step.onReveal?.();
        } catch {
          // ignore reveal error
        }

        if (!blob) {
          if (fetchErrMsg) {
            setTtsError(fetchErrMsg);
            if (queueRef.current.length === 0) {
              setTtsStatus('error');
            }
          }
          continue;
        }

        const url = URL.createObjectURL(blob);
        audioUrlRef.current = url;
        if (!audioRef.current) {
          audioRef.current = new Audio();
        }
        const audio = audioRef.current;

        try {
          await new Promise<void>((resolve, reject) => {
            let settled = false;
            let playTimer: number | null = null;

            const clearTimer = () => {
              if (playTimer !== null) {
                window.clearTimeout(playTimer);
                playTimer = null;
              }
            };

            const cleanup = () => {
              clearTimer();
              audio.onloadedmetadata = null;
              audio.onended = null;
              audio.onerror = null;
              if (activeStepFinishRef.current === finish) {
                activeStepFinishRef.current = null;
              }
              if (audioUrlRef.current === url) {
                URL.revokeObjectURL(url);
                audioUrlRef.current = null;
              }
            };

            const finish = () => {
              if (settled) return;
              settled = true;
              cleanup();
              resolve();
            };

            const armTimeout = (ms: number) => {
              clearTimer();
              playTimer = window.setTimeout(() => {
                // 单条播放超时兜底，强制推进队列，绝不卡死整局
                audio.pause();
                finish();
              }, ms);
            };

            activeStepFinishRef.current = finish;
            armTimeout(INITIAL_PLAY_TIMEOUT_MS);

            audio.onloadedmetadata = () => {
              if (Number.isFinite(audio.duration) && audio.duration > 0) {
                const adaptiveMs = Math.max(15_000, Math.ceil(audio.duration * 1000) + 5_000);
                armTimeout(adaptiveMs);
              }
            };
            audio.onended = finish;
            audio.onerror = () => {
              if (settled) return;
              settled = true;
              cleanup();
              reject(new Error('音频播放失败'));
            };

            audio.src = url;
            audio.volume = enabledRef.current
              ? Math.max(0, Math.min(1, volumeRef.current / 100))
              : 0;

            audio
              .play()
              .then(() => {
                if (gen !== generationRef.current) {
                  audio.pause();
                  finish();
                  return;
                }
                setTtsStatus('playing');
              })
              .catch((playErr) => {
                if (settled) return;
                settled = true;
                cleanup();
                reject(playErr);
              });
          });
        } catch (playErr) {
          if (gen !== generationRef.current) break;
          setTtsError(playErr instanceof Error ? playErr.message : '语音朗读失败');
          if (queueRef.current.length === 0) {
            setTtsStatus('error');
          }
        }
      }
    } finally {
      if (gen === generationRef.current) {
        processingRef.current = false;
        setActiveItem(null);
        setQueueCount(0);
        setPresenting(false);
        setTtsStatus((prev) => (prev === 'error' ? 'error' : 'idle'));
        notifyIdleWaiters();
      }
    }
  }, [notifyIdleWaiters]);

  /**
   * 入队演出步骤：
   * - 语音关闭时零延迟直通 onReveal；
   * - 语音开启且含 text 时，入队瞬间即刻发起后台 TTS 音频预取 Promise。
   */
  const enqueueStep = useCallback(
    (step: PresentationStep, options?: { interrupt?: boolean; forceQueue?: boolean }) => {
      const interrupt = Boolean(options?.interrupt);
      const forceQueue = Boolean(options?.forceQueue);

      if (!enabledRef.current && !forceQueue) {
        step.onReveal?.();
        return;
      }

      if (interrupt) {
        stop();
      }

      const internal: InternalStep = { ...step };
      const trimmed = (step.text || '').trim();
      if (trimmed && enabledRef.current) {
        internal.text = trimmed;
        const ctrl = new AbortController();
        internal.abortController = ctrl;
        // 入队瞬间并发预取 TTS 音频（吞掉预取阶段的未捕获拒绝，交由消费端统一处理）
        internal.audioPromise = fetchTtsAudioBlob(
          trimmed,
          step.entityId,
          step.voiceOverride,
          ctrl.signal,
        ).catch((err) => {
          if (err instanceof DOMException && err.name === 'AbortError') {
            return null;
          }
          throw err;
        });
        // 避免预取先于消费完成时触发 unhandledrejection
        internal.audioPromise.catch(() => {});
      }

      queueRef.current.push(internal);
      setQueueCount(queueRef.current.length);
      if (!processingRef.current) {
        void drainQueue();
      }
    },
    [stop, drainQueue],
  );

  // 音量实时生效
  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.volume = enabled ? Math.max(0, Math.min(1, volume / 100)) : 0;
    }
  }, [enabled, volume]);

  // 语音总开关从开切为关：按规范执行 flushAndStop，刷出所有尚未揭晓的文字与结算
  const prevEnabledRef = useRef(enabled);
  useEffect(() => {
    if (prevEnabledRef.current && !enabled) {
      flushAndStop();
    }
    prevEnabledRef.current = enabled;
  }, [enabled, flushAndStop]);

  // 组件卸载时彻底停止并丢弃队列
  useEffect(() => () => stop(), [stop]);

  const speaking = ttsStatus === 'loading' || ttsStatus === 'playing' || activeItem !== null;

  return {
    enqueueStep,
    flushAndStop,
    stop,
    waitForIdle,
    presenting,
    speaking,
    activeItem,
    queueCount,
    ttsStatus,
    ttsError,
  };
}
