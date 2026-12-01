import React from 'react';
import { SEASON_CN } from '../constants/gameMeta';
import type { SeasonType } from '../types/map';

export interface SaveSlotItem {
  sim_id: string;
  seed: number;
  sea_name: string;
  current_turn: number;
  year: number;
  season: SeasonType;
  alive_nations: number;
  total_nations: number;
  updated_at: string;
}

interface SavesModalProps {
  open: boolean;
  saveList: SaveSlotItem[];
  currentSimId: string | null;
  loading: boolean;
  onClose: () => void;
  onLoad: (simId: string) => void;
  onDelete: (simId: string) => void;
}

export const SavesModal: React.FC<SavesModalProps> = ({
  open,
  saveList,
  currentSimId,
  loading,
  onClose,
  onLoad,
  onDelete,
}) => {
  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" style={{ width: 'min(640px, 92vw)' }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <strong>推演存档管理（自动保留最近 5 次，超出自动清理）</strong>
          <button type="button" className="icon-btn" onClick={onClose}>×</button>
        </div>
        <div className="modal-body">
          <div className="gov-section">
            {saveList.length === 0 ? (
              <div className="decision-empty">暂无历史存档。</div>
            ) : (
              saveList.map((s) => {
                const isCurrent = currentSimId === s.sim_id;
                const ts = s.updated_at ? new Date(s.updated_at).toLocaleString('zh-CN', { hour12: false }) : '';
                return (
                  <div key={s.sim_id} className={`entity-card ${isCurrent ? 'focused' : ''}`}>
                    <div className="entity-card-head">
                      <strong>
                        局号 {s.sim_id} {isCurrent ? '（当前）' : ''}
                      </strong>
                      <span className="muted-tag">{ts}</span>
                    </div>
                    <div className="row-bar" style={{ justifyContent: 'space-between' }}>
                      <span className="muted-tag">
                        种子 {s.seed} · {s.sea_name} · 第 {s.year} 年 {SEASON_CN[s.season]} (T{s.current_turn}) · 存活 {s.alive_nations}/{s.total_nations} 国
                      </span>
                      <div className="row-bar">
                        <button
                          type="button"
                          className="btn-primary"
                          disabled={isCurrent || loading}
                          onClick={() => onLoad(s.sim_id)}
                        >
                          {isCurrent ? '使用中' : '读取'}
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={isCurrent}
                          onClick={() => onDelete(s.sim_id)}
                        >
                          删除
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
