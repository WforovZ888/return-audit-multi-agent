# 退货质检与售后裁决 · 多智能体协同系统（CASE 02）

> 《开源创新思维》（课程序号 `12428`）· 第 8 组综合智能体系统  
> **组长**：王嘉铭（`f25011136` / `WforovZ888`）｜ **成员**：余鹏飞（`f25011143` / `PoisonSpell`）  
> **编排模式**：生成—验证（Generator-Verifier）｜ **难度**：`★★★`

**课程模拟数据声明**：本仓库中的订单、照片编号、聊天记录与退货政策规则表均为《开源创新思维》课程教学仿真数据，不含真实交易或用户隐私信息；真实退款接口对所有 Agent 完全不可见，系统仅生成建议草稿并强制人工终审确认。

---

## 一、项目简介与核心痛点

面向电商售后退货场景的“人为损坏误退款 / 真质量问题久拖不决”痛点，本项目严格按 **CASE 02** 规范构建了 **编排底座 + 4 个独立子 Agent + 7 个自研 Skill** 的生成—验证多智能体系统：

1. **三层防带偏隔离**：`Agent 2（裁决出稿）` 与 `Agent 3（规则复核）` 权限严格隔离，编排底座在移交复核前强制剥离出稿方 `reasoning`，复核工具包入口硬断言防透传且绝不修改原稿。
2. **复核规则实现独立**：Agent 3 不再复用出稿模块的规则函数，改用 `skills/reviewer_rules.py` 的异构条件表独立重算；两侧只共享「证据包 + 时效结论」事实层，共享/独立边界见 [`docs/05`](./docs/05-复核独立性与图片质检输入边界.md)，并由差分测试锁定两侧结论一致。
3. **购买日口径与版本管理**：`Agent 4（条款与时效）` 严格按 **`purchase_date`（购买日期）** 匹配 `v2025.01` / `v2026.06` 政策版本与退货窗口，杜绝按申请日误算；跨版本冲突标「按哪一版待确认」。
4. **治理红线与双轨审计**：系统只输出 `建议同意 / 建议拒绝 / 建议补件 / 转人工终审`，任何不一致自动打回升级人工仲裁；所有照片编号、政策版本、出稿结论、复核意见与人工终审决定均双轨写入 `logs/audit_trail.jsonl`。
5. **质检输入边界显式化**：图片质检目前只基于照片元数据初检标签（`qc_input_basis=photo_metadata_text`、`vision_verified=false`），未接入真实视觉识别；出稿若声称「视觉识别/图像识别」会被复核以 `unsupported_vision_claim` 打回。

---

## 二、4 个子 Agent 与 7 个自研 Skill 分工

| 类型 | 模块名 | 代码路径 | 负责人 | 核心职责与权限边界 |
|---|---|---|---|---|
| 底座 Skill 1 | 编排调度器 | [`skills/orchestrator_dispatch.py`](./skills/orchestrator_dispatch.py) | 王嘉铭（组长） | 生成—验证四阶段调度、缺件早停、剥离 `reasoning` 与结果汇合 |
| 底座 Skill 2 | 委托契约校验器 | [`skills/contract_validator.py`](./skills/contract_validator.py) | 王嘉铭（组长） | 派活前硬校验六要素（目标/上下文/权限/输出/标准/失败行为）与禁退款红线 |
| 底座 Skill 3 | 审计日志器 | [`skills/audit_logger.py`](./skills/audit_logger.py) | 王嘉铭（组长） | 双轨记录证据照片编号、规则命中、出稿结论、复核意见与人工终审决定 |
| Agent 1 + Skill 4 | 证据整理 + 证据整理工具包 | [`agents/evidence_agent.py`](./agents/evidence_agent.py) / [`skills/evidence_packer.py`](./skills/evidence_packer.py) | 王嘉铭（组长兼） | 只读订单/照片元数据，输出可对账证据包；缺件标「待补件」早停 |
| Agent 4 + Skill 7 | 条款与时效 + 条款与时效工具包 | [`agents/policy_agent.py`](./agents/policy_agent.py) / [`skills/policy_timeline.py`](./skills/policy_timeline.py) | 王嘉铭（兼成员 C） | 严格按购买日核算窗口/质保/运费并匹配政策版本；冲突标「按哪一版待确认」 |
| Agent 2 + Skill 5 | 裁决出稿 + 裁决出稿工具包 | [`agents/ruling_agent.py`](./agents/ruling_agent.py) / [`skills/ruling_drafter.py`](./skills/ruling_drafter.py) | 余鹏飞（成员 A） | 按政策条款产出建议稿与理由（无退款权限）；匹配不上转人工裁决 |
| Agent 3 + Skill 6 | 规则复核 + 规则复核工具包 | [`agents/review_agent.py`](./agents/review_agent.py) / [`skills/rule_reviewer.py`](./skills/rule_reviewer.py) / [`skills/reviewer_rules.py`](./skills/reviewer_rules.py) | 余鹏飞（兼成员 B） | 隔离原稿理由，用自有条件表独立重算（不 import 出稿模块），专抓事实错/条款错/时效错/越权词/视觉越界表述，不改原稿，不一致升级人工 |

