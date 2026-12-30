# Mini Claude Code — Python 版

与 TypeScript 版功能 99% 一致的 Python 实现。**需要 Python >= 3.11**。

> 📖 完整教程文档见 [claude-code-from-scratch](https://github.com/Windy3f3f3f3f/claude-code-from-scratch)（文档中所有代码块均支持 TypeScript / Python 切换）

## 快速开始

把仓库根目录的 `.env.example` 复制为 `.env`，并填入服务商提供的配置。已有 `.env` 时可以直接编辑。

- OpenAI 兼容接口使用 `OPENAI_API_KEY` 和 `OPENAI_BASE_URL`。
- Anthropic 接口使用 `ANTHROPIC_API_KEY`。使用中转服务时，另填 `ANTHROPIC_BASE_URL`。
- `MINI_CLAUDE_MODEL` 填写服务商提供的模型 ID。

从源码运行或以可编辑模式安装时，Python CLI 会自动读取仓库根目录的 `.env`。已设置的同名环境变量优先于 `.env`，`--model` 参数优先于 `MINI_CLAUDE_MODEL`。

```bash
# 安装（需要 Python 3.11+）
cd python
pip install -e .

# 运行
mini-claude-py "hello"               # 一次性模式
mini-claude-py                       # 交互式 REPL
mini-claude-py --yolo "list files"   # 跳过确认
mini-claude-py --plan "refactor this" # 计划模式
python -m mini_claude "hello"        # 也可以用 python -m 方式运行
```

## 文件结构

| Python 文件 | 对应 TypeScript | 说明 |
|-------------|----------------|------|
| `agent.py` | `agent.ts` | Agent 核心循环、双后端、4 层压缩 |
| `tools.py` | `tools.ts` | 10 个工具 + 5 种权限模式 |
| `__main__.py` | `cli.ts` | CLI 入口与 REPL |
| `ui.py` | `ui.ts` | 终端 UI（rich） |
| `prompt.py` | `prompt.ts` | 系统提示词构造 |
| `session.py` | `session.ts` | 会话管理 |
| `memory.py` | `memory.ts` | 记忆系统 |
| `skills.py` | `skills.ts` | 技能系统 |
| `subagent.py` | `subagent.ts` | 子 Agent |
| `frontmatter.py` | `frontmatter.ts` | YAML frontmatter 解析 |

## 依赖

- `anthropic` — Anthropic SDK（流式）
- `openai` — OpenAI SDK（兼容后端）
- `rich` — 终端彩色输出
