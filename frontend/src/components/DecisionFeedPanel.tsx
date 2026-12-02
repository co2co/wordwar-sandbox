import React from 'react';
import { SEASON_CN } from '../constants/gameMeta';
import type { TurnSnapshot } from '../types/map';
import { PortraitBadge } from './PortraitBadge';

export interface MonarchDecisionCard {
  type: 'nation_done' | 'nation_error';
  nation_id: string;
  nation_name: string;
  short_name: string;
  color: string;
  profile: string;
  model: string;
  inherited?: boolean;
  elapsed_s: number;
  policy_cn?: string;
  enact_law_cn?: string | null;
  repeal_law_cn?: string | null;
  build_cn?: string | null;
  edict?: string;
  attacks?: { from_name: string; target_name: string; troops: number; is_naval: boolean }[];
  diplomacy?: { action_cn: string; target_name: string }[];
  secret_note?: { to_name: string; text: string; pact_label?: string | null } | null;
  memory?: string;
  error?: string;
}

interface DecisionFeedPanelProps {
  open: boolean;
  onToggle: () => void;
  viewedSnap: TurnSnapshot | null;
  decisionCards: MonarchDecisionCard[];
  thinkingActor: { label: string; profile?: string; model?: string } | null;
  presenting?: boolean;
  activeTtsItem: { kind: 'secret_note' | 'chronicle'; label: string; nationId?: string } | null;
  ttsQueueCount: number;
  onStopTts: () => void;
  onSpeakSecretNote: (nationId: string, nationName: string, toName: string, text: string, interrupt: boolean) => void;
}

