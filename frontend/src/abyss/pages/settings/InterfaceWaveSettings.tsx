// Native Folio "INTERFACE 界面" controls with clear Level-1 / Level-2 hierarchy:
// - Level 1: 页面转场效果 (海浪冲刷 | 原版斜切) -> Level 2 parameter bar appears ONLY when 海浪冲刷 is selected.
// - Level 1: 持仓高亮风格 (斜切反白 | 潮汐套印 | 海浪冲刷) -> Level 2 preview & parameter bar appears ONLY when 海浪冲刷 is selected.
import {lazy, Suspense, useEffect, useState, useSyncExternalStore, type CSSProperties} from 'react';
import {useMotion} from '../../motion';
import {AssetTile} from '../../ui/AssetTile';
import {Icon} from '../../ui/Icon';
import type {Row} from '../../types';
import {
  DEFAULT_TIDE_CARDS_CONFIG,
  DEFAULT_TIDE_LIST_CONFIG,
  DEFAULT_WAVE_CONFIG,
  loadHighlightStyle,
  loadWaveConfig,
  PRESET_DURATION_MS,
  requestTidePulse,
  requestWaveReplay,
  saveHighlightStyle,
  saveWaveConfig,
  subscribeHighlightStyle,
  subscribeWaveConfig,
  subscribeWaveReadiness,
  waveReadiness,
  type HighlightStyle,
  type TideConfig,
  type TideDirection,
  type TideView,
  type WaveConfig,
  type WaveDirection,
  type WavePalette,
  type WavePreset,
  type WaveRetreatStyle,
  type WaveScope,
} from '../../wave/waveFlag';
import '../../wave/wave.css';

const LazyHoldingTideCanvas = lazy(() => import('../../wave/HoldingTideCanvas'));

const PALETTE_LABEL: Record<WavePalette, string> = {
  abyss: '钴蓝',
  teal: '青绿',
};

const PALETTE_OPTIONS: [WavePalette, string][] = [
  ['abyss', '钴蓝'],
  ['teal', '青绿'],
];

const WAVE_DIRS: {id: WaveDirection; arrow: string; label: string}[] = [
  {id: 'bottom-up', arrow: '↑', label: '下→上'},
  {id: 'left-right', arrow: '→', label: '左→右'},
  {id: 'top-down', arrow: '↓', label: '上→下'},
  {id: 'right-left', arrow: '←', label: '右→左'},
  {id: 'auto', arrow: '⇅', label: '随菜单序'},
];

const TIDE_DIRS: {id: TideDirection; arrow: string; label: string}[] = [
  {id: 'bottom-up', arrow: '↑', label: '下→上'},
  {id: 'left-right', arrow: '→', label: '左→右'},
  {id: 'top-down', arrow: '↓', label: '上→下'},
  {id: 'right-left', arrow: '←', label: '右→左'},
];

const PRESET_LABEL: Record<WavePreset, string> = {
  fast: '疾速 0.8s',
  balanced: '平衡 1.1s',
  cinematic: '电影 1.5s',
};

const HIGHLIGHT_OPTIONS: {id: HighlightStyle; label: string}[] = [
  {id: 'cut', label: '斜切反白'},
  {id: 'tide', label: '潮汐套印'},
  {id: 'wave', label: '海浪冲刷'},
];

const SAMPLE_ROW = {
  id: '__settings-tide-preview__',
  symbol: 'NVDA',
  name: '示例标的 · 英伟达',
  category: 'stock',
  asset_type: 'stock',
  source: 'ibkr',
  account: '预览账户',
  currency: 'USD',
  risk: 'medium',
} as unknown as Row;

