import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { Nation } from '../types/map';

export type GovTab = 'profiles' | 'entities' | 'soul_memory' | 'lore_writer';

interface GovernanceModalProps {
  open: boolean;
  initialTab: GovTab;
  focusEntityId?: string | null;
  saveId: string;
  nations: Nation[];
  onClose: () => void;
  onConfigUpdated?: (mainLabel: string, resolved: Record<string, { profile: string; model: string; inherited: boolean }>) => void;
}

interface ProfileCfg {
  base_url: string;
  api_key: string;
  model: string;
  temperature: number;
  max_tokens: number;
  think: string;
  timeout?: number;
  retries?: number;
  fallback_profiles?: string[];
}

interface EntityBinding {
  same_llm: boolean;
  profile: string;
  model?: string | null;
  temperature: number | null;
  max_tokens: number | null;
  think: string | null;
}

interface ModelDetail {
  id: string;
  name?: string;
  credit_multiplier?: number | null;
  promo_badge?: string;
  context_window?: number;
  max_tokens?: number;
}

interface WorkBuddyRegionStatus {
  signed_in: boolean;
  account_count: number;
  accounts: {
    id: string;
    label: string;
    domain: string;
    available: boolean;
    status: string;
    cooldown_until_ms: number;
    expires_at_ms: number;
  }[];
  cached_model_count: number;
  models: ModelDetail[];
}

interface WorkBuddyStatus {
  at_rest_decryption_available: boolean;
  regions: Record<string, WorkBuddyRegionStatus>;
}

interface PublicConfig {
  main_profile: string;
  profiles: Record<string, ProfileCfg>;
  entities: Record<string, EntityBinding>;
  resolved: Record<string, { profile: string; model: string; model_override?: string | null; inherited: boolean; temperature: number; max_tokens: number; think: string }>;
  usage: Record<string, string[]>;
  locked: Record<string, boolean>;
}

function formatModelLabel(m: ModelDetail): string {
  const parts: string[] = [];
  if (m.credit_multiplier !== undefined && m.credit_multiplier !== null) {
    parts.push(m.credit_multiplier === 0 ? 'x0 免费' : `x${m.credit_multiplier}`);
  }
  if (m.promo_badge) {
    parts.push(m.promo_badge);
  }
  return parts.length > 0 ? `${m.id} [${parts.join(' · ')}]` : m.id;
}

interface LoreEntry {
  id: string;
  title: string;
  content: string;
  constant: boolean;
  keys: string[];
  position: 'before' | 'after';
  targets: string[];
  priority: number;
  enabled: boolean;
}

