import React, { useState } from 'react';
import { getSceneUrl, type SceneAssetKey } from '../assets/artAssets';
import { PortraitBadge } from './PortraitBadge';

export interface AnthologyOverview {
  sim_id: string;
  seed: number;
  sea_name: string;
  era: string;
  turns: number;
  years: number;
  season_cn: string;
  alive_count: number;
  eliminated_count: number;
  total_battles: number;
  total_casualties: number;
  leader_name: string | null;
  leader_provinces: number;
}

export interface AnthologyDynasty {
  id: string;
  name: string;
  short_name: string;
  color: string;
  archetype: string;
  is_alive: boolean;
  current_provinces: number;
  peak_provinces: number;
  peak_year: number;
  manpower: number;
  eliminated_turn: number | null;
  eliminated_year: number | null;
  monarch_name: string | null;
  monarch_generation: number;
  reputation: number;
  battles_fought: number;
  battles_won: number;
  top_nemesis: {
    target_id: string;
    target_name: string;
    value: number;
    reasons: string[];
  } | null;
  focus_pos: number[];
}

export interface AnthologyNemesisPair {
  nation_id: string;
  nation_name: string;
  target_id: string;
  target_name: string;
  value: number;
  reasons: string[];
}

export interface AnthologyBattle {
  turn: number;
  year: number;
  season: string;
  season_cn: string;
  attacker_id: string;
  attacker_name: string;
  defender_id: string | null;
  defender_name: string;
  target_province_id: string;
  target_name: string;
  attacker_troops: number;
  defender_troops: number;
  attacker_loss: number;
  defender_loss: number;
  total_troops: number;
  captured: boolean;
  is_naval: boolean;
  focus_pos: number[];
}

export interface AnthologyHero {
  id: string;
  name: string;
  title: string;
  role: string;
  role_cn: string;
  nation_id: string;
  nation_name: string;
  nation_color: string;
  valor: number;
  wit: number;
  loyalty: number;
  wins: number;
  status: string;
  status_cn: string;
  deeds: string[];
}

export interface AnthologyHighlight {
  turn: number;
  year: number;
  season: string;
  season_cn: string;
  kind: string;
  seal: string;
  scene: SceneAssetKey;
  priority: number;
  text: string;
  nation_ids: string[];
  focus_pos: number[] | null;
}

export interface AnthologyData {
  overview: AnthologyOverview;
  dynasties: AnthologyDynasty[];
  nemesis_pairs: AnthologyNemesisPair[];
  major_battles: AnthologyBattle[];
  hero_biographies: AnthologyHero[];
  high_drama: AnthologyHighlight[];
  filename: string;
  markdown: string;
}

type TabKey = 'dynasties' | 'nemesis' | 'heroes' | 'battles' | 'highlights';

interface AnthologyModalProps {
  open: boolean;
  loading: boolean;
  data: AnthologyData | null;
  onClose: () => void;
  onJumpToEvent: (turn: number | null, focusPos: number[] | null) => void;
}

