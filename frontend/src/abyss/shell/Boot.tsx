import {Component, type ErrorInfo, type ReactNode} from 'react';
import {switchUi} from '../../uiPreference';

/** Shown until the first dashboard arrives; on failure it offers a retry and the classic interface. */
export function Boot({error}: {error: string}) {
  return <div className="boot" role={error ? 'alert' : 'status'}>
    <div className="boot-card">
      <span className="boot-word">RELOAD.</span>
      <h1>持仓簿</h1>
      {error ? <>
        <p>本地资产库没有打开：{error}</p>
        <div className="boot-actions"><button className="btn btn-ink btn-sm" onClick={() => location.reload()}>重新连接</button><button className="btn btn-ghost btn-sm" onClick={() => switchUi('classic')}>打开经典界面</button></div>
      </> : <>
        <p>正在打开本地资产库…</p>
        <span className="boot-bar" aria-hidden="true"><i/></span>
      </>}
    </div>
  </div>;
}

/** A crash in the new interface must never lock anyone out: show the error and the way back. */
export class Crash extends Component<{children: ReactNode}, {error: Error | null}> {
  state = {error: null as Error | null};
  static getDerivedStateFromError(error: Error) { return {error}; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error('新界面出错', error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return <div className="boot" role="alert">
      <div className="boot-card">
        <span className="boot-word">OOPS.</span>
        <h1>新界面出错了</h1>
        <p>数据没有受影响。可以重新加载，或者先用经典界面。错误信息：{this.state.error.message}</p>
        <div className="boot-actions"><button className="btn btn-ink btn-sm" onClick={() => location.reload()}>重新加载</button><button className="btn btn-ghost btn-sm" onClick={() => switchUi('classic')}>切换到经典界面</button></div>
      </div>
    </div>;
  }
}