export const GovernanceModal: React.FC<GovernanceModalProps> = ({
  open,
  initialTab,
  focusEntityId,
  saveId,
  nations,
  onClose,
  onConfigUpdated,
}) => {
  const [tab, setTab] = useState<GovTab>(initialTab);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [availableModels, setAvailableModels] = useState<ModelDetail[]>([]);
  const [profileModelsMap, setProfileModelsMap] = useState<Record<string, ModelDetail[]>>({});
  const [wbStatus, setWbStatus] = useState<WorkBuddyStatus | null>(null);
  const [wbBusy, setWbBusy] = useState(false);
  const onConfigUpdatedRef = useRef(onConfigUpdated);
  onConfigUpdatedRef.current = onConfigUpdated;
  const selectedProfileRef = useRef('');

  // LLM config state
  const [cfg, setCfg] = useState<PublicConfig | null>(null);
  const [selectedProfile, setSelectedProfile] = useState('');
  const [profForm, setProfForm] = useState<ProfileCfg>({
    base_url: 'http://127.0.0.1:8080/v1',
    api_key: '',
    model: 'local-model',
    temperature: 0.7,
    max_tokens: 2048,
    think: 'auto',
  });
  const [newProfileName, setNewProfileName] = useState('');
  const [newProfileSetMain, setNewProfileSetMain] = useState(false);
  const [draftBindings, setDraftBindings] = useState<Record<string, EntityBinding>>({});

  // SOUL & MEMORY state
  const [selectedNationId, setSelectedNationId] = useState('nation_1');
  const [soulText, setSoulText] = useState('');
  const [memText, setMemText] = useState('');
  const [memBudget, setMemBudget] = useState(1800);
  const [memSnaps, setMemSnaps] = useState<string[]>([]);

  // Lorebook & Writer state
  const [loreEntries, setLoreEntries] = useState<LoreEntry[]>([]);
  const [writerPresets, setWriterPresets] = useState<{ id: string; name: string; content: string }[]>([]);
  const [writerVoice, setWriterVoice] = useState({ id: 'tongjian', name: '通鉴冷峻体', content: '' });
  const [newLoreTitle, setNewLoreTitle] = useState('');
  const [newLoreContent, setNewLoreContent] = useState('');
  const [newLoreKeys, setNewLoreKeys] = useState('');
  const [newLoreConstant, setNewLoreConstant] = useState(false);
  const [newLorePos, setNewLorePos] = useState<'before' | 'after'>('before');
  const [previewSample, setPreviewSample] = useState('');
  const [previewRes, setPreviewRes] = useState<{
    before: { entry: LoreEntry; source: string }[];
    after: { entry: LoreEntry; source: string }[];
    dropped: { title: string; pool: string; reason: string }[];
    constant_used: number;
    constant_budget: number;
    dynamic_used: number;
    dynamic_budget: number;
  } | null>(null);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  const entityList = [
    { id: 'chronicler', label: '史官（编年史写手）', group: 'global' },
    { id: 'memory_summarizer', label: '记忆压缩器', group: 'global' },
    ...nations.map((n) => ({ id: `nation:default:${n.id}`, label: `${n.name}（${n.archetype}）`, group: 'nation' })),
  ];

  const loadConfig = useCallback(async (preferredProfile?: string) => {
    const eids = ['chronicler', 'memory_summarizer', ...nations.map((n) => `nation:default:${n.id}`)].join(',');
    const r = await fetch(`/api/config?entities=${encodeURIComponent(eids)}`);
    if (!r.ok) return;
    const data: PublicConfig = await r.json();
    setCfg(data);
    const desired = preferredProfile ?? selectedProfileRef.current;
    const active = desired && data.profiles[desired] ? desired : data.main_profile;
    selectedProfileRef.current = active;
    setSelectedProfile(active);
    if (data.profiles[active]) setProfForm(data.profiles[active]);

    const nextDrafts: Record<string, EntityBinding> = {};
    for (const e of ['chronicler', 'memory_summarizer', ...nations.map((n) => `nation:default:${n.id}`)]) {
      nextDrafts[e] = data.entities[e] ?? {
        same_llm: true,
        profile: data.main_profile,
        model: null,
        temperature: null,
        max_tokens: null,
        think: null,
      };
    }
    setDraftBindings(nextDrafts);
    const mp = data.profiles[data.main_profile];
    onConfigUpdatedRef.current?.(`${data.main_profile} (${mp?.model ?? ''})`, data.resolved);
  }, [nations]);

  const loadWorkBuddyStatus = useCallback(async (forceScan = false) => {
    try {
      const r = await fetch(`/api/workbuddy/status?force_scan=${forceScan ? 'true' : 'false'}`);
      if (!r.ok) return;
      const data: WorkBuddyStatus = await r.json();
      setWbStatus(data);
      setProfileModelsMap((prev) => {
        const next = { ...prev };
        for (const [reg, info] of Object.entries(data.regions || {})) {
          if (info.models && info.models.length > 0) {
            next[`workbuddy-${reg}`] = info.models;
          }
        }
        return next;
      });
    } catch {
      // 忽略诊断探测异常
    }
  }, []);

  const loadSoulMemory = useCallback(async (nid: string) => {
    const [rSoul, rMem] = await Promise.all([
      fetch(`/api/entities/${encodeURIComponent(nid)}/soul`),
      fetch(`/api/entities/${encodeURIComponent(nid)}/memory?save_id=${encodeURIComponent(saveId)}`),
    ]);
    if (rSoul.ok) {
      const ds = await rSoul.json();
      setSoulText(ds.content || '');
    }
    if (rMem.ok) {
      const dm = await rMem.json();
      setMemText(dm.content || '');
      setMemBudget(dm.budget || 1800);
      setMemSnaps(dm.snapshots || []);
    }
  }, [saveId]);

  const loadLore = useCallback(async () => {
    const r = await fetch('/api/lore');
    if (!r.ok) return;
    const d = await r.json();
    setLoreEntries(d.lorebook || []);
    setWriterPresets(d.writer_presets || []);
    if (d.writer_voice) setWriterVoice(d.writer_voice);
  }, []);

  useEffect(() => {
    if (!open) return;
    setStatusMsg(null);
    void loadConfig();
    void loadWorkBuddyStatus(false);
    void loadLore();
  }, [open, loadConfig, loadWorkBuddyStatus, loadLore]);

  // 实体页打开时，为尚未缓存目录的 workbuddy:// 接入点自动拉取一次模型目录
  useEffect(() => {
    if (!open || tab !== 'entities' || !cfg) return;
    for (const [pname, pcfg] of Object.entries(cfg.profiles)) {
      if (pcfg.base_url.toLowerCase().startsWith('workbuddy://') && !(profileModelsMap[pname]?.length)) {
        void (async () => {
          try {
            const r = await fetch('/api/config/models', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ base_url: pcfg.base_url, api_key: pcfg.api_key, profile_name: pname }),
            });
            const d = await r.json();
            if (d.ok && Array.isArray(d.model_details) && d.model_details.length > 0) {
              setProfileModelsMap((prev) => ({ ...prev, [pname]: d.model_details }));
            }
          } catch {
            // 静默忽略，用户可手动点拉取
          }
        })();
      }
    }
  }, [open, tab, cfg, profileModelsMap]);

  useEffect(() => {
    if (!open) return;
    void loadSoulMemory(selectedNationId);
  }, [open, selectedNationId, loadSoulMemory]);

  if (!open) return null;

  const handleSaveProfile = async () => {
    const r = await fetch(`/api/config/profiles/${encodeURIComponent(selectedProfile)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config: profForm }),
    });
    const d = await r.json();
    setStatusMsg(r.ok ? `已保存档案「${selectedProfile}」` : `保存失败：${d.detail || r.status}`);
    if (r.ok) void loadConfig();
  };

  const handleCreateProfile = async () => {
    const cleanName = newProfileName.trim();
    if (!cleanName) {
      setStatusMsg('[提示] 请先在下方「另存为新档案名」输入框里填一个名字（例如 DeepSeek），再点「另存为新档案」。');
      return;
    }
    const r = await fetch('/api/config/profiles', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: cleanName, config: profForm, set_main: newProfileSetMain }),
    });
    const d = await r.json();
    if (r.ok) {
      setStatusMsg(`[已保存] 已新建档案「${cleanName}」（模型：${profForm.model}），现在可在「2. 实体 LLM 分配」里选用了`);
      selectedProfileRef.current = cleanName;
      setSelectedProfile(cleanName);
      setNewProfileName('');
      setAvailableModels([]);
      void loadConfig(cleanName);
    } else {
      setStatusMsg(`[失败] 创建失败：${d.detail || r.status}`);
    }
  };

  const handleSetMain = async () => {
    const r = await fetch('/api/config/main', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: selectedProfile }),
    });
    if (r.ok) {
      setStatusMsg(`已将「${selectedProfile}」设为主 LLM`);
      void loadConfig();
    }
  };

  const handleDeleteProfile = async () => {
    const r = await fetch(`/api/config/profiles/${encodeURIComponent(selectedProfile)}`, { method: 'DELETE' });
    const d = await r.json();
    if (r.ok) {
      setStatusMsg(`已删除档案「${selectedProfile}」`);
      setSelectedProfile('');
      void loadConfig();
    } else {
      setStatusMsg(`无法删除：${d.detail || r.status}`);
    }
  };

  const handleTestProfile = async () => {
    setStatusMsg('正在测试此档案连接...');
    const r = await fetch('/api/config/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ profile: selectedProfile, config: profForm }),
    });
    const d = await r.json();
    setStatusMsg(d.ok ? `[通过] ${d.message}` : `[失败] ${d.message}`);
  };

  const handleFetchModels = async () => {
    setStatusMsg('正在拉取该端点可用模型列表...');
    const r = await fetch('/api/config/models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        base_url: profForm.base_url,
        api_key: profForm.api_key,
        profile_name: selectedProfile,
      }),
    });
    const d = await r.json();
    if (d.ok && Array.isArray(d.models)) {
      const details: ModelDetail[] = Array.isArray(d.model_details) && d.model_details.length > 0
        ? d.model_details
        : d.models.map((id: string) => ({ id }));
      setAvailableModels(details);
      if (selectedProfile) {
        setProfileModelsMap((prev) => ({ ...prev, [selectedProfile]: details }));
      }
      if (d.models.length > 0 && !d.models.includes(profForm.model)) {
        setProfForm((prev) => ({ ...prev, model: d.models[0] }));
      }
      setStatusMsg(`${d.message}，已自动同步模型名，可直接选择并保存`);
    } else {
      setStatusMsg(d.message || '拉取模型失败');
    }
  };

  const handleSyncWorkBuddy = async (setMain: boolean) => {
    setWbBusy(true);
    setStatusMsg('正在扫描本机 WorkBuddy 登录态并同步实时模型目录...');
    try {
      const r = await fetch('/api/workbuddy/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          region: 'auto',
          set_main: setMain,
          apply_free_to_light_entities: true,
        }),
      });
      const d = await r.json();
      if (d.ok) {
        const firstProfile = Array.isArray(d.profiles_updated) ? d.profiles_updated[0] : undefined;
        if (d.models_by_region) {
          setProfileModelsMap((prev) => {
            const next = { ...prev };
            for (const [reg, list] of Object.entries(d.models_by_region as Record<string, ModelDetail[]>)) {
              next[`workbuddy-${reg}`] = list;
            }
            return next;
          });
          const firstReg = Array.isArray(d.synced_regions) ? d.synced_regions[0] : undefined;
          if (firstReg && d.models_by_region[firstReg]) {
            setAvailableModels(d.models_by_region[firstReg]);
          }
        }
        setStatusMsg(`[已同步] ${d.message}`);
        await loadConfig(firstProfile);
        await loadWorkBuddyStatus(false);
      } else {
        setStatusMsg(`[未同步] ${d.message || d.detail || r.status}`);
      }
    } catch (err) {
      setStatusMsg(`[失败] WorkBuddy 同步异常：${String(err)}`);
    } finally {
      setWbBusy(false);
    }
  };

  const handleSaveEntity = async (eid: string) => {
    const b = draftBindings[eid];
    if (!b) return;
    const r = await fetch(`/api/config/entities/${encodeURIComponent(eid)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(b),
    });
    const d = await r.json();
    setStatusMsg(r.ok ? `已保存 ${eid} 的模型绑定` : `保存失败：${d.detail || r.status}`);
    if (r.ok) void loadConfig();
  };

  const handleTestEntity = async (eid: string) => {
    setStatusMsg(`正在按草稿测试 ${eid} 连接...`);
    const r = await fetch('/api/config/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entity: eid, override: draftBindings[eid] }),
    });
    const d = await r.json();
    setStatusMsg(d.ok ? `[通过] ${eid}: ${d.message}` : `[失败] ${d.message}`);
  };

  const handleSaveSoul = async () => {
    const r = await fetch(`/api/entities/${encodeURIComponent(selectedNationId)}/soul`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: soulText }),
    });
    setStatusMsg(r.ok ? `已更新 ${selectedNationId} 的 SOUL.md（对 LLM 只读）` : '保存 SOUL.md 失败');
  };

  const handleSaveMemory = async () => {
    const r = await fetch(`/api/entities/${encodeURIComponent(selectedNationId)}/memory?save_id=${encodeURIComponent(saveId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: memText }),
    });
    setStatusMsg(r.ok ? `已手动纠偏 ${selectedNationId} 的私有记忆（旧版已留快照）` : '保存记忆失败');
    if (r.ok) void loadSoulMemory(selectedNationId);
  };

  const handleRollbackMemory = async (snap: string) => {
    const r = await fetch(`/api/entities/${encodeURIComponent(selectedNationId)}/memory/rollback?save_id=${encodeURIComponent(saveId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ snapshot: snap }),
    });
    setStatusMsg(r.ok ? `已回滚至快照 ${snap}` : '回滚失败');
    if (r.ok) void loadSoulMemory(selectedNationId);
  };

  const handleAddLore = async () => {
    const keys = newLoreKeys.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
    const r = await fetch('/api/lore/entries', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: newLoreTitle.trim() || '未命名设定',
        content: newLoreContent.trim(),
        constant: newLoreConstant,
        keys,
        position: newLorePos,
        targets: ['monarch_decision', 'chronicler'],
        priority: 100,
        enabled: true,
      }),
    });
    const d = await r.json();
    if (r.ok) {
      setNewLoreTitle('');
      setNewLoreContent('');
      setNewLoreKeys('');
      setLoreEntries(d.lorebook || []);
      setStatusMsg('已写入世界书条目');
    } else {
      setStatusMsg(`写入失败：${d.detail || r.status}`);
    }
  };

  const handleDeleteLore = async (id: string) => {
    const r = await fetch(`/api/lore/entries/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (r.ok) {
      const d = await r.json();
      setLoreEntries(d.lorebook || []);
      setStatusMsg('已删除世界书条目');
    }
  };

  const handlePreviewLore = async () => {
    const r = await fetch('/api/lore/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: 'monarch_decision', sample_texts: [previewSample] }),
    });
    if (r.ok) setPreviewRes(await r.json());
  };

  const handleSaveWriter = async () => {
    const r = await fetch('/api/lore/writer', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(writerVoice),
    });
    setStatusMsg(r.ok ? `已切换史官执笔人设：${writerVoice.name}` : '保存执笔人设失败');
  };

  const profileNames = cfg ? Object.keys(cfg.profiles) : [];

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-tabs">
            <button type="button" className={`pill-btn ${tab === 'profiles' ? 'active' : ''}`} onClick={() => setTab('profiles')}>
              1. 主 LLM 与配置档案
            </button>
            <button type="button" className={`pill-btn ${tab === 'entities' ? 'active' : ''}`} onClick={() => setTab('entities')}>
              2. 实体 LLM 分配
            </button>
            <button type="button" className={`pill-btn ${tab === 'soul_memory' ? 'active' : ''}`} onClick={() => setTab('soul_memory')}>
              3. 国主灵魂与记忆
            </button>
            <button type="button" className={`pill-btn ${tab === 'lore_writer' ? 'active' : ''}`} onClick={() => setTab('lore_writer')}>
              4. 世界书与史官写手
            </button>
          </div>
          <button type="button" className="icon-btn" onClick={onClose}>×</button>
        </div>

        {statusMsg && <div className="modal-status">{statusMsg}</div>}

        <div className="modal-body">
          {tab === 'profiles' && cfg && (
            <div className="gov-section">
              <div className="entity-card" style={{ marginBottom: 10 }}>
                <div className="entity-card-head">
                  <strong>本机 WorkBuddy 多账号 LLM 池（只读复用，零密钥落盘）</strong>
                  <span className="muted-tag">
                    {wbStatus
                      ? `国区(cn): ${wbStatus.regions.cn?.account_count ?? 0} 账号 · 国际(global): ${wbStatus.regions.global?.account_count ?? 0} 账号`
                      : '正在探测本机登录态...'}
                  </span>
                </div>
                {wbStatus && (
                  <div className="muted-tag" style={{ marginBottom: 6 }}>
                    {(['cn', 'global'] as const).map((reg) => {
                      const info = wbStatus.regions[reg];
                      if (!info || !info.signed_in) return null;
                      const accText = info.accounts
                        .map((a) => `${a.label}(${a.available ? '可用' : a.status})`)
                        .join(' / ');
                      return (
                        <div key={reg}>
                          [{reg}] 账号：{accText} · 已缓存模型：{info.cached_model_count}
                        </div>
                      );
                    })}
                    {!wbStatus.regions.cn?.signed_in && !wbStatus.regions.global?.signed_in && (
                      <div>未检测到本机已登录 WorkBuddy 账号（请先在本机 WorkBuddy 客户端登录）</div>
                    )}
                  </div>
                )}
                <div className="row-bar">
                  <button type="button" className="btn-secondary" disabled={wbBusy} onClick={() => void loadWorkBuddyStatus(true)}>
                    刷新登录态
                  </button>
                  <button type="button" className="btn-secondary" disabled={wbBusy} onClick={() => void handleSyncWorkBuddy(false)}>
                    同步 WorkBuddy 接入点
                  </button>
                  <button type="button" className="btn-primary" disabled={wbBusy} onClick={() => void handleSyncWorkBuddy(true)}>
                    同步并设为主 LLM
                  </button>
                </div>
              </div>

              <div className="row-bar">
                <label>选择档案：</label>
                <select
                  value={selectedProfile}
                  onChange={(e) => {
                    const name = e.target.value;
                    selectedProfileRef.current = name;
                    setSelectedProfile(name);
                    setAvailableModels(profileModelsMap[name] || []);
                    if (cfg.profiles[name]) setProfForm(cfg.profiles[name]);
                  }}
                >
                  {profileNames.map((n) => (
                    <option key={n} value={n}>
                      {n} {n === cfg.main_profile ? '(主 LLM)' : ''}
                    </option>
                  ))}
                </select>
                <button type="button" className="btn-secondary" onClick={handleSetMain} disabled={selectedProfile === cfg.main_profile}>
                  设为主 LLM
                </button>
                <button type="button" className="btn-secondary" onClick={handleDeleteProfile} disabled={cfg.locked[selectedProfile] || profileNames.length <= 1}>
                  删除
                </button>
                <span className="muted-tag">
                  占用：{cfg.usage[selectedProfile]?.length ? cfg.usage[selectedProfile].join(', ') : '空闲'}
                </span>
              </div>

              <div className="form-grid">
                <label>Base URL<input value={profForm.base_url} onChange={(e) => setProfForm({ ...profForm, base_url: e.target.value })} /></label>
                <label>API Key<input value={profForm.api_key} onChange={(e) => setProfForm({ ...profForm, api_key: e.target.value })} /></label>
                <label>Model<input value={profForm.model} onChange={(e) => setProfForm({ ...profForm, model: e.target.value })} /></label>
                <label>Temperature<input type="number" step="0.05" value={profForm.temperature} onChange={(e) => setProfForm({ ...profForm, temperature: Number(e.target.value) })} /></label>
                <label>Max Tokens<input type="number" value={profForm.max_tokens} onChange={(e) => setProfForm({ ...profForm, max_tokens: Number(e.target.value) })} /></label>
                <label>思考链开关 (Think)
                  <select value={profForm.think} onChange={(e) => setProfForm({ ...profForm, think: e.target.value })}>
                    <option value="auto">auto（默认）</option>
                    <option value="off">off（本地关闭思考）</option>
                    <option value="on">on（开启思考）</option>
                  </select>
                </label>
                <label>容灾回退档案 (Fallback)
                  <select
                    value={(profForm.fallback_profiles && profForm.fallback_profiles[0]) || ''}
                    onChange={(e) => setProfForm({ ...profForm, fallback_profiles: e.target.value ? [e.target.value] : [] })}
                  >
                    <option value="">无自动回退</option>
                    {profileNames.filter((n) => n !== selectedProfile).map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="row-bar">
                <button type="button" className="btn-secondary" onClick={handleFetchModels}>拉取可用模型</button>
                {availableModels.length > 0 && (
                  <select
                    value={profForm.model}
                    onChange={(e) => setProfForm({ ...profForm, model: e.target.value })}
                  >
                    {availableModels.map((m) => <option key={m.id} value={m.id}>{formatModelLabel(m)}</option>)}
                  </select>
                )}
                <button type="button" className="btn-secondary" onClick={handleTestProfile}>测试此档案连接</button>
                <button type="button" className="btn-primary" onClick={handleSaveProfile}>保存此档案</button>
              </div>

              <div className="row-bar divider-top">
                <input
                  placeholder="必填：输入新档案名（如 DeepSeek）"
                  style={{ minWidth: 210 }}
                  value={newProfileName}
                  onChange={(e) => setNewProfileName(e.target.value)}
                />
                <label className="inline-check">
                  <input type="checkbox" checked={newProfileSetMain} onChange={(e) => setNewProfileSetMain(e.target.checked)} />
                  存后设为主 LLM
                </label>
                <button type="button" className="btn-primary" onClick={handleCreateProfile}>另存为新档案</button>
              </div>
            </div>
          )}

          {tab === 'entities' && cfg && (
            <div className="gov-section">
              <div className="muted-tag">
                支持「单接入点 + 实体级模型覆写」：即使保持「继承主 LLM」，也可直接在模型下拉框为单个实体切换该接入点下的任意模型；取消勾选可指定独立档案或「【规则】内置引擎」。
              </div>
              <div className="entity-cards">
                {entityList.map((ent) => {
                  const b = draftBindings[ent.id] ?? { same_llm: true, profile: cfg.main_profile, model: null, temperature: null, max_tokens: null, think: null };
                  const res = cfg.resolved[ent.id];
                  const isFocused = focusEntityId === ent.id;
                  const isRuleMode = !b.same_llm && b.profile === '__rule__';
                  const targetProfName = b.same_llm ? cfg.main_profile : b.profile;
                  const targetProfObj = isRuleMode ? null : cfg.profiles[targetProfName];
                  const catalogForTarget = isRuleMode ? [] : (profileModelsMap[targetProfName] || []);
                  const effTempHint = targetProfObj ? `Temp(档案 ${targetProfObj.temperature})` : '规则模式';
                  const effThinkHint = targetProfObj ? `Think(档案:${targetProfObj.think})` : '规则模式';
                  const effModelHint = targetProfObj ? `继承默认模型 (${targetProfObj.model})` : '规则模式';
                  return (
                    <div key={ent.id} className={`entity-card ${isFocused ? 'focused' : ''}`}>
                      <div className="entity-card-head">
                        <strong>{ent.label}</strong>
                        <span className="muted-tag">
                          {res
                            ? res.profile === '【规则】'
                              ? '内置规则托管（免 LLM）'
                              : `${res.inherited ? '继承主 LLM' : '独立档案'}：${res.profile} · ${res.model}${res.model_override ? ' (覆写)' : ''} · T=${res.temperature} · think:${res.think}`
                            : ent.id}
                        </span>
                      </div>
                      <div className="entity-card-controls">
                        <label className="inline-check">
                          <input
                            type="checkbox"
                            checked={b.same_llm}
                            onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, same_llm: e.target.checked } })}
                          />
                          继承主 LLM
                        </label>
                        <select
                          disabled={b.same_llm}
                          value={b.profile}
                          onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, profile: e.target.value, model: null } })}
                        >
                          {ent.group === 'nation' && (
                            <option value="__rule__">【规则】内置引擎（免LLM）</option>
                          )}
                          {profileNames.map((pn) => <option key={pn} value={pn}>{pn}</option>)}
                        </select>
                        {catalogForTarget.length > 0 ? (
                          <select
                            disabled={isRuleMode}
                            value={b.model ?? ''}
                            onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, model: e.target.value || null } })}
                          >
                            <option value="">{effModelHint}</option>
                            {catalogForTarget.map((m) => (
                              <option key={m.id} value={m.id}>{formatModelLabel(m)}</option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type="text"
                            placeholder={effModelHint}
                            disabled={isRuleMode}
                            value={b.model ?? ''}
                            onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, model: e.target.value.trim() || null } })}
                          />
                        )}
                        <input
                          type="number"
                          step="0.05"
                          placeholder={effTempHint}
                          disabled={isRuleMode}
                          value={b.temperature ?? ''}
                          onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, temperature: e.target.value === '' ? null : Number(e.target.value) } })}
                        />
                        <select
                          disabled={isRuleMode}
                          value={b.think ?? ''}
                          onChange={(e) => setDraftBindings({ ...draftBindings, [ent.id]: { ...b, think: e.target.value || null } })}
                        >
                          <option value="">{effThinkHint}</option>
                          <option value="off">think: off</option>
                          <option value="on">think: on</option>
                          <option value="auto">think: auto</option>
                        </select>
                        <button type="button" className="btn-secondary" disabled={isRuleMode} onClick={() => void handleTestEntity(ent.id)}>测试</button>
                        <button type="button" className="btn-primary" onClick={() => void handleSaveEntity(ent.id)}>保存</button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {tab === 'soul_memory' && (
            <div className="gov-section">
              <div className="row-bar">
                <label>选择国家：</label>
                <select value={selectedNationId} onChange={(e) => setSelectedNationId(e.target.value)}>
                  {nations.map((n) => <option key={n.id} value={n.id}>{n.name} ({n.id})</option>)}
                </select>
                <span className="muted-tag">当前存档：{saveId} · 记忆占用：{memText.length} / {memBudget} 字</span>
              </div>
              <div className="dual-editor">
                <div>
                  <div className="card-title">
                    <span>灵魂 SOUL.md（对 LLM 物理只读）</span>
                    <button type="button" className="btn-primary" onClick={handleSaveSoul}>保存灵魂</button>
                  </div>
                  <textarea rows={12} value={soulText} onChange={(e) => setSoulText(e.target.value)} />
                </div>
                <div>
                  <div className="card-title">
                    <span>私有记忆 MEMORY.md（本局隔离）</span>
                    <button type="button" className="btn-primary" onClick={handleSaveMemory}>手动纠偏</button>
                  </div>
                  <textarea rows={12} value={memText} onChange={(e) => setMemText(e.target.value)} placeholder="本局尚无私有记忆，运行 LLM 推演后自动同步落盘..." />
                  {memSnaps.length > 0 && (
                    <div className="row-bar">
                      <span className="muted-tag">历史快照回滚：</span>
                      {memSnaps.slice(0, 3).map((s) => (
                        <button key={s} type="button" className="btn-secondary" onClick={() => void handleRollbackMemory(s)}>
                          {s.slice(7, 15)}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {tab === 'lore_writer' && (
            <div className="gov-section">
              <div className="card-title">史官执笔人设（仅注入形态 B 编年史，严禁污染形态 A 国主 JSON）</div>
              <div className="row-bar">
                {writerPresets.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className={`pill-btn ${writerVoice.id === p.id ? 'active' : ''}`}
                    onClick={() => setWriterVoice(p)}
                  >
                    {p.name}
                  </button>
                ))}
                <button type="button" className="btn-primary" onClick={handleSaveWriter}>应用执笔人设</button>
              </div>
              <textarea rows={3} value={writerVoice.content} onChange={(e) => setWriterVoice({ ...writerVoice, id: 'custom', content: e.target.value })} />

              <div className="card-title divider-top">世界书 Lorebook（常量池与动态池隔离，支持 #条目名# 递归引用）</div>
              <div className="lore-add-grid">
                <input placeholder="条目标题（目录与 #引用键#）" value={newLoreTitle} onChange={(e) => setNewLoreTitle(e.target.value)} />
                <input placeholder="触发词（逗号分隔，常量留空）" value={newLoreKeys} onChange={(e) => setNewLoreKeys(e.target.value)} disabled={newLoreConstant} />
                <select value={newLorePos} onChange={(e) => setNewLorePos(e.target.value as 'before' | 'after')}>
                  <option value="before">位置: before</option>
                  <option value="after">位置: after</option>
                </select>
                <label className="inline-check">
                  <input type="checkbox" checked={newLoreConstant} onChange={(e) => setNewLoreConstant(e.target.checked)} />
                  常量必注入
                </label>
                <button type="button" className="btn-primary" onClick={handleAddLore}>添加条目</button>
              </div>
              <textarea rows={2} placeholder="设定正文（进提示词内容）" value={newLoreContent} onChange={(e) => setNewLoreContent(e.target.value)} />

              <div className="lore-list">
                {loreEntries.map((e) => (
                  <div key={e.id} className="lore-row">
                    <div>
                      <strong>{e.title}</strong> [{e.constant ? '常量' : `触发:${e.keys.join('/') || '无(永不命中)'}`}] ({e.position})
                      <div className="muted-tag">{e.content}</div>
                    </div>
                    <button type="button" className="btn-secondary" onClick={() => void handleDeleteLore(e.id)}>删</button>
                  </div>
                ))}
              </div>

              <div className="row-bar divider-top">
                <input placeholder="输入测试上下文预览世界书命中与 dropped..." value={previewSample} onChange={(e) => setPreviewSample(e.target.value)} />
                <button type="button" className="btn-secondary" onClick={handlePreviewLore}>预览命中</button>
              </div>
              {previewRes && (
                <div className="muted-tag">
                  常量池 {previewRes.constant_used}/{previewRes.constant_budget} 字 · 动态池 {previewRes.dynamic_used}/{previewRes.dynamic_budget} 字 ·
                  命中 {previewRes.before.length + previewRes.after.length} 条 · 裁切 dropped {previewRes.dropped.length} 条
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
