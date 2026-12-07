# Skill Pilot · Agent 精简指南

标准库约束、无个人路径、UI 禁词/无 emoji、CSS `:root` 变量、JS 语法、测试临时主目录保护与自动上下文口径均由 `tests/test_governance_lints.py` 强制检查；仅保留机器无法判定的取舍与红线：

- **通用化与可复现**：改动以其他用户从 GitHub 获取后按公开步骤可用为标准；测试覆盖含空格的临时主目录路径。
- **面向非程序员做减法**：界面、报错和回复用中文大白话，统一称 **Agent**（不称「助手」）；不为假想需求加功能、配置或自动 AI 调用；能由规则或证据决定的不做成待确认项。
- **真实数据与安全红线**：
  - 开发与测试只用系统临时目录模拟 home（`tests.set_up_home`）；绝不把真实数据（`~/.skill-pilot/`，含 `settings.json` 与 `team.json` 口令/密钥）复制进模拟 home、备份、日志、回复、issue 或 PR。
  - 对真实主目录运行一律带 `SKILL_PILOT_READ_ONLY=1`；旧版用量数据库只保留，不读取、改写、删除或复制；永不碰 `~/.claude/skills/synced/`、`~/.codex/skills/.system/`、各家插件与内置目录；`~/.agents/.skill-lock.json` 只读（来源归属见 `docs/source-attribution.md`）。
  - 对真实技能库做分配、更新、清理、改来源、撤销须用户在当次对话明确要求；不干扰正在运行的看板进程；不运行 `lark-cli update`、`npx skills` 或被管理技能里的脚本。
- **Git、工作树与发布保护**：
  - 公开仓库 `Simonlau4/skill-pilot`，所有改动走 PR，不直接推 `main`。
  - 项目文件夹只停在 `main`，不在里面改文件、切分支、提交；仅在 PR 合并后确认目录在 `main` 且干净时 `git pull --ff-only`。
  - 从最新 `origin/main` 开独立 worktree 干活（不在副本跑 `scripts/build-app.sh`）；开 PR 前合入最新 `origin/main`、跑全量测试与 JS 语法检查、删掉交接文件，不泄露本机路径和密钥；绝不删减或削弱既有测试与治理检查。

## 必跑检查
```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q
node --check skill_pilot/web/static/app.js
```