export const AnthologyModal: React.FC<AnthologyModalProps> = ({
  open,
  loading,
  data,
  onClose,
  onJumpToEvent,
}) => {
  const [tab, setTab] = useState<TabKey>('dynasties');

  if (!open) return null;

  const handleDownload = () => {
    if (!data) return;
    const blob = new Blob([data.markdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = data.filename || 'canglan_anthology.md';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="anthology-modal" onClick={(e) => e.stopPropagation()}>
        <div className="anthology-hero">
          <img
            src={getSceneUrl('anthology_cover')}
            alt="沧澜通鉴"
            className="anthology-hero-img"
            onError={(e) => {
              e.currentTarget.style.display = 'none';
            }}
          />
          <div className="anthology-hero-overlay">
            <div className="anthology-hero-top">
              <div>
                <div className="anthology-title">《沧澜通鉴》</div>
                {data && (
                  <div className="anthology-subtitle">
                    第 1 年春 — 第 {data.overview.years} 年{data.overview.season_cn}（共 {data.overview.turns} 季）· {data.overview.era} · 局号 {data.overview.sim_id}
                  </div>
                )}
              </div>
              <div className="anthology-hero-actions">
                <button type="button" className="btn-primary" disabled={!data} onClick={handleDownload}>
                  导出通鉴 Markdown
                </button>
                <button type="button" className="btn-ghost anthology-close-btn" onClick={onClose}>
                  合卷
                </button>
              </div>
            </div>
            {data && (
              <div className="anthology-kpis">
                <span>存续 {data.overview.alive_count} 国 / 亡国 {data.overview.eliminated_count} 国</span>
                <span>累计征战 {data.overview.total_battles} 场</span>
                <span>总计折损 {data.overview.total_casualties.toLocaleString()} 兵</span>
                {data.overview.leader_name && (
                  <span>执牛耳者：{data.overview.leader_name}（{data.overview.leader_provinces} 郡）</span>
                )}
              </div>
            )}
          </div>
        </div>

        <div className="anthology-tabs">
          <button type="button" className={tab === 'dynasties' ? 'active' : ''} onClick={() => setTab('dynasties')}>
            诸侯兴衰 ({data?.dynasties.length ?? 0})
          </button>
          <button type="button" className={tab === 'nemesis' ? 'active' : ''} onClick={() => setTab('nemesis')}>
            血海深仇 ({data?.nemesis_pairs.length ?? 0})
          </button>
          <button type="button" className={tab === 'heroes' ? 'active' : ''} onClick={() => setTab('heroes')}>
            名将列传 ({data?.hero_biographies.length ?? 0})
          </button>
          <button type="button" className={tab === 'battles' ? 'active' : ''} onClick={() => setTab('battles')}>
            十大名战 ({data?.major_battles.length ?? 0})
          </button>
          <button type="button" className={tab === 'highlights' ? 'active' : ''} onClick={() => setTab('highlights')}>
            史册高光 ({data?.high_drama.length ?? 0})
          </button>
        </div>

        <div className="anthology-body">
          {loading || !data ? (
            <div className="anthology-empty">史官正在编纂《沧澜通鉴》...</div>
          ) : tab === 'dynasties' ? (
            <div className="anthology-grid">
              {data.dynasties.map((d) => (
                <div key={d.id} className={`anthology-card ${d.is_alive ? '' : 'dead'}`}>
                  <div className="anthology-card-head">
                    <PortraitBadge entityId={d.id} fallbackText={d.short_name} accentColor={d.color} size={38} title={d.name} />
                    <div className="anthology-card-title">
                      <strong>{d.name}</strong>
                      <span className="anthology-meta">{d.archetype} · 第 {d.monarch_generation} 代 {d.monarch_name || '—'}</span>
                    </div>
                    <span className={`anthology-badge ${d.is_alive ? 'alive' : 'dead'}`}>
                      {d.is_alive ? `存续 · ${d.current_provinces} 郡` : `第 ${d.eliminated_year} 年亡国`}
                    </span>
                  </div>
                  <div className="anthology-stats">
                    <span>鼎盛：{d.peak_provinces} 郡（第 {d.peak_year} 年）</span>
                    <span>战绩：{d.battles_won} 胜 / {d.battles_fought} 战</span>
                    <span>信誉：{d.reputation}</span>
                  </div>
                  {d.top_nemesis && (
                    <div className="anthology-nemesis-tag">
                      死敌：{d.top_nemesis.target_name}（仇恨 {d.top_nemesis.value}）
                      {d.top_nemesis.reasons.length > 0 ? ` · ${d.top_nemesis.reasons[d.top_nemesis.reasons.length - 1]}` : ''}
                    </div>
                  )}
                  <div className="anthology-card-foot">
                    <button
                      type="button"
                      className="btn-link"
                      onClick={() => onJumpToEvent(null, d.focus_pos)}
                    >
                      地图聚焦此国
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : tab === 'nemesis' ? (
            data.nemesis_pairs.length === 0 ? (
              <div className="anthology-empty">尚无深重血仇记入史册。</div>
            ) : (
              <div className="anthology-list">
                {data.nemesis_pairs.map((np, idx) => (
                  <div key={`${np.nation_id}-${np.target_id}-${idx}`} className="anthology-row nemesis-row">
                    <div className="anthology-row-head">
                      <strong>{np.nation_name} → 死敌 {np.target_name}</strong>
                      <span className="anthology-badge dead">血仇值 {np.value}</span>
                    </div>
                    <div className="nemesis-bar-track">
                      <div className="nemesis-bar-fill" style={{ width: `${Math.min(100, np.value)}%` }} />
                    </div>
                    <div className="anthology-row-text">
                      {np.reasons.length > 0 ? np.reasons.join('；') : '积怨日深，势不两立'}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : tab === 'heroes' ? (
            <div className="anthology-grid">
              {data.hero_biographies.map((h) => (
                <div key={h.id} className={`anthology-card ${h.status === 'dead' ? 'dead' : ''}`}>
                  <div className="anthology-card-head">
                    <PortraitBadge entityId={h.id} fallbackText={h.name.slice(0, 1)} accentColor={h.nation_color} size={38} title={h.name} />
                    <div className="anthology-card-title">
                      <strong>{h.title}{h.name}</strong>
                      <span className="anthology-meta">{h.nation_name} · {h.role_cn} · 武 {h.valor} / 谋 {h.wit} / {h.wins} 胜</span>
                    </div>
                    <span className={`anthology-badge ${h.status === 'active' ? 'alive' : 'dead'}`}>{h.status_cn}</span>
                  </div>
                  <div className="anthology-deeds">
                    {h.deeds.length > 0 ? (
                      h.deeds.map((deed, i) => <div key={i} className="anthology-deed-line">· {deed}</div>)
                    ) : (
                      <div className="anthology-deed-empty">镇守一方，未有惊变载入史册。</div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : tab === 'battles' ? (
            data.major_battles.length === 0 ? (
              <div className="anthology-empty">天下初开，尚未爆发大战。</div>
            ) : (
              <div className="anthology-list">
                {data.major_battles.map((b, idx) => (
                  <div key={`${b.turn}-${b.target_province_id}-${idx}`} className="anthology-row">
                    <div className="anthology-row-head">
                      <strong>
                        #{idx + 1} 第 {b.year} 年{b.season_cn} · {b.target_name}之战{b.is_naval ? '（渡海）' : ''}
                      </strong>
                      <span className={`anthology-badge ${b.captured ? 'dead' : 'alive'}`}>
                        {b.captured ? `${b.attacker_name}攻克` : `${b.defender_name}击退`}
                      </span>
                    </div>
                    <div className="anthology-row-text">
                      {b.attacker_name}（出兵 {b.attacker_troops.toLocaleString()}，折损 {b.attacker_loss.toLocaleString()}） vs{' '}
                      {b.defender_name}（守军 {b.defender_troops.toLocaleString()}，折损 {b.defender_loss.toLocaleString()}）
                    </div>
                    <div className="anthology-card-foot">
                      <button
                        type="button"
                        className="btn-link"
                        onClick={() => onJumpToEvent(b.turn, b.focus_pos)}
                      >
                        回溯第 {b.turn} 季并聚焦古战场
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : (
            data.high_drama.length === 0 ? (
              <div className="anthology-empty">尚无史册高光大事。</div>
            ) : (
              <div className="anthology-list">
                {[...data.high_drama].reverse().map((hd, idx) => (
                  <div key={`${hd.turn}-${hd.kind}-${idx}`} className="anthology-highlight-row">
                    <img
                      src={getSceneUrl(hd.scene)}
                      alt={hd.seal}
                      className="anthology-highlight-thumb"
                      onError={(e) => {
                        e.currentTarget.style.display = 'none';
                      }}
                    />
                    <div className="anthology-highlight-content">
                      <div className="anthology-row-head">
                        <span className="anthology-seal-chip">{hd.seal}</span>
                        <span className="anthology-meta">第 {hd.year} 年{hd.season_cn}（T{hd.turn}）</span>
                      </div>
                      <div className="anthology-row-text">{hd.text}</div>
                      <div className="anthology-card-foot">
                        <button
                          type="button"
                          className="btn-link"
                          onClick={() => onJumpToEvent(hd.turn, hd.focus_pos)}
                        >
                          回溯该季并聚焦事发地
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )
          )}
        </div>
      </div>
    </div>
  );
};
