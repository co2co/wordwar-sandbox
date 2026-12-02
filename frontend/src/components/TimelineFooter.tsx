import React from 'react';
import { SEASON_CN } from '../constants/gameMeta';
import type { TurnSnapshot } from '../types/map';

interface TimelineFooterProps {
  hasSim: boolean;
  loading: boolean;
  stepping: boolean;
  presenting: boolean;
  autoRunning: boolean;
  ttsBusy: boolean;
  currentTurn: number;
  viewedSnap: TurnSnapshot | null;
  isViewingHistory: boolean;
  onToggleAuto: () => void;
  onSkipPresentation: () => void;
  onStepLLM: () => void;
  onJumpTurn: (turn: number) => void;
  onFork: () => void;
}

export const TimelineFooter: React.FC<TimelineFooterProps> = ({
  hasSim,
  loading,
  stepping,
  presenting,
  autoRunning,
  ttsBusy,
  currentTurn,
  viewedSnap,
  isViewingHistory,
  onToggleAuto,
  onSkipPresentation,
  onStepLLM,
  onJumpTurn,
  onFork,
}) => {
  return (
    <footer className="timeline-bar">
      <div className="timeline-controls">
        <button
          type="button"
          className={`btn-play ${autoRunning ? 'playing' : ''}`}
          disabled={!hasSim || loading}
          onClick={onToggleAuto}
          title="自动循环推进季度，每季编年史朗读结束后自动进入下一季，直到称霸或点击暂停"
        >
          {autoRunning ? ((ttsBusy || presenting) && !stepping ? '暂停（演出中）' : '暂停推演') : '自动推演'}
        </button>
        <button
          type="button"
          className="btn-llm"
          disabled={!hasSim || stepping || presenting || autoRunning}
          onClick={onStepLLM}
          title="推进 1 个季度并自动存档"
        >
          {stepping ? '推演中...' : presenting ? '对白演出中...' : 'LLM 推演 1 季'}
        </button>
        {presenting && (
          <button
            type="button"
            className="btn-secondary"
            onClick={onSkipPresentation}
            title="立即停止当前语音并瞬间刷出本季全部决策、编年史与地图结算"
          >
            跳过当前演出
          </button>
        )}
      </div>

      <span className="season-pill">
        {viewedSnap
          ? `第 ${viewedSnap.year} 年 · ${SEASON_CN[viewedSnap.season]} (T${viewedSnap.turn})`
          : '第 1 年 · 春季'}
      </span>

      <div className="scrubber-wrap">
        <input
          type="range"
          min={0}
          max={currentTurn}
          value={viewedSnap?.turn ?? 0}
          disabled={!hasSim || currentTurn === 0}
          onChange={(e) => onJumpTurn(Number(e.target.value))}
          aria-label="季度时间轴"
        />
        <div className="scrubber-meta">
          <span>T0</span>
          <span>共 {currentTurn} 季</span>
        </div>
      </div>

      {isViewingHistory && (
        <button
          type="button"
          className="btn-fork"
          disabled={stepping}
          onClick={onFork}
        >
          从本季分叉重演
        </button>
      )}
    </footer>
  );
};
