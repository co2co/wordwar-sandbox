import React from 'react';
import { TTS_VOICES } from '../constants/gameMeta';

interface AudioSettingsModalProps {
  open: boolean;
  voiceMasterEnabled: boolean;
  voiceVolume: number;
  ttsEnabled: boolean;
  secretTtsEnabled: boolean;
  ttsVoice: string;
  bgmEnabled: boolean;
  bgmVolume: number;
  onClose: () => void;
  onVoiceMasterChange: (checked: boolean) => void;
  onVoiceVolumeChange: (val: number) => void;
  onTtsEnabledChange: (checked: boolean) => void;
  onSecretTtsEnabledChange: (checked: boolean) => void;
  onTtsVoiceChange: (voice: string) => void;
  onBgmEnabledChange: (checked: boolean) => void;
  onBgmVolumeChange: (val: number) => void;
}

export const AudioSettingsModal: React.FC<AudioSettingsModalProps> = ({
  open,
  voiceMasterEnabled,
  voiceVolume,
  ttsEnabled,
  secretTtsEnabled,
  ttsVoice,
  bgmEnabled,
  bgmVolume,
  onClose,
  onVoiceMasterChange,
  onVoiceVolumeChange,
  onTtsEnabledChange,
  onSecretTtsEnabledChange,
  onTtsVoiceChange,
  onBgmEnabledChange,
  onBgmVolumeChange,
}) => {
  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-panel audio-modal-panel"
        style={{ width: 'min(480px, 92vw)' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <strong>音量音效设置</strong>
          <button type="button" className="icon-btn" onClick={onClose}>×</button>
        </div>
        <div className="modal-body">
          <div className="audio-section">
            <div className="audio-section-head">
              <label className="audio-toggle-label">
                <input
                  type="checkbox"
                  checked={voiceMasterEnabled}
                  onChange={(e) => onVoiceMasterChange(e.target.checked)}
                />
                <strong>语音朗读（史官编年史 &amp; 国主密信）</strong>
              </label>
              <span className="audio-pct">{voiceMasterEnabled ? `${voiceVolume}%` : '已关闭'}</span>
            </div>
            <div className="audio-slider-row">
              <span className="muted-tag">音量</span>
              <input
                type="range"
                min={0}
                max={100}
                value={voiceVolume}
                disabled={!voiceMasterEnabled}
                onChange={(e) => onVoiceVolumeChange(Number(e.target.value))}
                aria-label="语音朗读音量"
              />
            </div>
            <div className={`audio-sub-options ${!voiceMasterEnabled ? 'disabled' : ''}`}>
              <label className="audio-sub-check">
                <input
                  type="checkbox"
                  checked={ttsEnabled}
                  disabled={!voiceMasterEnabled}
                  onChange={(e) => onTtsEnabledChange(e.target.checked)}
                />
                <span>每季自动朗读《沧澜编年史》</span>
              </label>
              <label className="audio-sub-check">
                <input
                  type="checkbox"
                  checked={secretTtsEnabled}
                  disabled={!voiceMasterEnabled}
                  onChange={(e) => onSecretTtsEnabledChange(e.target.checked)}
                />
                <span>国主密信分音色实时朗读</span>
              </label>
              <div className="audio-voice-row">
                <span>史官朗读音色</span>
                <select
                  className="tts-voice-select"
                  value={ttsVoice}
                  disabled={!voiceMasterEnabled}
                  onChange={(e) => onTtsVoiceChange(e.target.value)}
                  aria-label="史官朗读音色"
                >
                  {TTS_VOICES.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>

          <div className="audio-section">
            <div className="audio-section-head">
              <label className="audio-toggle-label">
                <input
                  type="checkbox"
                  checked={bgmEnabled}
                  onChange={(e) => onBgmEnabledChange(e.target.checked)}
                />
                <strong>背景音乐（8-bit 沧澜三国古韵 BGM）</strong>
              </label>
              <span className="audio-pct">{bgmEnabled ? `${bgmVolume}%` : '已关闭'}</span>
            </div>
            <div className="audio-slider-row">
              <span className="muted-tag">音量</span>
              <input
                type="range"
                min={0}
                max={100}
                value={bgmVolume}
                disabled={!bgmEnabled}
                onChange={(e) => onBgmVolumeChange(Number(e.target.value))}
                aria-label="背景音乐音量"
              />
            </div>
            <div className="audio-tip">
              采用经典 8-bit 东方五声音阶三声部实时合成；史官或国主朗读期间，BGM 将自动柔和压低避让人声。
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
