import {Modal} from './Modal';
import {ConnectorWizard,type WizardProps} from './ConnectorWizard';

export function AccountWizard(props:WizardProps){
 if(props.adapter.manifest.protocol_version===3)return <ConnectorWizard {...props}/>;
 return <Modal title={props.adapter.manifest.name+' · 需要升级'} onClose={props.onClose} returnFocus={props.returnFocus}>
  <div className="modal-body"><p className="notice">此适配包使用的旧版连接入口已停用。请安装新版适配包，再重新授权并完成首次核对。</p><p>原有持仓和历史仍可查看。升级前的自动计划不会继续运行。</p></div>
  <div className="modal-actions"><button className="primary" onClick={props.onClose}>知道了</button></div>
 </Modal>;
}
