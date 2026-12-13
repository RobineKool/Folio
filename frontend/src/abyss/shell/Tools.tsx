import {useFolio} from '../data';
import {useMotion} from '../motion';
import {Icon} from '../ui/Icon';
import {useToast} from '../ui/Toast';

export function Tools() {
  const {moving, reduced, paused, toggle} = useMotion();
  const {base, changingBase, changeBase} = useFolio();
  const toast = useToast();
  const title = reduced ? '系统开启了“减少动画”，这里跟随系统保持静止' : paused ? '打开动态视觉' : '关闭动态视觉';
  async function pick(value: string) {
    try { await changeBase(value); toast({title: '记账货币已切换', text: `合计、比例和盈亏改用 ${value} 显示。`, kind: 'ok'}); }
    catch (e) { toast({title: '记账货币没有切换', text: (e as Error).message, kind: 'error'}); }
  }
  return <div className="a-tools">
    <button className="tb-btn" aria-pressed={moving} title={title} onClick={toggle}><Icon name={moving ? 'pause' : 'play'} size={13}/>动态视觉</button>
    <label className="ccy"><small>记账</small><select aria-label="记账货币" value={base} disabled={changingBase} aria-busy={changingBase} onChange={(e) => void pick(e.target.value)}>{['USD', 'CNY', 'HKD', 'SGD'].map((c) => <option key={c}>{c}</option>)}</select></label>
  </div>;
}
