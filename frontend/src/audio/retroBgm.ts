/**
 * 8-bit ROTK-inspired (类三国志 / 霸王的大陆) Pentatonic Chiptune BGM Synthesizer.
 * Pure Web Audio API, zero external assets, 3-voice arrangement:
 *  - Lead: filtered square wave (Eastern D-minor pentatonic melody)
 *  - Harmony/Arp: triangle wave (guzheng-like pentatonic broken chords)
 *  - Bass + Soft War Drum: low triangle bassline + filtered noise pulse
 * Supports real-time volume slider, hard on/off toggle, and automatic TTS ducking.
 */

// Frequencies in Hz (D minor / F major Chinese Pentatonic: D, F, G, A, C)
const NOTE: Record<string, number> = {
  D2: 73.42,
  F2: 87.31,
  G2: 98.0,
  A2: 110.0,
  C3: 130.81,
  D3: 146.83,
  F3: 174.61,
  G3: 196.0,
  A3: 220.0,
  C4: 261.63,
  D4: 293.66,
  E4: 329.63,
  F4: 349.23,
  G4: 392.0,
  A4: 440.0,
  C5: 523.25,
  D5: 587.33,
  F5: 698.46,
};

// 64 eighth-note steps (8 bars of 4/4 at ~108 BPM -> grand, contemplative Eastern strategy loop)
const LEAD_PATTERN: (string | null)[] = [
  // Bar 1-2: 苍茫山河开篇 (Dm -> C)
  'D4', null, 'F4', 'G4', 'A4', null, 'G4', 'F4',
  'G4', null, 'F4', 'D4', 'C4', null, null, null,
  // Bar 3-4: 群雄逐鹿起势 (Bb/F -> A)
  'F4', null, 'G4', 'A4', 'C5', null, 'A4', 'G4',
  'A4', null, null, 'G4', 'A4', null, null, null,
  // Bar 5-6: 金戈铁马高昂 (Dm -> G -> F)
  'D5', null, 'C5', 'A4', 'C5', 'A4', 'G4', 'F4',
  'G4', null, 'A4', 'G4', 'F4', null, 'D4', null,
  // Bar 7-8: 归于沉稳回旋 (C -> Am -> Dm)
  'C4', 'D4', 'F4', 'G4', 'A4', null, 'G4', 'F4',
  'D4', null, 'C4', 'D4', 'D4', null, null, null,
];

const ARP_PATTERN: (string | null)[] = [
  'D3', 'A3', 'F3', 'A3', 'D3', 'A3', 'F3', 'A3',
  'C3', 'G3', 'C4', 'G3', 'C3', 'G3', 'C4', 'G3',
  'F3', 'C4', 'A3', 'C4', 'F3', 'C4', 'A3', 'C4',
  'A2', 'E4', 'A3', 'C4', 'A2', 'A3', 'G3', 'E4',
  'D3', 'A3', 'D4', 'A3', 'G2', 'D3', 'G3', 'D3',
  'F3', 'C4', 'A3', 'C4', 'D3', 'A3', 'F3', 'A3',
  'C3', 'G3', 'C4', 'G3', 'A2', 'E4', 'A3', 'G3',
  'D3', 'A3', 'F3', 'A3', 'D3', 'A3', 'D4', 'A3',
];

const BASS_PATTERN: (string | null)[] = [
  'D2', null, null, 'A2', 'D2', null, null, null,
  'C3', null, null, 'G2', 'C3', null, null, null,
  'F2', null, null, 'C3', 'F2', null, null, null,
  'A2', null, null, 'G2', 'A2', null, null, null,
  'D2', null, 'D2', null, 'G2', null, 'G2', null,
  'F2', null, null, 'C3', 'D2', null, null, null,
  'C3', null, null, 'G2', 'A2', null, null, null,
  'D2', null, 'A2', null, 'D2', null, null, null,
];

// Subtle war drum accent on strong beats (1 = deep taiko thump, 2 = light rim tap)
const DRUM_PATTERN: number[] = [
  1, 0, 0, 2, 0, 0, 2, 0,
  1, 0, 0, 2, 0, 0, 1, 2,
];

export class RetroSanguoBgm {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private noiseBuffer: AudioBuffer | null = null;
  private timerId: number | null = null;
  private nextNoteTime = 0;
  private stepIdx = 0;

  private enabled = true;
  private volume = 0.5; // 0.0 .. 1.0 (default 50%)
  private ducked = false;
  private running = false;

  private readonly stepDuration = 0.275; // ~109 BPM eighth-note step

