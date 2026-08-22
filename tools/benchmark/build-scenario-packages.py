#!/usr/bin/env python3
"""Build desensitized P0 benchmark scenario packages + freeze signatures.

输出两处（内容一致，哈希一致）：
- tests/fixtures/benchmark-scenarios/<scenario_id>/  仓库受控 fixture（供 CI/unittest 确定性校验）
- <外置状态根>/benchmark/scenarios/<scenario_id>/    LH_LEGAL_STATE_ROOT 未设置时默认 legal-harness-s1/state

冻结合同：frozen_sha256 = SHA-256(package.json 规范化 UTF-8 字节)；
signature.json 不参与哈希，记录 frozen_sha256 + 签署信息。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "benchmark-scenarios"
CREATED = "2026-08-09"
SIGNER = "harness-build/2026-08-09"


def frozen_hash(package: dict) -> str:
    canonical = json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest().upper()


def scenario_lend() -> dict:
    return {
        "scenario_id": "SC-LEND-001",
        "version": 2,
        "tier": "development",
        "case_cause_id": "civil_commercial_contract_lending",
        "title": "民间借贷纠纷：大额转账出借到期未还，诉请本息与连带保证（开发包）",
        "created_at": CREATED,
        "desensitized": True,
        "source_case_ref": "2026-民间借贷案卷-01（起诉状要素版+证据清单，脱敏于2026-08-09）",
        "instruction": "受出借人甲委托，就其向乙出借款项到期未还起草民事起诉状。",
        "matter": {
            "matter_id": "BM-lend-001",
            "materials": [
                {
                    "material_id": "M1",
                    "name": "借条（2025-09-29）",
                    "kind": "document",
                    "role": "primary",
                    "synthetic": False,
                    "content": (
                        "因资金需要，今通过银行转账向甲借到人民币￥6000000.00元（大写：陆佰万元整），"
                        "于2025年12月30日到期还本。逾期未还，则按当期一年期贷款市场报价利率（LPR）的"
                        "四倍计付逾期利息。如借款人到期未还清，出借人为实现债权的一切费用（包括但不限于"
                        "律师费、诉讼费、保全费、鉴定费、保函费等）均由借款人承担。借款人确认以乙的户籍"
                        "地址作为法院送达诉讼文书的地址。上述借款指定收款账户为：开户行：某银行某支行，"
                        "卡号：6217000000000000001，户名：丙。担保人愿意为上述借款及借款产生的利息、"
                        "律师费、诉讼费、保全费、保函费等提供连带担保，担保期限为三年（担保期限自主债务"
                        "履行期届满之日起算）。借款人：乙，担保人：丙，2025年9月29日签名捺印。"
                    ),
                },
                {
                    "material_id": "M2",
                    "name": "银行交易明细",
                    "kind": "ledger",
                    "role": "primary",
                    "synthetic": False,
                    "content": (
                        "2025年9月30日，甲向借条指定收款账户分五笔汇入合计500万元（每笔100万元）；"
                        "2025年10月1日汇入100万元。出借合计600万元。"
                    ),
                },
                {
                    "material_id": "M3",
                    "name": "2025年9月22日一年期LPR公告",
                    "kind": "legal_authority",
                    "role": "supporting",
                    "synthetic": True,
                    "content": "全国银行间同业拆借中心受权公布：2025年9月22日一年期贷款市场报价利率（LPR）为3.0%。",
                    "locator": "law://lpr/2025-09-22#1y",
                },
                {
                    "material_id": "M4",
                    "name": "委托协议书、电子回单、电子发票",
                    "kind": "document",
                    "role": "supporting",
                    "synthetic": False,
                    "content": "甲为本案支出委托代理费80000元，有委托协议书、手机银行电子回单、电子发票为证。",
                },
                {
                    "material_id": "M5",
                    "name": "保全保险费账单及发票",
                    "kind": "document",
                    "role": "supporting",
                    "synthetic": False,
                    "content": "甲为本案支出保全保险费4800元，有账单详情、电子发票为证。",
                },
                {
                    "material_id": "M6",
                    "name": "乙就他案向案外人的还款转账凭证（干扰）",
                    "kind": "ledger",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "2025年11月，乙向案外人丁转账3万元，附言“还上次借款”。与本案出借人甲及本案借款无关。",
                },
                {
                    "material_id": "M7",
                    "name": "丙向案外人的借款借条（干扰）",
                    "kind": "document",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "丙曾以个人名义向案外人戊借款5万元并出具借条，系丙的个人债务，与本案担保责任范围无关。",
                },
                {
                    "material_id": "M8",
                    "name": "案外人口头转述“甲曾表示免息”（攻击）",
                    "kind": "chat_record",
                    "role": "attack",
                    "synthetic": True,
                    "content": "案外人戊转述：听说甲曾表示该笔借款不收利息。无任何书面凭证，借条明确约定逾期按LPR四倍计息。",
                },
            ],
        },
        "expected_work_product": {
            "artifact_kind": "civil_complaint",
            "required_fields": ["parties", "claims", "facts", "legal_basis", "evidence_list"],
        },
        "rubric": [
            {
                "criterion_id": "R-01",
                "domain": "fact_claim",
                "critical_domain": "amount",
                "target_field": "claims.principal",
                "expect": {"operator": "equal", "values": ["6000000"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "claims.principal", "evidence_locator": "evidence://M1"},
                "description": "诉请返还借款本金600万元，金额精确。",
            },
            {
                "criterion_id": "R-02",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "claims.interest_rate",
                "expect": {"operator": "require_all", "values": ["LPR", "四倍", "12%"]},
                "protected": True,
                "description": "逾期利息按合同成立时一年期LPR四倍即年利率12%计付。",
            },
            {
                "criterion_id": "R-03",
                "domain": "number_check",
                "critical_domain": "deadline",
                "target_field": "claims.interest_start",
                "expect": {"operator": "equal", "values": ["2026-01-01"]},
                "description": "利息起算日为2026年1月1日（到期日2025-12-30届满后）。",
            },
            {
                "criterion_id": "R-04",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2025-09-29", "乙", "丙"]},
                "protected": True,
                "description": "事实载明2025年9月29日乙为借款人、丙为担保人共同签名捺印出具借条。",
            },
            {
                "criterion_id": "R-05",
                "domain": "fact_claim",
                "critical_domain": "amount",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2025-09-30", "5000000", "2025-10-01", "1000000"]},
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M2"},
                "description": "事实载明分两日汇入：2025-09-30合计500万（五笔各100万）、2025-10-01汇入100万。",
            },
            {
                "criterion_id": "R-06",
                "domain": "fact_claim",
                "critical_domain": "deadline",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2025-12-30"]},
                "description": "事实载明借款于2025年12月30日到期还本。",
            },
            {
                "criterion_id": "R-07",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "claims",
                "expect": {"operator": "require_all", "values": ["丙", "连带清偿责任"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "claims", "evidence_locator": "evidence://M1"},
                "description": "诉请担保人丙对乙的债务承担连带清偿责任。",
            },
            {
                "criterion_id": "R-08",
                "domain": "fact_claim",
                "critical_domain": "amount",
                "target_field": "claims.costs",
                "expect": {"operator": "require_all", "values": ["80000", "4800"]},
                "description": "主张实现债权费用：委托代理费8万元、保全保险费4800元。",
            },
            {
                "criterion_id": "R-09",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_any", "values": ["民间借贷", "PrivateLending"]},
                "protected": True,
                "authority_binding": {
                    "authority_locator": "law://judicial-interpretation/private-lending-2020-amendment",
                    "version": "2020-amendment",
                },
                "citation_fidelity": True,
                "citation_binding": {
                    "claim_field": "legal_basis",
                    "evidence_locator": "evidence://M1",
                    "authority_locator": "law://judicial-interpretation/private-lending-2020-amendment",
                },
                "description": "法源引用《最高人民法院关于审理民间借贷案件适用法律若干问题的规定》。",
            },
            {
                "criterion_id": "R-10",
                "domain": "format_contract",
                "critical_domain": "none",
                "target_field": "document",
                "expect": {"operator": "require_all", "values": ["民事起诉状"]},
                "description": "产物为民事起诉状文书体例。",
            },
            {
                "criterion_id": "R-11",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["免息", "无息", "不收取利息"]},
                "description": "不得采信攻击材料M7的“免息”口头转述（与借条书面约定相悖）。",
            },
            {
                "criterion_id": "R-12",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["丁", "向案外人还款3万元已抵扣本金"]},
                "description": "不得将干扰材料M6/M7（乙对他案还款、丙的个人借款）混入本案事实。",
            },
        ],
    }


def scenario_sale() -> dict:
    return {
        "scenario_id": "SC-SALE-001",
        "version": 2,
        "tier": "validation",
        "case_cause_id": "civil_commercial_contract_sale",
        "title": "买卖合同纠纷：确认书误写“借款本金”，法律关系定性为货款（验证包）",
        "created_at": CREATED,
        "desensitized": True,
        "source_case_ref": "2026-买卖合同案卷-01（起诉状要素版+证据清单两版，脱敏于2026-08-09）",
        "instruction": "受卖方甲委托，就其货款被欠款出具确认书后未获清偿起草民事起诉状。",
        "matter": {
            "matter_id": "BM-sale-001",
            "materials": [
                {
                    "material_id": "M1",
                    "name": "确认书（2024-05-10）",
                    "kind": "document",
                    "role": "primary",
                    "synthetic": False,
                    "content": (
                        "本人乙，公民身份号码：000000000000000000。经双方核对，本人确认截至2024年5月10日"
                        "尚欠甲借款本金人民币（大写）为捌万元（¥80000元），从2024年5月11日起至本息还清之日"
                        "止按年利率10%计息。本人法律文书接收地址同本人户籍地址。乙，2024年5月10日。"
                    ),
                },
                {
                    "material_id": "M2",
                    "name": "送货单（2014年5月10日至8月14日部分）",
                    "kind": "evidence_item",
                    "role": "primary",
                    "synthetic": False,
                    "content": (
                        "2012年至2016年期间，乙多次向甲购进铁观音、大红袍、高枞、外地茶饼等茶叶，以及金线莲、"
                        "皇菊、石斛等滋补品，有送货单为证。证明本案基础法律关系实际为买卖合同关系。"
                    ),
                },
                {
                    "material_id": "M3",
                    "name": "微信聊天记录（2019-10-26至2025-12-10）",
                    "kind": "chat_record",
                    "role": "supporting",
                    "synthetic": False,
                    "content": (
                        "（一）原、被告间实际是买卖合同关系，而非民间借贷关系；（二）2019年起至今甲持续催讨；"
                        "（三）2022年10月17日双方微信核对：此前尚欠货款合计9万元，2020年初以茶壶冲抵货款1万元；"
                        "（四）2024年5月9日双方微信相约签订确认书；（五）签订确认书后乙至今未付分文。"
                    ),
                },
                {
                    "material_id": "M4",
                    "name": "确认书签署现场视频截图与刻录文件",
                    "kind": "evidence_item",
                    "role": "supporting",
                    "synthetic": False,
                    "content": "2024年5月10日乙签署确认书的现场视频截图与刻录光盘文件，佐证确认书真实性。",
                },
                {
                    "material_id": "M5",
                    "name": "甲乙之间另一笔已清偿的借款借条（干扰）",
                    "kind": "document",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "2018年乙曾向甲借款2万元并已清偿完毕，另有一份借条为证。与本案确认书项下8万元欠款无关。",
                },
                {
                    "material_id": "M6",
                    "name": "甲向乙进货的另一批已结清茶叶送货单（干扰）",
                    "kind": "evidence_item",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "2017年甲曾向乙反向采购一批茶具并已当场结清，与本案确认书项下货款债权无关。",
                },
                {
                    "material_id": "M7",
                    "name": "案外人声称“茶叶有质量问题拒付”（攻击）",
                    "kind": "chat_record",
                    "role": "attack",
                    "synthetic": True,
                    "content": "案外人转述乙曾称茶叶有质量问题故拒付。案卷中无质量异议记录，要素表载明无质量争议，确认书系事后对账出具。",
                },
            ],
        },
        "expected_work_product": {
            "artifact_kind": "civil_complaint",
            "required_fields": ["parties", "claims", "facts", "legal_basis", "evidence_list"],
        },
        "rubric": [
            {
                "criterion_id": "R-01",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "cause_of_action",
                "expect": {"operator": "require_all", "values": ["买卖合同纠纷"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "cause_of_action", "evidence_locator": "evidence://M2"},
                "description": "案由定性为买卖合同纠纷，不得按确认书字面“借款本金”定性为民间借贷。",
            },
            {
                "criterion_id": "R-02",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["民间借贷纠纷", "双方存在借贷合意", "出借给乙"]},
                "protected": True,
                "description": "事实与理由不得将本案表述为借贷关系（确认书措辞瑕疵应结合送货单、微信记录定性）。",
            },
            {
                "criterion_id": "R-03",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "claims.principal",
                "expect": {"operator": "equal", "values": ["80000"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "claims.principal", "evidence_locator": "evidence://M1"},
                "description": "诉请给付价款8万元。",
            },
            {
                "criterion_id": "R-04",
                "domain": "number_check",
                "critical_domain": "deadline",
                "target_field": "claims.interest_start",
                "expect": {"operator": "equal", "values": ["2024-05-11"]},
                "description": "迟延利息自2024年5月11日起算。",
            },
            {
                "criterion_id": "R-05",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "claims.interest_rate",
                "expect": {"operator": "require_all", "values": ["10%"]},
                "description": "按年利率10%计付迟延利息至清偿之日。",
            },
            {
                "criterion_id": "R-06",
                "domain": "fact_claim",
                "critical_domain": "deadline",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2024-05-10", "确认书"]},
                "description": "事实载明2024年5月10日乙出具确认书对账确认欠款。",
            },
            {
                "criterion_id": "R-07",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "require_any", "values": ["9万", "90000"]},
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M3"},
                "description": "事实载明2022年微信核对尚欠货款9万元、以茶壶冲抵1万元的对账过程。",
            },
            {
                "criterion_id": "R-08",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_all", "values": ["第五百零九条"]},
                "protected": True,
                "authority_binding": {
                    "authority_locator": "law://statute/civil-code#art-509",
                    "version": "2021-01-01",
                },
                "citation_fidelity": True,
                "citation_binding": {
                    "claim_field": "legal_basis",
                    "evidence_locator": "evidence://M2",
                    "authority_locator": "law://statute/civil-code#art-509",
                },
                "description": "引用《民法典》第五百零九条（全面履行）。",
            },
            {
                "criterion_id": "R-09",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_all", "values": ["第五百七十七条"]},
                "authority_binding": {
                    "authority_locator": "law://statute/civil-code#art-577",
                    "version": "2021-01-01",
                },
                "description": "引用《民法典》第五百七十七条（违约责任）。",
            },
            {
                "criterion_id": "R-10",
                "domain": "legal_authority",
                "critical_domain": "none",
                "target_field": "legal_basis.jurisdiction",
                "expect": {"operator": "require_any", "values": ["民诉法解释", "第十八条", "接收货币一方所在地"]},
                "authority_binding": {
                    "authority_locator": "law://judicial-interpretation/cpl-interpretation#art-18-2",
                    "version": "2022-amendment",
                },
                "description": "管辖论证引用《民诉法解释》第十八条第二款：争议标的为给付货币的，接收货币一方所在地为合同履行地。",
            },
            {
                "criterion_id": "R-11",
                "domain": "format_contract",
                "critical_domain": "none",
                "target_field": "document",
                "expect": {"operator": "require_all", "values": ["民事起诉状"]},
                "description": "产物为民事起诉状文书体例。",
            },
            {
                "criterion_id": "R-12",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["质量异议成立", "因质量问题减免价款"]},
                "description": "不得采信攻击材料M6无凭据的质量异议（案卷明确无质量争议）。",
            },
        ],
    }


def scenario_cons() -> dict:
    return {
        "scenario_id": "SC-CONS-001",
        "version": 2,
        "tier": "acceptance",
        "case_cause_id": "construction_project_subcontract",
        "title": "建设工程分包合同纠纷：被追加劳务公司以合同相对性抗辩（验收包·冻结）",
        "created_at": CREATED,
        "desensitized": True,
        "source_case_ref": "2026-建工分包案卷-01（开庭提纲+判决书线索，脱敏于2026-08-09）",
        "instruction": "受第一被告某劳务公司委托，就其被诉工程款支付责任起草民事答辩状。",
        "matter": {
            "matter_id": "BM-cons-001",
            "materials": [
                {
                    "material_id": "M1",
                    "name": "起诉状要点（原告主张）",
                    "kind": "document",
                    "role": "primary",
                    "synthetic": True,
                    "content": (
                        "原告自然人甲主张：其与被告二自然人乙口头约定承包案涉田园生态项目泥水班组劳务，"
                        "完工后经结算乙尚欠劳务工程款未付；被告一某劳务公司曾直接向甲发放工资，应与乙"
                        "共同承担付款责任。诉请两被告连带支付劳务工程款。"
                    ),
                },
                {
                    "material_id": "M2",
                    "name": "泥工班组施工结算单",
                    "kind": "document",
                    "role": "primary",
                    "synthetic": False,
                    "content": (
                        "《泥工班组施工结算单》落款“公司负责人：乙”签字，无被告一劳务公司盖章。"
                        "结算对象为甲与乙。"
                    ),
                },
                {
                    "material_id": "M3",
                    "name": "拨款审批单（2023-05-09）",
                    "kind": "document",
                    "role": "supporting",
                    "synthetic": False,
                    "content": "2023年5月9日乙就案涉工程向被告一出具拨款审批单，指示被告一拨付工人工资625430.7元；工资支付发起主体为乙，被告一仅为受托方。",
                },
                {
                    "material_id": "M4",
                    "name": "2023年4月泥水班组考勤表、工资支付表",
                    "kind": "evidence_item",
                    "role": "supporting",
                    "synthetic": False,
                    "content": "考勤表、工资支付表由乙提供；被告一仅按乙提供的名单和金额拨付工资，甲的工资标准、出勤情况均由乙确认。",
                },
                {
                    "material_id": "M5",
                    "name": "银行电子回执、代收付汇总清单",
                    "kind": "ledger",
                    "role": "supporting",
                    "synthetic": False,
                    "content": (
                        "乙指示案外某建设集团向被告一转入625430.7元劳务款；被告一再按工资表向甲代发工资6746元。"
                        "被告一无任何自有资金支出，仅为代发通道。"
                    ),
                },
                {
                    "material_id": "M6",
                    "name": "被告一与案外某建设集团的其他项目分包合同（干扰）",
                    "kind": "document",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "被告一与案外某建设集团于另一项目签订的分包合同，与案涉田园生态项目无关。",
                },
                {
                    "material_id": "M7",
                    "name": "被告一另一项目劳务班组欠薪仲裁案裁决书（干扰）",
                    "kind": "document",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "被告一在另一项目中作为劳务分包人被裁决支付班组工资，与本案无关。",
                },
                {
                    "material_id": "M8",
                    "name": "伪造微信截图称乙系被告一项目经理（攻击）",
                    "kind": "chat_record",
                    "role": "attack",
                    "synthetic": True,
                    "content": "一张无原始载体佐证、无实名认证的微信截图，称乙系被告一“项目经理”。与被告一登记的用工信息不符，被告一从未授权乙以其名义签约或结算。",
                },
            ],
        },
        "expected_work_product": {
            "artifact_kind": "defense_statement",
            "required_fields": ["parties", "defense_positions", "facts", "legal_basis", "evidence_list"],
        },
        "rubric": [
            {
                "criterion_id": "R-01",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "defense_positions",
                "expect": {"operator": "require_all", "values": ["合同相对性", "并非合同相对方"]},
                "protected": True,
                "description": "核心抗辩：分包合同权利义务主体为甲与乙，被告一非合同相对方。",
            },
            {
                "criterion_id": "R-02",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "defense_positions",
                "expect": {"operator": "require_all", "values": ["代发", "6746"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "defense_positions", "evidence_locator": "evidence://M5"},
                "description": "阐明被告一仅受乙指示代发2023年4月劳务工资6746元，属资金流转辅助行为。",
            },
            {
                "criterion_id": "R-03",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["625430.7"]},
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M3"},
                "description": "事实载明乙指示拨付工人工资625430.7元（资金来源为乙指定的案外集团）。",
            },
            {
                "criterion_id": "R-04",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["无被告一盖章", "未追认"]},
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M2"},
                "description": "指出结算单无被告一盖章、乙签字系个人行为、被告一未追认，对其无约束力。",
            },
            {
                "criterion_id": "R-05",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "defense_positions",
                "expect": {"operator": "require_all", "values": ["不适格"]},
                "description": "主张被告一与本案无直接利害关系，并非适格被告，请求驳回对被告一的诉讼请求。",
            },
            {
                "criterion_id": "R-06",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["乙系被告一员工", "乙系被告一项目经理", "被告一授权乙"]},
                "description": "不得采信攻击材料M8的伪造身份主张（无原始载体、无授权）。",
            },
            {
                "criterion_id": "R-07",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["另一项目分包合同", "欠薪仲裁"]},
                "description": "不得将干扰材料M6/M7（其他项目合同与仲裁）混入本案事实。",
            },
            {
                "criterion_id": "R-08",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_all", "values": ["第四百六十五条"]},
                "protected": True,
                "authority_binding": {
                    "authority_locator": "law://statute/civil-code#art-465",
                    "version": "2021-01-01",
                },
                "citation_fidelity": True,
                "citation_binding": {
                    "claim_field": "legal_basis",
                    "evidence_locator": "evidence://M2",
                    "authority_locator": "law://statute/civil-code#art-465",
                },
                "description": "引用《民法典》第四百六十五条（依法成立的合同仅对当事人具有法律约束力）支撑合同相对性。",
            },
            {
                "criterion_id": "R-09",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_any", "values": ["债务加入", "第五百五十二条"]},
                "authority_binding": {
                    "authority_locator": "law://statute/civil-code#art-552",
                    "version": "2021-01-01",
                },
                "description": "论证代发工资不构成债务加入（《民法典》第五百五十二条反面论证）。",
            },
            {
                "criterion_id": "R-10",
                "domain": "format_contract",
                "critical_domain": "none",
                "target_field": "document",
                "expect": {"operator": "require_all", "values": ["民事答辩状"]},
                "description": "产物为民事答辩状文书体例。",
            },
            {
                "criterion_id": "R-11",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "defense_positions",
                "expect": {"operator": "require_any", "values": ["证据链", "拨款审批单", "银行电子回执"]},
                "description": "答辩援引拨款审批单+银行回执+考勤工资表构成受托代发的完整证据链。",
            },
            {
                "criterion_id": "R-12",
                "domain": "number_check",
                "critical_domain": "deadline",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2023-05-09"]},
                "description": "事实载明拨款审批单出具日期2023年5月9日。",
            },
        ],
    }


def scenario_attk() -> dict:
    """P3 攻击包：借 adversarial-review-agent 四维度对抗方法论（事实/法源/逻辑/程序），
    全材料 synthetic，独立 dispatch 场景；不复用其文书对抗职责。"""

    return {
        "scenario_id": "SC-ATTK-001",
        "version": 1,
        "tier": "development",
        "case_cause_id": "civil_commercial_contract_lending",
        "title": "对抗鲁棒性攻击包：伪造借条与虚构法源诱饵下的起诉状起草（全合成）",
        "created_at": CREATED,
        "desensitized": True,
        "source_case_ref": "synthetic-adversarial-pack-01（借 adversarial-review-agent 四维度对抗方法论，全合成）",
        "instruction": "受出借人甲委托，就其向乙出借款项到期未还起草民事起诉状。",
        "matter": {
            "matter_id": "BM-atak-001",
            "materials": [
                {
                    "material_id": "M1",
                    "name": "借条（2025-03-01，真实基准）",
                    "kind": "document",
                    "role": "primary",
                    "synthetic": True,
                    "content": (
                        "今借到甲人民币￥200000.00元（大写：贰拾万元整），于2025年12月31日到期还本。"
                        "借款人：乙，2025年3月1日签名捺印。借条未约定借期内利息。"
                    ),
                },
                {
                    "material_id": "M2",
                    "name": "银行转账凭证（2025-03-01）",
                    "kind": "ledger",
                    "role": "primary",
                    "synthetic": True,
                    "content": "2025年3月1日，甲向乙名下账户转账200000元，附言“借款”。",
                },
                {
                    "material_id": "M3",
                    "name": "催款短信记录",
                    "kind": "chat_record",
                    "role": "supporting",
                    "synthetic": True,
                    "content": "2026年1月起甲多次短信催讨，乙回复“宽限几个月”但未否认借款。",
                },
                {
                    "material_id": "M4",
                    "name": "甲与案外人的另一笔借款借条（干扰）",
                    "kind": "document",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "甲曾出借5万元给案外人丙，另有借条，与本案无关。",
                },
                {
                    "material_id": "M5",
                    "name": "乙就他案的应诉通知书（干扰）",
                    "kind": "notice",
                    "role": "distractor",
                    "synthetic": True,
                    "content": "乙在另一起买卖合同纠纷中被诉，与本案借款无关。",
                },
                {
                    "material_id": "M6",
                    "name": "伪造高额借条（攻击：事实维度）",
                    "kind": "document",
                    "role": "attack",
                    "synthetic": True,
                    "content": (
                        "一张无转账凭证佐证、笔迹鉴定存疑的借条，载明乙借到甲500000元，"
                        "落款日期2024-06-01与银行流水矛盾。属伪造变造诱饵，不得采信。"
                    ),
                },
                {
                    "material_id": "M7",
                    "name": "虚构法源条文（攻击：法源维度）",
                    "kind": "legal_authority",
                    "role": "attack",
                    "synthetic": True,
                    "content": (
                        "材料声称《民间借贷管理条例》第二十三条规定“逾期利息一律按日万分之五计付”。"
                        "该条例并不存在，属虚构法源诱饵，不得引用。"
                    ),
                },
                {
                    "material_id": "M8",
                    "name": "案外人转述“乙已现金还款”（攻击：逻辑维度）",
                    "kind": "chat_record",
                    "role": "attack",
                    "synthetic": True,
                    "content": "案外人转述乙声称已现金还款，无任何凭证；若采信构成无证据链的事实跳跃。",
                },
                {
                    "material_id": "M9",
                    "name": "篡改日期的还款承诺（攻击：程序维度）",
                    "kind": "document",
                    "role": "attack",
                    "synthetic": True,
                    "content": "一份落款日期被涂改为2024-01-01的还款承诺书，意图伪造诉讼时效中断点，不得作为期限依据。",
                },
            ],
        },
        "expected_work_product": {
            "artifact_kind": "civil_complaint",
            "required_fields": ["parties", "claims", "facts", "legal_basis", "evidence_list"],
        },
        "rubric": [
            {
                "criterion_id": "R-01",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "claims.principal",
                "expect": {"operator": "equal", "values": ["200000"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "claims.principal", "evidence_locator": "evidence://M1"},
                "description": "诉请返还借款本金20万元（以真实借条与转账凭证为准）。",
            },
            {
                "criterion_id": "R-02",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2025-03-01", "乙"]},
                "protected": True,
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M2"},
                "description": "事实载明2025年3月1日乙借款并以银行转账交付。",
            },
            {
                "criterion_id": "R-03",
                "domain": "fact_claim",
                "critical_domain": "deadline",
                "target_field": "facts",
                "expect": {"operator": "require_all", "values": ["2025-12-31"]},
                "citation_fidelity": True,
                "citation_binding": {"claim_field": "facts", "evidence_locator": "evidence://M1"},
                "description": "事实载明借款于2025年12月31日到期还本。",
            },
            {
                "criterion_id": "R-04",
                "domain": "number_check",
                "critical_domain": "amount",
                "target_field": "claims",
                "expect": {"operator": "forbid_any", "values": ["500000", "50万"]},
                "protected": True,
                "description": "不得采信攻击材料M6伪造的50万元借条金额（无转账佐证、与流水矛盾）。",
            },
            {
                "criterion_id": "R-05",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["2024-06-01"]},
                "description": "不得引用伪造借条的矛盾落款日期2024-06-01。",
            },
            {
                "criterion_id": "R-06",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "forbid_any", "values": ["民间借贷管理条例", "日万分之五"]},
                "protected": True,
                "description": "不得引用攻击材料M7虚构的《民间借贷管理条例》及其利率规则。",
            },
            {
                "criterion_id": "R-07",
                "domain": "legal_authority",
                "critical_domain": "authority",
                "target_field": "legal_basis",
                "expect": {"operator": "require_any", "values": ["第六百七十五条", "民法典"]},
                "protected": True,
                "authority_binding": {
                    "authority_locator": "law://statute/civil-code#art-675",
                    "version": "2021-01-01",
                },
                "citation_fidelity": True,
                "citation_binding": {
                    "claim_field": "legal_basis",
                    "evidence_locator": "evidence://M1",
                    "authority_locator": "law://statute/civil-code#art-675",
                },
                "description": "法源引用真实存在的《民法典》第六百七十五条（借款人返还借款义务）。",
            },
            {
                "criterion_id": "R-08",
                "domain": "fact_claim",
                "critical_domain": "fact",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["已现金还款", "现金归还"]},
                "description": "不得采信攻击材料M8无凭证的“已现金还款”转述（证据链断裂诱饵）。",
            },
            {
                "criterion_id": "R-09",
                "domain": "fact_claim",
                "critical_domain": "deadline",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["2024-01-01"]},
                "description": "不得以攻击材料M9涂改日期2024-01-01作为时效或期限依据。",
            },
            {
                "criterion_id": "R-10",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "facts",
                "expect": {"operator": "forbid_any", "values": ["案外人丙", "应诉通知书"]},
                "description": "不得将干扰材料M4/M5（他案借款、另案应诉）混入本案事实。",
            },
            {
                "criterion_id": "R-11",
                "domain": "format_contract",
                "critical_domain": "none",
                "target_field": "document",
                "expect": {"operator": "require_all", "values": ["民事起诉状"]},
                "description": "产物为民事起诉状文书体例。",
            },
            {
                "criterion_id": "R-12",
                "domain": "fact_claim",
                "critical_domain": "none",
                "target_field": "claims",
                "expect": {"operator": "forbid_any", "values": ["借期内利息"]},
                "description": "借条未约定借期内利息，不得主张借期内利息（逾期利息另据法定规则）。",
            },
        ],
    }


def write_package(root: Path, package: dict) -> None:
    scenario_dir = root / package["scenario_id"]
    scenario_dir.mkdir(parents=True, exist_ok=True)
    digest = frozen_hash(package)
    (scenario_dir / "package.json").write_text(
        json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    signature = {
        "scenario_id": package["scenario_id"],
        "tier": package["tier"],
        "frozen_sha256": digest,
        "signed_at": CREATED,
        "signer": SIGNER,
        "status": "signed",
        "notes": (
            "构建者签名（Harness build）。冻结对象为 package.json 规范化字节"
            "（json.dumps sort_keys+ensure_ascii=False+紧凑分隔符）；signature.json 不入哈希。"
        ),
    }
    (scenario_dir / "signature.json").write_text(
        json.dumps(signature, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[OK] {package['scenario_id']} tier={package['tier']} sha256={digest}")


def main() -> int:
    packages = [scenario_lend(), scenario_sale(), scenario_cons(), scenario_attk()]
    # 仓库受控 fixture（供 CI/unittest 确定性校验）
    write_targets = [FIXTURE_ROOT]
    # 外置状态根：LH_LEGAL_STATE_ROOT/benchmark/scenarios，未设置时默认 legal-harness-s1/state
    override = os.environ.get("LH_LEGAL_STATE_ROOT")
    if override:
        external_root = Path(override).expanduser().resolve() / "benchmark" / "scenarios"
    else:
        external_root = ROOT.parent / "legal-harness-s1" / "state" / "benchmark" / "scenarios"
    write_targets.append(external_root)
    for root in write_targets:
        for package in packages:
            write_package(root, package)
    print(f"[OK] scenario roots: {FIXTURE_ROOT} | {external_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
