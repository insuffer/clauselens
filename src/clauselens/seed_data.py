"""Static seed entities for the 衡契 HENGQI AI workbench.

Contract, risk, task, report and dashboard test data live in the generated
``seed_ccl_drr.py`` module (built from the MIT-licensed CCL-DRR subset under
``samples/ccl-drr/``). This file keeps the workspace, demo account, template
library and user settings that do not depend on the dataset.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .seed_ccl_drr import (
    ANALYTICS,
    CCL_DRR_SOURCE,
    CONTRACTS,
    NOTIFICATIONS,
    REPORTS,
    RISK_DISTRIBUTION_BASE,
    RULE_HIT_COUNTS,
    SEED_VERSION,
    TASKS,
    TREND,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
SAMPLE_CONTRACT_PATH = ROOT_DIR / "samples" / "software-development-service.txt"
SEED_CONTRACTS_DIR = ROOT_DIR / "samples" / "ccl-drr" / "contracts"

WORKSPACE = {
    "id": "ws_xinghe",
    "name": "星河科技",
    "plan": "法务部 · 企业版",
    "quotaTotal": 200,
    "quotaBaseUsed": len(CONTRACTS),
    "defaultPlaybook": "vendor-purchase-cn",
    "standardVersion": "v2.4",
}

USER = {
    "id": "u_001",
    "name": "林知远",
    "role": "法务经理",
    "email": "lin.zhiyuan@xinghe-tech.cn",
    "phone": "13800136621",
    "password": "hengqi2025",
    "avatarInitial": "林",
    "workspaceId": "ws_xinghe",
    "company": "星河科技有限公司",
}


def read_seed_contract_raw(contract: dict[str, Any]) -> str:
    """Read the committed contract text for a seeded CCL-DRR sample."""
    filename = contract.get("rawTextFile") or contract.get("filename")
    if filename:
        path = SEED_CONTRACTS_DIR / Path(filename).name
        if path.exists():
            return path.read_text(encoding="utf-8")
    return ""


def read_sample_contract() -> str:
    """Return the featured seed contract text (kept for backwards compatibility)."""
    featured = next((c for c in CONTRACTS if c.get("featured")), CONTRACTS[0] if CONTRACTS else None)
    if featured:
        text = read_seed_contract_raw(featured)
        if text:
            return text
    if SAMPLE_CONTRACT_PATH.exists():
        return SAMPLE_CONTRACT_PATH.read_text(encoding="utf-8")
    return "技术开发与知识产权合同（CCL-DRR-01）\n甲方：星河科技有限公司\n乙方：测试技术开发方"


TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "tpl_software_dev", "name": "软件开发与技术服务合同模板", "category": "技术开发",
        "description": "适用于定制开发、系统集成与技术服务项目，内置知识产权、验收与付款条款。",
        "clausesCount": 24, "usageCount": 86, "updatedAt": "2025-03-10",
        "tags": ["技术开发", "定制开发", "标准条款 v2.4"],
        "content": (
            "软件开发与技术服务合同\n\n"
            "甲方（委托方）：星河科技有限公司\n乙方（受托方）：[受托方名称]\n\n"
            "第1条 项目范围\n乙方按照附件《项目需求说明书》为甲方提供定制开发与技术服务。\n\n"
            "第2条 合同价款与支付\n本合同总金额为人民币[ ]元。合同生效后10日内支付30%预付款；上线试运行后支付30%；终验合格后支付30%；剩余10%作为质保金，于质保期届满后支付。\n\n"
            "第3条 交付与验收\n乙方应于[日期]前完成开发并提交验收申请。验收标准以附件《验收标准》列明的功能、性能及安全指标为准；甲方在收到验收申请后10个工作日内未提出书面异议的，视为验收合格。\n\n"
            "第4条 知识产权\n甲方享有定制开发成果的完整知识产权；乙方核心算法及背景知识产权仅授予甲方永久、不可撤销的使用许可。\n\n"
            "第5条 保密\n双方对合作中知悉的商业秘密承担保密义务，保密期限自合同终止或解除后持续3年；构成商业秘密的长期有效。\n\n"
            "第6条 违约责任\n乙方逾期交付的，每逾期一日按合同总额的万分之五支付违约金，累计不超过合同总额的100%。\n\n"
            "第7条 争议解决\n因本合同引起的争议，提交北京仲裁委员会仲裁。\n\n"
            "第8条 适用法律\n本合同适用中华人民共和国法律。"
        ),
    },
    {
        "id": "tpl_procurement", "name": "采购合同审查清单（供应商版）", "category": "采购",
        "description": "覆盖付款账期、全额预付、逾期利息等 10 项采购核心审查规则。",
        "clausesCount": 12, "usageCount": 64, "updatedAt": "2025-03-01",
        "tags": ["采购", "供应商", "标准条款 v2.4"],
        "content": (
            "采购合同\n\n"
            "甲方（买方）：星河科技有限公司\n乙方（卖方）：[供应商名称]\n\n"
            "第1条 标的与价款\n甲方向乙方采购[货物/服务]，合同总金额为人民币[ ]元。\n\n"
            "第2条 交付与验收\n乙方应于合同生效后15个工作日内交付。甲方在收到货物后10个工作日内完成验收；逾期未提出书面异议的，视为验收合格。\n\n"
            "第3条 付款\n甲方在收到乙方开具的合法有效发票后30日内支付货款。乙方不得要求验收前支付全部价款。\n\n"
            "第4条 违约责任\n乙方逾期交付的，每逾期一日按合同总额的万分之五支付违约金；违约金上限不低于合同总额的20%。\n\n"
            "第5条 适用法律\n本合同适用中华人民共和国法律，争议提交北京仲裁委员会仲裁。"
        ),
    },
    {
        "id": "tpl_lease", "name": "房屋租赁合同示范文本", "category": "租赁",
        "description": "适用于办公场地与厂房租赁，覆盖押金、租金递增、维修与提前解约。",
        "clausesCount": 18, "usageCount": 44, "updatedAt": "2025-02-18",
        "tags": ["租赁", "办公场地", "示范文本"],
        "content": (
            "房屋租赁合同\n\n"
            "出租方（甲方）：[出租方名称]\n承租方（乙方）：星河科技有限公司\n\n"
            "第1条 租赁物业\n甲方将位于[地址]的房屋出租给乙方用于办公，建筑面积为[ ]平方米。\n\n"
            "第2条 租赁期限\n租赁期限自[起始日期]至[结束日期]，共计[ ]年。\n\n"
            "第3条 租金与押金\n月租金为人民币[ ]元，押金为三个月租金。租赁期满后15日内，甲方在扣除书面确认的损失后无息退还押金。\n\n"
            "第4条 维修与使用\n主体结构及自然损坏由甲方负责维修，甲方应在接到通知后48小时内响应；因维修影响使用的，按比例减免租金。\n\n"
            "第5条 提前解约\n任何一方提前解除合同应提前30日书面通知，并支付相当于两个月租金的违约金。"
        ),
    },
    {
        "id": "tpl_nda", "name": "员工保密与竞业限制协议", "category": "劳动人事",
        "description": "适用于核心岗位员工入职与离职管理，含保密范围、竞业补偿与违约责任。",
        "clausesCount": 14, "usageCount": 39, "updatedAt": "2025-02-12",
        "tags": ["劳动人事", "保密", "竞业限制"],
        "content": (
            "员工保密与竞业限制协议\n\n"
            "甲方（公司）：星河科技有限公司\n乙方（员工）：[员工姓名]\n\n"
            "第1条 保密信息\n保密信息包括但不限于源代码、技术方案、客户名单、定价策略、财务数据及未公开的经营信息。\n\n"
            "第2条 保密义务\n乙方应对保密信息严格保密，不得向任何第三方披露或用于本职工作之外的目的。保密期限自本协议生效之日起至离职后长期有效。\n\n"
            "第3条 竞业限制\n乙方离职后24个月内，不得在与甲方有竞争关系的单位任职或自营同类业务。\n\n"
            "第4条 竞业限制补偿\n甲方按乙方离职前十二个月平均工资的30%按月支付竞业限制补偿，于每月10日前支付。\n\n"
            "第5条 违约责任\n乙方违反竞业限制约定的，应返还已收取的补偿并支付违约金；违约金不足以弥补甲方损失的，应赔偿差额。"
        ),
    },
    {
        "id": "tpl_marketing", "name": "市场推广合作框架协议", "category": "市场营销",
        "description": "覆盖推广效果考核、素材版权、线索数据归属与预付款管理。",
        "clausesCount": 16, "usageCount": 28, "updatedAt": "2025-01-20",
        "tags": ["市场营销", "推广", "框架协议"],
        "content": (
            "市场推广合作框架协议\n\n"
            "甲方：星河科技有限公司\n乙方：[推广服务商名称]\n\n"
            "第1条 服务内容\n乙方为甲方提供内容创意、渠道投放、活动执行等市场推广服务。\n\n"
            "第2条 推广效果考核\n以有效线索量、线索转化率及单条线索成本作为考核指标；未达到约定有效线索量的，甲方有权按比例扣减当期服务费。\n\n"
            "第3条 费用与支付\n年度服务费为人民币[ ]元，按季度结算。乙方开具合法有效发票后30日内，甲方支付当期服务费。\n\n"
            "第4条 知识产权与数据\n推广素材的完整著作权归甲方所有；推广活动产生的用户线索及相关数据归甲方所有，乙方仅作为受托处理方处理数据。\n\n"
            "第5条 保密\n双方对合作中知悉的商业秘密承担保密义务，保密期限为协议终止后3年。"
        ),
    },
    {
        "id": "tpl_dpa", "name": "数据处理与保密协议（DPA）", "category": "数据合规",
        "description": "适用于委托处理个人信息与业务数据的场景，覆盖泄露通知、跨境与转委托。",
        "clausesCount": 20, "usageCount": 21, "updatedAt": "2025-01-08",
        "tags": ["数据合规", "DPA", "个人信息保护"],
        "content": (
            "数据处理与保密协议（DPA）\n\n"
            "委托方（甲方）：星河科技有限公司\n受托方（乙方）：[受托方名称]\n\n"
            "第1条 处理目的与范围\n乙方仅按照甲方书面指示处理委托数据，不得超出约定目的使用或披露。\n\n"
            "第2条 安全措施\n乙方应采取加密、访问控制、日志审计等必要措施保障数据安全。\n\n"
            "第3条 数据泄露通知\n乙方发现或合理怀疑发生数据泄露事件的，应在24小时内书面通知甲方，并说明事件影响、涉及数据类别、补救措施及联系人。\n\n"
            "第4条 转委托与跨境\n未经甲方事先书面同意，乙方不得转委托或向境外提供数据；经同意转委托的，乙方与下级处理者承担连带责任。\n\n"
            "第5条 审计与终止\n甲方有权每年审计一次，并在发生数据安全事件时行使专项审计权。协议终止后30日内，乙方应返还或删除数据并出具书面删除证明。\n\n"
            "第6条 争议解决\n本协议适用中华人民共和国法律，争议提交北京仲裁委员会仲裁。"
        ),
    },
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "workspaceName": "星河科技",
    "plan": "法务部 · 企业版",
    "reviewStance": "balanced",
    "defaultPlaybook": "vendor-purchase-cn",
    "autoGenerateReport": True,
    "lowRiskDigest": True,
    "highRiskReview": True,
    "notifyEmail": True,
    "notifySms": False,
    "notifyInApp": True,
    "dataRetentionDays": 180,
    "strictEvidence": True,
    "language": "zh-CN",
}

__all__ = [
    "ANALYTICS",
    "CCL_DRR_SOURCE",
    "CONTRACTS",
    "DEFAULT_SETTINGS",
    "NOTIFICATIONS",
    "REPORTS",
    "RISK_DISTRIBUTION_BASE",
    "ROOT_DIR",
    "RULE_HIT_COUNTS",
    "SAMPLE_CONTRACT_PATH",
    "SEED_CONTRACTS_DIR",
    "SEED_VERSION",
    "TASKS",
    "TEMPLATES",
    "TREND",
    "USER",
    "WORKSPACE",
    "read_sample_contract",
    "read_seed_contract_raw",
]