  private ensureContext(): AudioContext | null {
    if (typeof window === 'undefined') return null;
    if (!this.ctx) {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioCtx) return null;
      this.ctx = new AudioCtx();
      this.masterGain = this.ctx.createGain();
      this.masterGain.gain.value = this.effectiveGain();
      this.masterGain.connect(this.ctx.destination);
      this.noiseBuffer = this.createNoiseBuffer(this.ctx);
    }
    return this.ctx;
  }

  private createNoiseBuffer(ctx: AudioContext): AudioBuffer {
    const length = Math.floor(ctx.sampleRate * 0.12);
    const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < length; i++) {
      data[i] = (Math.random() * 2 - 1) * Math.exp(-i / (length * 0.25));
    }
    return buffer;
  }

  private effectiveGain(): number {
    if (!this.enabled || this.volume <= 0.001) return 0;
    // Scale 8-bit master level cleanly so 50% feels comfortable alongside speech
    const base = this.volume * 0.28;
    return this.ducked ? base * 0.32 : base;
  }

  private applyGainSmooth() {
    if (!this.ctx || !this.masterGain) return;
    const now = this.ctx.currentTime;
    this.masterGain.gain.cancelScheduledValues(now);
    this.masterGain.gain.setTargetAtTime(this.effectiveGain(), now, 0.06);
  }

  public setEnabled(enabled: boolean) {
    this.enabled = enabled;
    if (!enabled) {
      this.stopScheduler();
      this.applyGainSmooth();
    } else {
      this.tryStart();
    }
  }

  public setVolume(vol01: number) {
    this.volume = Math.max(0, Math.min(1, vol01));
    this.applyGainSmooth();
  }

  public setDucked(ducked: boolean) {
    if (this.ducked === ducked) return;
    this.ducked = ducked;
    this.applyGainSmooth();
  }

  /** Call on user gesture (click/keydown) to unlock AudioContext and start BGM if enabled. */
  public tryStart() {
    if (!this.enabled) return;
    const ctx = this.ensureContext();
    if (!ctx) return;
    if (ctx.state === 'suspended') {
      void ctx.resume().then(() => {
        if (this.enabled && !this.running) {
          this.startScheduler();
        }
        this.applyGainSmooth();
      });
      return;
    }
    if (!this.running) {
      this.startScheduler();
    }
    this.applyGainSmooth();
  }

  private startScheduler() {
    if (!this.ctx || this.running) return;
    this.running = true;
    this.nextNoteTime = this.ctx.currentTime + 0.06;
    this.timerId = window.setInterval(() => this.schedulerTick(), 60);
  }

  private stopScheduler() {
    this.running = false;
    if (this.timerId !== null) {
      window.clearInterval(this.timerId);
      this.timerId = null;
    }
  }

  public dispose() {
    this.stopScheduler();
    if (this.ctx) {
      void this.ctx.close();
      this.ctx = null;
      this.masterGain = null;
      this.noiseBuffer = null;
    }
  }

  private schedulerTick() {
    if (!this.ctx || !this.enabled || this.ctx.state !== 'running') return;
    const lookahead = 0.18;
    while (this.nextNoteTime < this.ctx.currentTime + lookahead) {
      this.scheduleStep(this.stepIdx, this.nextNoteTime);
      this.nextNoteTime += this.stepDuration;
      this.stepIdx = (this.stepIdx + 1) % LEAD_PATTERN.length;
    }
  }

  private scheduleStep(step: number, time: number) {
    if (!this.ctx || !this.masterGain) return;
    const leadNote = LEAD_PATTERN[step];
    const arpNote = ARP_PATTERN[step];
    const bassNote = BASS_PATTERN[step];
    const drum = DRUM_PATTERN[step % DRUM_PATTERN.length];

    if (leadNote && NOTE[leadNote]) {
      this.playChipNote(NOTE[leadNote], time, this.stepDuration * 1.45, 'square', 0.30, 1700);
    }
    if (arpNote && NOTE[arpNote]) {
      this.playChipNote(NOTE[arpNote], time, this.stepDuration * 0.85, 'triangle', 0.22, 2200);
    }
    if (bassNote && NOTE[bassNote]) {
      this.playChipNote(NOTE[bassNote], time, this.stepDuration * 1.85, 'triangle', 0.42, 650);
    }
    if (drum === 1) {
      this.playWarDrum(time, true);
    } else if (drum === 2) {
      this.playWarDrum(time, false);
    }
  }

  private playChipNote(
    freq: number,
    startTime: number,
    duration: number,
    type: OscillatorType,
    peakGain: number,
    filterCutoff: number,
  ) {
    if (!this.ctx || !this.masterGain) return;
    const osc = this.ctx.createOscillator();
    const filter = this.ctx.createBiquadFilter();
    const gain = this.ctx.createGain();

    osc.type = type;
    osc.frequency.setValueAtTime(freq, startTime);

    filter.type = 'lowpass';
    filter.frequency.setValueAtTime(filterCutoff, startTime);

    gain.gain.setValueAtTime(0.0001, startTime);
    gain.gain.linearRampToValueAtTime(peakGain, startTime + 0.014);
    gain.gain.exponentialRampToValueAtTime(peakGain * 0.55, startTime + duration * 0.45);
    gain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

    osc.connect(filter);
    filter.connect(gain);
    gain.connect(this.masterGain);

    osc.start(startTime);
    osc.stop(startTime + duration + 0.02);
  }

  private playWarDrum(startTime: number, heavy: boolean) {
    if (!this.ctx || !this.masterGain || !this.noiseBuffer) return;
    const src = this.ctx.createBufferSource();
    src.buffer = this.noiseBuffer;

    const filter = this.ctx.createBiquadFilter();
    filter.type = 'bandpass';
    filter.frequency.setValueAtTime(heavy ? 120 : 480, startTime);
    filter.Q.setValueAtTime(heavy ? 1.4 : 2.2, startTime);

    const gain = this.ctx.createGain();
    gain.gain.setValueAtTime(heavy ? 0.24 : 0.07, startTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, startTime + (heavy ? 0.11 : 0.05));

    src.connect(filter);
    filter.connect(gain);
    gain.connect(this.masterGain);

    src.start(startTime);
    src.stop(startTime + 0.12);
  }
}
