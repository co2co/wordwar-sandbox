import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { GovernanceModal, type GovTab } from './components/GovernanceModal';
import { MapCanvas } from './components/MapCanvas';
import type {
  LayerMode,
  MapGraph,
  Province,
  SeasonType,
  SimulationSummary,
  TurnSnapshot,
} from './types/map';

const LAYER_TABS: { key: LayerMode; label: string }[] = [
  { key: 'political', label: '国家' },
  { key: 'terrain', label: '地形' },
  { key: 'development', label: '发展度' },
  { key: 'control', label: '控制力' },
  { key: 'unrest', label: '动荡度' },
];

const SEASON_CN: Record<SeasonType, string> = {
  spring: '春季',
  summer: '夏季',
  autumn: '秋季',
  winter: '冬季',
};

const TERRAIN_CN: Record<string, string> = {
  plains: '平原沃土',
  hills: '丘陵高地',
  mountain: '险峻山地',
  forest: '茂密林地',
  marsh: '水网泽国',
  island: '海岛要地',
  sea: '可航海域',
};

const TIER_CN: Record<string, string> = {
  strong: '强国',
  medium: '中强',
  weak: '弱国',
};

export const App: React.FC = () => {
  const [sim, setSim] = useState<SimulationSummary | null>(null);
  const [viewedSnap, setViewedSnap] = useState<TurnSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [stepping, setStepping] = useState(false);
  const [autoPlay, setAutoPlay] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [seedInput, setSeedInput] = useState('');
  const [nationCount, setNationCount] = useState(7);
  const [layer, setLayer] = useState<LayerMode>('political');
  const [showLabels, setShowLabels] = useState(true);
  const [showRoutes, setShowRoutes] = useState(false);
  const [showBattles, setShowBattles] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [selectedProvId, setSelectedProvId] = useState<string | null>(null);
  const [govOpen, setGovOpen] = useState(false);
  const [govTab, setGovTab] = useState<GovTab>('profiles');
  const [govFocusEntity, setGovFocusEntity] = useState<string | null>(null);
  const [mainLlmLabel, setMainLlmLabel] = useState('默认本地');
  const [resolvedModels, setResolvedModels] = useState<Record<string, { profile: string; model: string; inherited: boolean }>>({});
  const [latestChronicle, setLatestChronicle] = useState<string>('');
  const [llmFailures, setLlmFailures] = useState<{ nation_name: string; error: string }[]>([]);

  const simRef = useRef<SimulationSummary | null>(null);
  simRef.current = sim;

  const createNewSim = useCallback(async (seed?: number, count = nationCount) => {
    setAutoPlay(false);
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
    } catch (err) {
      setError(err instanceof Error ? err.message : '初始化沙盘失败');
    } finally {
      setLoading(false);
    }
  }, [nationCount]);

  useEffect(() => {
    void createNewSim(undefined, 7);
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

  const stepSim = useCallback(async (steps = 1) => {
    const curr = simRef.current;
    if (!curr || stepping) return;
    setStepping(true);
    setError(null);
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/step`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ steps }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data: SimulationSummary = await resp.json();
      setSim(data);
      setViewedSnap(data.latest);
    } catch (err) {
      setAutoPlay(false);
      setError(err instanceof Error ? err.message : '季度推演失败');
    } finally {
      setStepping(false);
    }
  }, [stepping]);

  const stepSimLLM = useCallback(async () => {
    const curr = simRef.current;
    if (!curr || stepping) return;
    setAutoPlay(false);
    setStepping(true);
    setError(null);
    setLlmFailures([]);
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/step-llm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ include_chronicler: true }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const payload = await resp.json();
      setSim(payload.summary);
      setViewedSnap(payload.summary.latest);
      if (payload.llm_report?.chronicle) {
        setLatestChronicle(payload.llm_report.chronicle);
      }
      if (Array.isArray(payload.llm_report?.failures)) {
        setLlmFailures(payload.llm_report.failures);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'LLM 季度推演失败');
    } finally {
      setStepping(false);
    }
  }, [stepping]);

  const jumpToTurn = useCallback(async (turn: number) => {
    const curr = simRef.current;
    if (!curr) return;
    setAutoPlay(false);
    if (turn === curr.latest.turn) {
      setViewedSnap(curr.latest);
      return;
    }
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/turn/${turn}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const snap: TurnSnapshot = await resp.json();
      setViewedSnap(snap);
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取历史快照失败');
    }
  }, []);

  const forkAtViewedTurn = useCallback(async () => {
    const curr = simRef.current;
    if (!curr || !viewedSnap) return;
    setAutoPlay(false);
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

  const triggerIntervention = useCallback(async (kind: string, provinceId: string) => {
    const curr = simRef.current;
    if (!curr || stepping) return;
    setStepping(true);
    setError(null);
    try {
      const resp = await fetch(`/api/sim/${curr.sim_id}/intervene`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, province_id: provinceId }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const payload = await resp.json();
      setSim(payload.summary);
      setViewedSnap(payload.summary.latest);
    } catch (err) {
      setError(err instanceof Error ? err.message : '天命干预失败');
    } finally {
      setStepping(false);
    }
  }, [stepping]);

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

  // Auto-play loop (700ms per quarter)
  useEffect(() => {
    if (!autoPlay) return;
    const timer = window.setInterval(() => {
      void stepSim(1);
    }, 700);
    return () => window.clearInterval(timer);
  }, [autoPlay, stepSim]);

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
          leftInset={sidebarOpen ? 326 : 20}
          battles={showBattles ? viewedSnap?.battles : []}
          onSelectProvince={(p) => setSelectedProvId(p ? p.id : null)}
        />
      ) : (
        <div className="map-placeholder">
          {error ? `加载失败：${error}` : '正在推演沧澜域海陆地形...'}
        </div>
      )}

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
          <button
            type="button"
            className="pill-btn"
            onClick={() => { setGovTab('profiles'); setGovOpen(true); }}
          >
            LLM 路由
          </button>
          <button
            type="button"
            className="pill-btn"
            onClick={() => { setGovTab('soul_memory'); setGovOpen(true); }}
          >
            灵魂/记忆
          </button>
          <button
            type="button"
            className="pill-btn"
            onClick={() => { setGovTab('lore_writer'); setGovOpen(true); }}
          >
            世界书/史官
          </button>
          <button
            type="button"
            className="pill-btn"
            disabled={!sim}
            onClick={() => void exportChronicle()}
            title="导出历季战报与史官编年史为 Markdown 文件"
          >
            导出编年史
          </button>
          {sim && (
            <span className="perf-badge">
              主 LLM: {mainLlmLabel} · 存活{' '}
              {viewedSnap?.nations.filter((n) => n.is_alive !== false).length ?? 0} 国
            </span>
          )}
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

            {/* Latest Chronicler Entry (when LLM mode has run) */}
            {latestChronicle && (
              <section className="card">
                <div className="card-title">《沧澜编年史》</div>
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

            {/* Current Quarter Events / Chronicle */}
            {viewedSnap && (
              <section className="card">
                <div className="card-title">
                  <span>
                    第 {viewedSnap.year} 年 {SEASON_CN[viewedSnap.season]} · 战报大事
                  </span>
                  <span className="muted-tag">交战 {viewedSnap.battles.length} 场</span>
                </div>
                <div className="event-list">
                  {viewedSnap.events.length === 0 ? (
                    <div className="event-empty">本季诸侯整军备战，暂未爆发重大变故。</div>
                  ) : (
                    viewedSnap.events.map((ev, idx) => (
                      <div key={idx} className={`event-item ${ev.major ? 'major' : ''}`}>
                        {ev.text}
                      </div>
                    ))
                  )}
                </div>
              </section>
            )}

            {selectedProv && (
              <section className="card inspector-card">
                <div className="card-title">
                  <span>
                    {selectedProv.name}
                    {selectedProv.is_capital && <em className="tag-cap">都城</em>}
                    {selectedProv.is_chokepoint && <em className="tag-choke">要冲</em>}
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
                {selectedProv.kind === 'land' && !isViewingHistory && (
                  <div className="divine-bar">
                    <span className="muted-tag">天命干预：</span>
                    <button type="button" className="btn-divine" disabled={stepping} onClick={() => void triggerIntervention('bumper_harvest', selectedProv.id)}>丰年</button>
                    <button type="button" className="btn-divine" disabled={stepping} onClick={() => void triggerIntervention('drought_famine', selectedProv.id)}>大旱</button>
                    <button type="button" className="btn-divine" disabled={stepping} onClick={() => void triggerIntervention('plague', selectedProv.id)}>灾疫</button>
                    <button type="button" className="btn-divine" disabled={stepping} onClick={() => void triggerIntervention('bandits', selectedProv.id)}>流寇</button>
                  </div>
                )}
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
                      className={`nation-item ${n.is_alive === false ? 'dead' : ''}`}
                      onClick={() => {
                        if (n.is_alive !== false) setSelectedProvId(n.capital_province_id);
                      }}
                    >
                      <span className="swatch" style={{ backgroundColor: n.color }}>
                        {n.short_name}
                      </span>
                      <div className="nation-info">
                        <div className="nation-row">
                          <strong>{n.name}</strong>
                          <div className="nation-badges">
                            {routeMeta && !routeMeta.inherited && (
                              <span className="llm-indep-badge" title={`独立档案：${routeMeta.profile} (${routeMeta.model})`}>
                                {routeMeta.profile}
                              </span>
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
                          {n.province_count} 郡 · 兵 {n.manpower.toLocaleString()} · 钱 {n.treasury} · 粮 {n.food}
                        </div>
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

      {/* Bottom Interactive Quarterly Timeline Bar */}
      <footer className="timeline-bar">
        <div className="timeline-controls">
          <button
            type="button"
            className={`btn-play ${autoPlay ? 'playing' : ''}`}
            disabled={!sim || loading}
            onClick={() => setAutoPlay((v) => !v)}
          >
            {autoPlay ? '暂停' : '播放'}
          </button>
          <button
            type="button"
            className="btn-step"
            disabled={!sim || stepping || autoPlay}
            onClick={() => void stepSim(1)}
          >
            +1 季
          </button>
          <button
            type="button"
            className="btn-step"
            disabled={!sim || stepping || autoPlay}
            onClick={() => void stepSim(4)}
          >
            +1 年
          </button>
          <button
            type="button"
            className="btn-llm"
            disabled={!sim || stepping || autoPlay}
            onClick={() => void stepSimLLM()}
            title="由各国绑定的 LLM 国主与史官推演下一季度"
          >
            {stepping ? '推演中...' : 'LLM 推演 1 季'}
          </button>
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
            max={sim?.current_turn ?? 0}
            value={viewedSnap?.turn ?? 0}
            disabled={!sim || sim.current_turn === 0}
            onChange={(e) => void jumpToTurn(Number(e.target.value))}
            aria-label="季度时间轴"
          />
          <div className="scrubber-meta">
            <span>T0</span>
            <span>共 {sim?.current_turn ?? 0} 季</span>
          </div>
        </div>

        {isViewingHistory && (
          <button
            type="button"
            className="btn-fork"
            disabled={stepping}
            onClick={() => void forkAtViewedTurn()}
          >
            从本季分叉重演
          </button>
        )}
      </footer>

      <GovernanceModal
        open={govOpen}
        initialTab={govTab}
        focusEntityId={govFocusEntity}
        saveId={sim?.sim_id ?? 'default'}
        nations={viewedSnap?.nations ?? []}
        onClose={() => setGovOpen(false)}
        onConfigUpdated={handleConfigUpdated}
      />
    </div>
  );
};
export default App;
