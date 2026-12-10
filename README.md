# MultiAgents-Workflow

一套**领域无关、可审计、防作弊**的多智能体协作工作流框架，适用于数据分析（如直播间用户转化分析）、科研实验研发、工程原型交付等“必须经过独立验证才算交付”的任务场景。

核心特点：
- **产品经理前置访谈（Intake）**：无需手写各角色的 `SKILL.md`。PM Agent 通过多轮对话把用户的自然语言需求收敛为结构化 `spec.json`，内置防重复提问、未决问题强制确认、不合规规格自动退回三道护栏。
- **不变量防线锁死（Invariant Protection）**：PM 只能填写业务规格，不能直接修改 `SKILL.md` 中的底层防线（如“未跑检查记为未验证而非 pass”“不得修改冻结候选”“不得弱化验收条件”），渲染时逐字注入并通过 `check_invariants()` 校验。
- **三角色同步屏障状态机（Manager / Engineer / Researcher）**：通过内容寻址的共享账本（`/coordination/`）与不可变候选快照（`/candidate` + `candidate_digest`）协同推进 `work → self_test → review → repair → retest → manager_review → meeting`。
- **内置领域工具包（Presets）**：附带 `live-analytics` 预设及 4 个零依赖只读检查脚本（`partition_check.py`、`recompute.py`、`trace_check.py`、`survivorship_check.py`）。
- **零依赖本地 Web 工作台（`maw-ui`）**：面向新手的 4 步引导界面——图形化配置 API 与连通性检测、对话式需求访谈、可视化审查 Skill 与不变量、一键启动并实时查看三角色进度与交付物。

---

## 快速开始

### 1. 使用 `uv` 创建虚拟环境并安装依赖（Python >= 3.10）

```bash
uv sync
```

唯一运行时依赖为 `pydantic>=2.7,<3`，无前端构建步骤，`uv sync` 会自动在当前目录创建并维护 `.venv` 虚拟环境。

### 2. 启动可视化工作台（推荐）

```bash
uv run maw-ui
# 或指定端口：
uv run maw-ui --port 8765
```

浏览器打开 `http://127.0.0.1:8765`，按顶部 4 步引导完成：
1. **API 配置**：选择 Claude Code / Codex 适配器，配置 API Key / Base URL / 模型名，点击「一键测试连通性」；
2. **需求访谈**：选择业务预设（如 `live-analytics`），上传数据文件，用大白话描述需求并与 PM 完成多轮确认；
3. **Skill 审查**：可视化检查全局规格、三角色可执行检查项（`domain_checks`）、防作弊红线与只读不变量防线，支持在线微调并重新渲染；
4. **运行与验收**：一键启动三角色协作，实时查看轮次进度、验收清单、审计轨迹并在线预览交付产物。

### 3. 命令行方式（进阶）

```bash
# 1. 启动终端 PM 需求访谈并生成团队包
uv run maw-intake ./interview.json --package ./my-team --preset live-analytics

# 2. 启动三角色无人值守执行
uv run maw ./my-team/config.json
```

---

## 目录结构

```text
src/maworkflow/
├── coordination/     # 共享账本、验收清单回执、附件共享、可选领域后端接口
├── team/             # 三角色状态机调度器、隔离运行器与 Claude/Codex/Antigravity 适配器
├── intake/           # PM 多轮访谈引擎、Spec 校验、不变量渲染与领域预设（generic-team / live-analytics）
├── ui/               # 零依赖本地 HTTP 工作台服务（maw-ui）与单页前端
└── utils/            # 原子写文件与 sha256 摘要工具
tests/                # 完整单元测试与端到端集成测试
```

---

## 运行测试

```bash
for f in tests/test_*.py; do uv run python "$f" || exit 1; done
```