---

## 三、环境依赖与运行步骤

```bash
# 1. 创建虚拟环境并安装依赖（Python 3.9+）
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 可选：配置真实大模型（默认离线规则透明降级，严禁硬编码密钥）
# export LLM_ENABLED=1
# export LLM_PROVIDER=openai_compatible
# export LLM_BASE_URL=https://api.deepseek.com/v1
# export LLM_MODEL=deepseek-chat
# export LLM_API_KEY="你的密钥"

# 3. 启动多智能体工作台与 FastAPI 服务
.venv/bin/uvicorn server.main:app --host 127.0.0.1 --port 8002
```

打开浏览器访问 `http://127.0.0.1:8002`（API 文档：`http://127.0.0.1:8002/docs`），即可一键体验 5 个内置案例、点击「演练：植入错误测复核抓错」查看 Agent 3 实时抓错升级人工，并完成人工终审确认与双轨日志核验。

---

## 四、一键测试与植入错误评估集（Harness）

| 测试层次 | 执行命令 | 预期结果 |
|---|---|---|
| 单元测试 + API 集成测试 | `.venv/bin/pytest -q` | **85 / 85 通过**（覆盖契约六要素、隔离断言、购买日口径、人工终审与脱敏日志，以及复核独立性/图片质检输入边界 36 项、出稿润色后置校验 5 项、评估集有效性自检 36 项） |
| 20 条植入错误评估集（Harness） | `.venv/bin/python harness/run_eval.py` | **20 / 20 通过**（17/17 植入错误全捕获，误放率 **0.0%**），产出 [`harness/report.json`](./harness/report.json) |

---

## 五、官方 4 项验收交付物索引

1. **退货政策规则表（含版本和生效日）**：[`docs/01-退货政策规则表.md`](./docs/01-退货政策规则表.md) & [`data/return_policies.yaml`](./data/return_policies.yaml)
2. **生成—验证双 Agent 契约与隔离说明**：[`docs/02-生成验证契约与隔离说明.md`](./docs/02-生成验证契约与隔离说明.md)
3. **人工确认关口操作说明**：[`docs/03-人工终审操作说明.md`](./docs/03-人工终审操作说明.md)
4. **故意植入错误评估集（20 例 ≥ 12 例）与测试报告**：[`docs/04-植入错误评估集与测试报告.md`](./docs/04-植入错误评估集与测试报告.md)、[`harness/injected_error_cases.json`](./harness/injected_error_cases.json)、[`测试工具使用报告.md`](./测试工具使用报告.md)
5. **复核独立性边界与图片质检输入边界说明**：[`docs/05-复核独立性与图片质检输入边界.md`](./docs/05-复核独立性与图片质检输入边界.md)

---

## 六、已知局限

1. 图片质检目前基于结构化图片元数据与初检标签仿真（**不是真实视觉识别**：证据包固定标注 `qc_input_basis=photo_metadata_text`、`vision_verified=false`，出稿若声称「视觉/图像识别」会被复核拦截），未接入真实视觉 OCR/多模态检测模型，边界说明见 [`docs/05`](./docs/05-复核独立性与图片质检输入边界.md)；
2. 未配置外部 `LLM_API_KEY`（或本地 Ollama）时，Agent 2 透明降级为确定性规则草稿并标记 `degraded: true`；
3. 当前审计日志采用本地 JSONL 持久化，生产环境需对接企业级不可篡改日志库与工单系统。