export const DecisionFeedPanel: React.FC<DecisionFeedPanelProps> = ({
  open,
  onToggle,
  viewedSnap,
  decisionCards,
  thinkingActor,
  presenting = false,
  activeTtsItem,
  ttsQueueCount,
  onStopTts,
  onSpeakSecretNote,
}) => {
  return (
    <aside className={`right-panel ${open ? 'open' : 'collapsed'}`}>
      <div className="sidebar-header">
        <div>
          <h2>国主决策实况</h2>
          <p className="subtitle">
            {activeTtsItem?.kind === 'secret_note'
              ? `[密信朗读] ${activeTtsItem.label}${ttsQueueCount > 0 ? ` (+${ttsQueueCount}待播)` : ''}`
              : activeTtsItem?.kind === 'chronicle'
                ? `[史官播报] ${activeTtsItem.label}`
                : thinkingActor
                  ? `[推演中] ${thinkingActor.label}`
                  : presenting
                    ? `[对白演出中] 同步揭晓进度${ttsQueueCount > 0 ? ` (+${ttsQueueCount}待播)` : ''}`
                    : decisionCards.length > 0
                      ? `第 ${viewedSnap?.year ?? 1} 年${viewedSnap ? SEASON_CN[viewedSnap.season] : ''} · 共 ${decisionCards.length} 国决断`
                      : '点击底栏「LLM 推演 1 季」实时观战'}
          </p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {presenting && (
            <button
              type="button"
              className="tts-mini-btn active"
              onClick={onStopTts}
              title="跳过当前语音演出并立即刷出剩余全文"
            >
              跳过演出
            </button>
          )}
          <button
            type="button"
            className="icon-btn"
            onClick={onToggle}
            title={open ? '收起决策流' : '展开决策流'}
          >
            {open ? '»' : '«'}
          </button>
        </div>
      </div>

      {open && (
        <div className="sidebar-body">
          {thinkingActor && (
            <div className="thinking-banner">
              <strong>[思考中] {thinkingActor.label}</strong>
              {thinkingActor.model && (
                <div className="muted-tag">
                  {thinkingActor.profile} · {thinkingActor.model}
                </div>
              )}
            </div>
          )}

          {decisionCards.length === 0 && !thinkingActor && (
            <div className="decision-empty">
              本季暂无 LLM 决策记录。点击底栏「LLM 推演 1 季」后，各国国主的诏书、出兵、外交、私密密信与内心账本将在此逐国实时流式输出，方便直观对比各模型的战略水准。
            </div>
          )}

          {[...decisionCards].reverse().map((c, idx) => {
            const isSpeakingCard =
              activeTtsItem?.kind === 'secret_note' && activeTtsItem.nationId === c.nation_id;
            return (
            <div
              key={`${c.nation_id}-${idx}`}
              className={`decision-card ${c.type === 'nation_error' ? 'err' : ''}`}
              style={isSpeakingCard ? { boxShadow: `0 0 0 2px ${c.color}` } : undefined}
            >
              <div className="decision-head">
                <PortraitBadge
                  entityId={c.nation_id}
                  fallbackText={c.short_name}
                  accentColor={c.color}
                  size={32}
                  title={c.nation_name}
                />
                <strong>{c.nation_name}</strong>
                <span className="model-chip" title={`${c.profile} · ${c.model}`}>
                  {c.profile} · {c.model}
                </span>
                <span className="elapsed-chip">{c.elapsed_s}s</span>
              </div>

              {c.type === 'nation_error' ? (
                <div className="error-msg">[调用失败] {c.error}</div>
              ) : (
                <div className="decision-content">
                  <div className="dec-line">
                    <span className="dec-tag">国策</span>
                    <strong>{c.policy_cn}</strong>
                    {c.enact_law_cn && <span className="trait-law">立法:{c.enact_law_cn}</span>}
                    {c.repeal_law_cn && <span className="dec-tag">废法:{c.repeal_law_cn}</span>}
                    {c.build_cn && <span className="trait-bld">建造:{c.build_cn}</span>}
                  </div>
                  {c.edict && <div className="dec-edict">「{c.edict}」</div>}
                  {c.attacks && c.attacks.length > 0 && (
                    <div className="dec-line">
                      <span className="dec-tag tag-war">用兵</span>
                      <span>
                        {c.attacks.map((a, i) => (
                          <span key={i}>
                            {i > 0 ? '；' : ''}
                            {a.from_name} → {a.is_naval ? '[渡海]' : ''}{a.target_name} ({a.troops.toLocaleString()}兵)
                          </span>
                        ))}
                      </span>
                    </div>
                  )}
                  {c.diplomacy && c.diplomacy.length > 0 && (
                    <div className="dec-line">
                      <span className="dec-tag tag-dip">外交</span>
                      <span>
                        {c.diplomacy.map((d, i) => `${i > 0 ? '；' : ''}${d.action_cn} ${d.target_name}`).join('')}
                      </span>
                    </div>
                  )}
                  {c.secret_note && (() => {
                    const isReadingThis =
                      activeTtsItem?.kind === 'secret_note' &&
                      activeTtsItem.nationId === c.nation_id;
                    return (
                      <div className={`dec-line dec-secret ${isReadingThis ? 'tts-reading' : ''}`}>
                        <span className="dec-tag tag-sec">密信</span>
                        <span className="dec-secret-body">
                          {c.secret_note.pact_label && (
                            <span className="pact-inline-tag">[{c.secret_note.pact_label}]</span>
                          )}{' '}
                          致 {c.secret_note.to_name}：{c.secret_note.text}
                        </span>
                        <button
                          type="button"
                          className={`tts-mini-btn dec-secret-btn ${isReadingThis ? 'active' : ''}`}
                          onClick={() => {
                            if (isReadingThis) {
                              onStopTts();
                            } else {
                              onSpeakSecretNote(
                                c.nation_id,
                                c.nation_name,
                                c.secret_note!.to_name,
                                c.secret_note!.text,
                                true,
                              );
                            }
                          }}
                          title={isReadingThis ? '停止朗读此密信' : '用该国主专属音色朗读此密信'}
                        >
                          {isReadingThis ? '停止' : '朗读'}
                        </button>
                      </div>
                    );
                  })()}
                  {c.memory && <div className="dec-mem">内心账本：{c.memory}</div>}
                </div>
              )}
            </div>
            );
          })}
        </div>
      )}
    </aside>
  );
};