function WaveHighlightPreview({moving, view}: {moving: boolean; view: TideView}) {
  const [hovered, setHovered] = useState(false);
  const [locked, setLocked] = useState(false);

  const hot = locked || hovered;

  return (
    <div className="st-preview">
      <div className="st-preview-bar">
        <span className="st-preview-title">{view === 'list' ? '列表视图实时预览' : '卡片视图实时预览'}（移入涨潮，移出退潮）</span>
        <div className="st-preview-tools">
          <label className="st-check">
            <input type="checkbox" disabled={!moving} checked={locked} onChange={(e) => setLocked(e.target.checked)}/>
            <span>锁定涨潮试调</span>
          </label>
          <button type="button" className="btn btn-ghost btn-sm st-mini-btn" disabled={!moving || locked} onClick={requestTidePulse}>试播一次</button>
        </div>
      </div>

      <div
        className={'items st-preview-stage' + (view === 'cards' ? ' is-cards' : '') + (moving ? ' is-wave-tide' : '')}
        data-highlight="wave"
        data-moving={moving}
      >
        {view === 'list' ? (
          <div
            className={'row risk-medium st-sample-row' + (hot ? ' is-sel' : '') + (moving && hot ? ' is-tide-hot' : '')}
            onPointerEnter={() => setHovered(true)}
            onPointerLeave={() => setHovered(false)}
          >
            <span className="holding-highlight" aria-hidden="true">
              {moving && (
                <Suspense fallback={null}>
                  <LazyHoldingTideCanvas id="__settings-tide-preview__" hovered={hot} view="list" isFirst/>
                </Suspense>
              )}
              <span className="highlight-stamp"><AssetTile asset={SAMPLE_ROW} imprint/></span>
            </span>
            <span className="no">01</span>
            <AssetTile asset={SAMPLE_ROW}/>
            <span className="nm"><strong>{SAMPLE_ROW.name}</strong><small>持仓高亮实时预览 · 悬停测试手感</small></span>
            <span className="val">59,850.00<small>USD</small></span>
            <span className="pl gain">+18,650.00<small>+45.27%</small></span>
            <span className="tg-line"><span className="tg tg-risk" style={{'--tc': '#ffd48a'} as CSSProperties}>中风险</span><span className="tg tg-blue">核心配置</span></span>
          </div>
        ) : (
          <div className="st-sample-card-wrap" onPointerEnter={() => setHovered(true)} onPointerLeave={() => setHovered(false)}>
            <article className={'card risk-medium st-sample-card' + (moving && hot ? ' is-tide-hot' : '') + (!moving && hot ? ' is-sample-hover' : '')}>
              <span className="holding-highlight" aria-hidden="true">
                {moving && (
                  <Suspense fallback={null}>
                    <LazyHoldingTideCanvas id="__settings-tide-preview__" hovered={hot} view="cards" isFirst/>
                  </Suspense>
                )}
                <span className="highlight-stamp"><AssetTile asset={SAMPLE_ROW} imprint/></span>
              </span>
              <header className="cd-head"><span className="no">01</span><AssetTile asset={SAMPLE_ROW} size={24}/><div className="cd-name"><strong>{SAMPLE_ROW.name}</strong><small>悬停测试卡片涨退潮</small></div></header>
              <div className="cd-value"><span>当前市值 USD</span><strong>59,850.00</strong></div>
              <div className="cd-pnl gain"><span>持仓盈亏</span><b>+18,650.00<small>+45.27%</small></b></div>
            </article>
          </div>
        )}
      </div>
    </div>
  );
}

