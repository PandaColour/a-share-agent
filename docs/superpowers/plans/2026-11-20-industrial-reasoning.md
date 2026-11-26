# 产业研究补齐实施计划

设计见 ../specs/2026-11-20-industrial-reasoning-design.md，用户已要求直接补齐。全部任务在当前会话连续执行。

- [x] T1 真实证据与基础资料复用：扩展 DataSkillService，添加 base_stock、本地原始资料索引、官方披露/业务分部能力和技能说明；先写来源、范围、日期、权限失败测试。负责人 evidence。
- [x] T2 产业推演主链：新增分阶段 schema/校验和四角色调度、角色设置、独立模板与 industry-research 技能。建立公司主张/图/预期差/审核的最小失败测试后实现。负责人 root。
- [x] T3 投资假设交接：不可变假设档案、股票池与日报原子发布、持股 context、EVENT/RISK 验证、归档引用、报告展示。先写交接丢失及旧池缺假设测试。负责人 handoff。
- [x] T4 整合与回归：更新受影响旧测试的角色/契约，运行选股、skills、持股、UI、数据身份、暂存与无超时相关套件；各任务完成后复核实现及测试证据。
- [x] T5 真实分析、产出审读、独立代码审查、验收文档。不得把仅运行成功作为研究方法达标。

文件边界：evidence 负责 src/agents/data_skill_service.py、src/research/tushare_skill.py、新证据模块、config/skills/tushare-data 与其测试；handoff 负责新 thesis_store/context 模块、live_analysis.py、live_agents.py、daily_reports.py、workflow.py、report_pages.py、tracking role templates 与测试；root 负责 market_selection.py、新 selection_* 模块、agent_settings.py、agent_settings_widget.py、四个 selection templates、industry-research skill 与核心测试。共享契约以设计为准；变化先同步，不覆盖他人改动。

测试命令均使用 `.venv/bin/python -m pytest test/<对应测试文件> -q --tb=short`；UI 测试用 offscreen。真实验收使用独立 outputs/verification/industrial-reasoning-validated-20261120 输出目录。首轮 industrial-reasoning-20261120 因加载审查修复而取消，保留日志，不计验收成功。普通网络请求保持合理超时，Agent 执行无超时。

阶段验证：335 passed、33 subtests passed（2026-11-20）；独立审查发现的 T2/T3/PIT 问题已关闭。以下保留过程记录，最终结论见文末。

真实验收发现第二轮 INDUSTRY 返回 transmission_days 单值，与严格区间契约冲突；未发布。新增有界的新会话业务结构修正、原始返回及校验审计、跨修正证据保留；失败先行测试后通过。第二轮目录 industrial-reasoning-final-20261120 保留失败证据，第三轮已从 win_main.py 完整重新执行，继续等待结果。

第三轮实报审读发现HOTSPOT截止后公司资料引用，已加入阶段时间校验并停止。当前win_main显式从真实冻结快照续跑，目录 outputs/verification/industrial-reasoning-resumed-20261120；source selection-66b21ebcc758，新run selection-82623b999250。HOTSPOT新会话修正已通过，INDUSTRY 8图/41边已通过，COMPANY运行中。含多代续跑的相关回归378 passed、33subtests；独立代码审查已关闭已报问题。最终产出语义审读仍待完成。

最终完成：DSH 四阶段真实执行成功，win_main.py 退出码 0；8 热点、4 候选、3 待验证、1 否决、0 入池，按设计跳过持股预测。380 passed、33 subtests passed，git diff --check 通过。实测 prompt 输入与 temp 文件全文一致，两项技能暂存/安装哈希一致，Agent 无超时。两处背景表述按原始证据审校，原返回/不可变假设/股票池未改。详见 docs/reviews/2026-11-20-industrial-reasoning-acceptance.md。真实持股分支及 Codex/Claude 本轮联网执行不在此次实测结论内。
