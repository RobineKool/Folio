"""Historical software records for retired native readers.

These are host-maintained verification records, not claims from package authors
or a scan of software installed on the user's computer. They do not describe
current protocol package compatibility or grant authority to run old readers.
"""
from copy import deepcopy


NATIVE_SOFTWARE = {
    'org.folio.usmart': {
        'software': '盈立证券 SG（uSMART Trade）',
        'summary': '桌面同步 · 已验证 V4.6.12',
        'environment': 'Windows 桌面端 · SG 区域 · 简体中文',
        'required_for': '美股账户同步、现金账户同步',
        'verified_versions': [
            {'version': 'V4.6.12', 'scope': '普通美股、碎股、美元现金', 'verification': '2026-10-18 本机手动测试通过'},
            {'version': 'V4.5.02', 'scope': '美股持仓计数兼容；不含现金验证', 'verification': '历史兼容记录，本轮未复测'},
        ],
        'version_note': '其他版本尚未验证；以上版本不是连续的兼容区间。客户端升级后请先手动同步并核对结果。',
        'setup': '需自行安装并登录客户端。读取前进入“我的”页，关闭弹窗；读取期间保持客户端在前台。',
        'independent_methods': 'PDF 文件和结单邮件导入不需要安装盈立桌面客户端。',
    },
    'org.folio.licaitong': {
        'software': 'Microsoft Edge',
        'summary': '网页登录 · 具体版本尚未记录',
        'environment': 'Windows 正式版浏览器',
        'required_for': '理财通网页登录同步',
        'verified_versions': [],
        'version_note': '历史手测未记录具体 Edge 版本，尚不能给出已验证版本或最低版本；请先用本机已更新的 Edge 完成首次登录和核对。',
        'setup': '需自行安装 Edge。程序使用独立窗口扫码登录，不使用日常浏览器个人配置。',
        'independent_methods': '证书文件和邮件导入不需要安装 Edge。',
    },
}


def software_compatibility(ident, *, trusted_official):
    if not trusted_official or ident not in NATIVE_SOFTWARE:
        return None
    return {**deepcopy(NATIVE_SOFTWARE[ident]), 'historical': True}