export function InterfaceWaveSettings({visible}: {visible: boolean}) {
  const {moving} = useMotion();
  const readiness = useSyncExternalStore(subscribeWaveReadiness, waveReadiness, waveReadiness);
  const [highlight, setHighlight] = useState<HighlightStyle>(loadHighlightStyle);
  const [config, setConfig] = useState<WaveConfig>(() => loadWaveConfig());
  const [openWave, setOpenWave] = useState(false);
  const [openTide, setOpenTide] = useState(false);
  const [tideView, setTideView] = useState<TideView>('list');

  useEffect(() => subscribeHighlightStyle(setHighlight), []);
  useEffect(() => subscribeWaveConfig(setConfig), []);

  const updateConfig = (next: WaveConfig) => {
    setConfig(next);
    saveWaveConfig(next);
  };
  const patchWave = (partial: Partial<WaveConfig>) => updateConfig({...config, ...partial});
  const patchTideView = (view: TideView, partial: Partial<TideConfig>) =>
    updateConfig({...config, tide: {...config.tide, [view]: {...config.tide[view], ...partial}}});
  const patchTide = (partial: Partial<TideConfig>) => patchTideView(tideView, partial);
  const setPreset = (preset: WavePreset) => patchWave({preset, durationMs: PRESET_DURATION_MS[preset]});

  const pickHighlight = (style: HighlightStyle) => {
    setHighlight(style);
    saveHighlightStyle(style);
    if (style !== 'wave') setOpenTide(false);
  };

  const pickTransition = (active: boolean) => {
    patchWave({active});
    if (!active) setOpenWave(false);
  };

  const tide = config.tide[tideView];
  const waveDirInfo = WAVE_DIRS.find((d) => d.id === config.direction) ?? WAVE_DIRS[0];
  const listDirInfo = TIDE_DIRS.find((d) => d.id === config.tide.list.direction) ?? TIDE_DIRS[1];
  const cardsDirInfo = TIDE_DIRS.find((d) => d.id === config.tide.cards.direction) ?? TIDE_DIRS[0];
  const otherView: TideView = tideView === 'list' ? 'cards' : 'list';
  const defaultForView = tideView === 'list' ? DEFAULT_TIDE_LIST_CONFIG : DEFAULT_TIDE_CARDS_CONFIG;

  return (
    <>
      {/* Level 1: 页面转场效果 (海浪冲刷 | 原版斜切) */}
      <div className="set-row set-row-expandable">
        <div className="set-row-main">
          <span className="set-label">
            <b>页面转场效果</b>
            <small>{moving ? '切换主导航页面时的过渡动效。选择“海浪冲刷”可进一步微调配色、方向与泡沫。' : '当前已关闭“动态视觉”，开启后页面转场效果才会生效。'}</small>
          </span>
          <div className="seg" role="group" aria-label="页面转场效果">
            <button type="button" aria-pressed={config.active} onClick={() => pickTransition(true)}>海浪冲刷</button>
            <button type="button" aria-pressed={!config.active} onClick={() => pickTransition(false)}>原版斜切</button>
          </div>
        </div>

        {/* Level 2: only revealed when "海浪冲刷" is chosen */}
        {config.active && (
          <div className="st-sub" aria-label="页面转场海浪冲刷二级设置">
            <div className="st-sub-head">
              <div className="st-sub-meta">
                <span className="st-sub-tag">海浪冲刷参数</span>
                <small>{PALETTE_LABEL[config.palette]} · {waveDirInfo.arrow} {waveDirInfo.label} · {PRESET_LABEL[config.preset]} · 海沫 {Math.round(config.foamDensity * 100)}%</small>
              </div>
              <div className="st-sub-acts">
                <button type="button" className="btn btn-ghost btn-sm st-mini-btn" disabled={!moving || readiness !== 'ready'} onClick={requestWaveReplay}>
                  <Icon name="play" size={12}/>{!moving || readiness === 'ready' ? '试播一次' : readiness === 'loading' ? '准备中…' : '试播不可用'}
                </button>
                <button type="button" className={'text-link st-expand' + (openWave ? ' is-open' : '')} aria-expanded={openWave} onClick={() => setOpenWave((v) => !v)}>
                  {openWave ? '收起微调' : '微调参数'} <i aria-hidden="true"/>
                </button>
              </div>
            </div>

            {openWave && (
              <div className="st-sub-body">
                <div className="st-grid">
                  <div className="st-field">
                    <span>水体配色</span>
                    <div className="seg seg-sm" role="group" aria-label="转场水体配色">
                      {PALETTE_OPTIONS.map(([id, label]) => (
                        <button key={id} type="button" aria-pressed={config.palette === id} onClick={() => patchWave({palette: id})}>{label}</button>
                      ))}
                    </div>
                  </div>

                  <div className="st-field">
                    <span>退潮方式</span>
                    <div className="seg seg-sm" role="group" aria-label="转场退潮方式">
                      {([['recede', '回退退潮'], ['passthrough', '贯穿扫过']] as [WaveRetreatStyle, string][]).map(([id, label]) => (
                        <button key={id} type="button" aria-pressed={config.retreatStyle === id} onClick={() => patchWave({retreatStyle: id})}>{label}</button>
                      ))}
                    </div>
                  </div>

                  <div className="st-field st-field-wide">
                    <span>冲刷方向</span>
                    <div className="seg seg-sm" role="group" aria-label="转场冲刷方向">
                      {WAVE_DIRS.map((d) => (
                        <button key={d.id} type="button" aria-pressed={config.direction === d.id} onClick={() => patchWave({direction: d.id})}>
                          <em className="st-arrow">{d.arrow}</em> {d.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="st-field">
                    <span>转场节奏</span>
                    <div className="seg seg-sm" role="group" aria-label="转场节奏">
                      {([['fast', '疾速 0.8s'], ['balanced', '平衡 1.1s'], ['cinematic', '电影 1.5s']] as [WavePreset, string][]).map(([id, label]) => (
                        <button key={id} type="button" aria-pressed={config.preset === id} onClick={() => setPreset(id)}>{label}</button>
                      ))}
                    </div>
                  </div>

                  <div className="st-field">
                    <span>覆盖范围</span>
                    <div className="seg seg-sm" role="group" aria-label="转场覆盖范围">
                      {([['fullscreen', '全屏沉浸'], ['stage', '仅右侧舞台']] as [WaveScope, string][]).map(([id, label]) => (
                        <button key={id} type="button" aria-pressed={config.scope === id} onClick={() => patchWave({scope: id})}>{label}</button>
                      ))}
                    </div>
                  </div>

                  <label className="st-slider st-field-wide">
                    <span>海沫浓度 <b>{Math.round(config.foamDensity * 100)}%</b></span>
                    <input type="range" min="0.45" max="1.55" step="0.05" value={config.foamDensity} onChange={(e) => patchWave({foamDensity: Number(e.target.value)})}/>
                  </label>
                </div>

                <div className="st-drawer-foot">
                  <div className="st-checks">
                    <label className="st-check">
                      <input type="checkbox" checked={config.domRefraction} onChange={(e) => patchWave({domRefraction: e.target.checked})}/>
                      <span>退潮玻璃水珠真实折射</span>
                    </label>
                    <label className="st-check">
                      <input type="checkbox" checked={config.audio} onChange={(e) => patchWave({audio: e.target.checked})}/>
                      <span>海浪环境音效</span>
                    </label>
                  </div>
                  <div className="st-actions">
                    <button type="button" className="text-link" onClick={() => updateConfig({...DEFAULT_WAVE_CONFIG, active: true, tide: config.tide})}>恢复默认</button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Level 1: 持仓高亮风格 (斜切反白 | 潮汐套印 | 海浪冲刷) */}
      <div className="set-row set-row-expandable">
        <div className="set-row-main">
          <span className="set-label">
            <b>持仓高亮风格</b>
            <small>鼠标移过资产总览的持仓行或卡片时的高亮方式。选择“海浪冲刷”可为列表与卡片分别定制涨退潮手感。</small>
          </span>
          <div className="seg" role="group" aria-label="持仓高亮风格">
            {HIGHLIGHT_OPTIONS.map((opt) => (
              <button key={opt.id} type="button" aria-pressed={highlight === opt.id} onClick={() => pickHighlight(opt.id)}>{opt.label}</button>
            ))}
          </div>
        </div>

        {/* Level 2: only revealed when "海浪冲刷" is chosen */}
        {highlight === 'wave' && (
          <div className="st-sub" aria-label="持仓高亮海浪冲刷二级设置">
            <div className="st-sub-head">
              <div className="st-sub-meta">
                <span className="st-sub-tag">海浪冲刷参数</span>
                <small>
                  列表：{PALETTE_LABEL[config.tide.list.palette]} · {listDirInfo.arrow} {listDirInfo.label} · 海沫 {Math.round(config.tide.list.foamDensity * 100)}%
                  {' ｜ '}
                  卡片：{PALETTE_LABEL[config.tide.cards.palette]} · {cardsDirInfo.arrow} {cardsDirInfo.label} · 海沫 {Math.round(config.tide.cards.foamDensity * 100)}%
                </small>
              </div>
              <div className="st-sub-acts">
                <button type="button" className={'text-link st-expand' + (openTide ? ' is-open' : '')} aria-expanded={openTide} onClick={() => setOpenTide((v) => !v)}>
                  {openTide ? '收起微调' : '微调参数'} <i aria-hidden="true"/>
                </button>
              </div>
            </div>

            {openTide && (
              <div className="st-sub-body">
                <div className="st-view-tabs">
                  <div className="seg seg-sm" role="tablist" aria-label="持仓高亮视图参数切换">
                    <button type="button" role="tab" aria-selected={tideView === 'list'} aria-pressed={tideView === 'list'} onClick={() => setTideView('list')}>列表视图</button>
                    <button type="button" role="tab" aria-selected={tideView === 'cards'} aria-pressed={tideView === 'cards'} onClick={() => setTideView('cards')}>卡片视图</button>
                  </div>
                  <span className="st-view-hint">列表与卡片拥有独立参数，下方预览与滑块均作用于当前视图</span>
                </div>

                <WaveHighlightPreview moving={moving && visible} view={tideView}/>

                <div className="st-grid st-grid-tide">
                  <div className="st-field">
                    <span>水体配色</span>
                    <div className="seg seg-sm" role="group" aria-label="持仓海浪水体配色">
                      {PALETTE_OPTIONS.map(([id, label]) => (
                        <button key={id} type="button" aria-pressed={tide.palette === id} onClick={() => patchTide({palette: id})}>{label}</button>
                      ))}
                    </div>
                  </div>

                  <div className="st-field">
                    <span>涨潮方向</span>
                    <div className="seg seg-sm" role="group" aria-label="持仓海浪涨潮方向">
                      {TIDE_DIRS.map((d) => (
                        <button key={d.id} type="button" aria-pressed={tide.direction === d.id} onClick={() => patchTide({direction: d.id})}>
                          <em className="st-arrow">{d.arrow}</em> {d.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="st-sliders">
                  <label className="st-slider">
                    <span>涨潮速度 <b>{tide.riseSpeed.toFixed(1)}×</b></span>
                    <input type="range" min="0.4" max="2.0" step="0.1" value={tide.riseSpeed} onChange={(e) => patchTide({riseSpeed: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider">
                    <span>退潮速度 <b>{tide.ebbSpeed.toFixed(1)}×</b></span>
                    <input type="range" min="0.4" max="2.0" step="0.1" value={tide.ebbSpeed} onChange={(e) => patchTide({ebbSpeed: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider">
                    <span>海沫浓度 <b>{Math.round(tide.foamDensity * 100)}%</b></span>
                    <input type="range" min="0.4" max="1.8" step="0.05" value={tide.foamDensity} onChange={(e) => patchTide({foamDensity: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider">
                    <span>泡沫细腻 <b>{tide.foamScale.toFixed(1)}×</b></span>
                    <input type="range" min="0.6" max="1.8" step="0.1" value={tide.foamScale} onChange={(e) => patchTide({foamScale: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider">
                    <span>浪形起伏 <b>{tide.waveAmp.toFixed(1)}×</b></span>
                    <input type="range" min="0.4" max="1.8" step="0.1" value={tide.waveAmp} onChange={(e) => patchTide({waveAmp: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider">
                    <span>水体浓度 <b>{Math.round(tide.opacity * 100)}%</b></span>
                    <input type="range" min="0.45" max="1.0" step="0.05" value={tide.opacity} onChange={(e) => patchTide({opacity: Number(e.target.value)})}/>
                  </label>
                  <label className="st-slider st-field-wide">
                    <span>高潮停驻水位 <b>{Math.round(tide.maxLevel * 100)}%</b></span>
                    <input type="range" min="0.65" max="1.0" step="0.01" value={tide.maxLevel} onChange={(e) => patchTide({maxLevel: Number(e.target.value)})}/>
                  </label>
                </div>

                <div className="st-drawer-foot">
                  <div className="st-checks">
                    <label className="st-check">
                      <input type="checkbox" checked={tide.sparkle} onChange={(e) => patchTide({sparkle: e.target.checked})}/>
                      <span>退潮残留微水珠</span>
                    </label>
                  </div>
                  <div className="st-actions">
                    <button type="button" className="text-link" onClick={() => patchTideView(otherView, {...tide})}>
                      {tideView === 'list' ? '同步到卡片视图' : '同步到列表视图'}
                    </button>
                    <button type="button" className="text-link" onClick={() => patchTide({...defaultForView})}>
                      恢复{tideView === 'list' ? '列表' : '卡片'}默认
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  );
}
