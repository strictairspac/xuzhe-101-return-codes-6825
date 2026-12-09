PROFILE = {
    "title": "栈羽售后·渠道退货原因改写",
    "summary": "栈羽家居的四名售后值班员从网店、电话和柜台收到措辞不一的退货描述。值班员要先判渠道术语，再按是否已拆封和可见损伤分流仓库质检，避免把原因相近但处理方式不同的退货统一登记。",
    "direction": "查询改写、作用域与词典版本生效",
    "object": "家居售后退货原因短句、渠道词条与签发词典",
    "outcome": "带具体短语出处、包装追问和仓库去向的正式退货原因代码",
    "workflow": ["售后接入当天的网店和电话工单。", "查询柜台术语并核对改写范围。", "包装状态不清时向客户补问。",
                 "取样复核新词条的含义和原代码。", "发布负责人签发版本。", "仓库按最新路由接收包裹。"],
}
RECORDS = [
    {"id": "RT-BREAK", "label": "运输破裂", "terms": ["运输破裂", "破裂", "断裂", "箱角碎"], "route": "damage-inspection", "sealed": None},
    {"id": "RT-OPEN", "label": "开封后不适用", "terms": ["不合适", "尺寸偏差"], "route": "open-box-review", "sealed": False},
    {"id": "RT-SEALED", "label": "未拆封退回", "terms": ["不合适", "尺寸偏差"], "route": "sealed-restock", "sealed": True},
    {"id": "RT-WRONG", "label": "发错型号", "terms": ["发错型号", "寄错"], "route": "outbound-audit", "sealed": None},
    {"id": "RT-SURPLUS", "label": "重复下单", "terms": ["买多", "重复下单"], "route": "order-adjustment", "sealed": None},
]
POLICY = {"edition": 1, "channels": ["web", "phone", "counter"], "rules": [
    {"from": "裂角", "to": "箱角碎", "channel": "web"},
    {"from": "码不对", "to": "不合适", "channel": "phone"},
    {"from": "错款", "to": "发错型号", "channel": "*"},
], "negators": ["没有", "并非", "不是"]}
OTHER_POLICY = {**POLICY, "edition": 2, "rules": [*POLICY["rules"], {"from": "爆边", "to": "箱角碎", "channel": "counter"}]}
DEMOS = [
    ({"text": "外箱裂角", "channel": "web"}, "RT-BREAK"),
    ({"text": "码不对", "channel": "phone", "sealed": True}, "RT-SEALED"),
    ({"text": "码不对", "channel": "phone"}, None),
    ({"text": "没有破裂，寄错", "channel": "counter"}, "RT-WRONG"),
    ({"text": "未知描述", "channel": "web"}, None),
]
COMMANDS = {"preview_terms": "校验拟发词条而不改动线上版本。", "activate_term": "签发单条渠道词义并上调词典版号。",
            "retire_term": "撤回渠道词义，未涉及短语的解释继续执行。"}
PUBLISHER_COMMANDS = {"activate_term", "retire_term"}
