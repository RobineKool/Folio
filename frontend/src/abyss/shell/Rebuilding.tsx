import {switchUi} from '../../uiPreference';
import type {Page} from '../types';
import {MENU} from './Command';

// Pages that are not rebuilt yet point to the classic page with the same functions (same data).
const CLASSIC: Partial<Record<Page, string>> = {
  analysis: '盈亏分析',
  collection: '分类与标签',
  sync: '连接与同步（同步任务、同步记录、连接设置）',
  adapters: '平台与适配包',
  settings: '连接与同步 › 备份与帮助',
};

export function Rebuilding({page}: {page: Page}) {
  const m = MENU.find((x) => x.page === page)!;
  return <section className="todo" aria-label={m.zh}>
    <span className="todo-code">{m.n} / {m.en}</span>
    <h2>“{m.zh}”正在按新界面重做</h2>
    <p>这一页的功能目前在经典界面的“{CLASSIC[page]}”里。两个界面读取同一份本机数据，切换不影响持仓和设置。</p>
    <button className="btn btn-primary" onClick={() => switchUi('classic')}>在经典界面中打开</button>
  </section>;
}
