> 本文译自英文 README 3.8.0 版（2026-12-02）。如与英文版 [README.md](README.md) 有出入，以英文版为准。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/guaardvark-banner-dark.png">
    <img src="docs/media/guaardvark-banner-light.png" alt="Guaardvark 标志：耳朵是电路板的土豚吉祥物" width="280">
  </picture>
</p>

<!-- hero-video rotation: swap the bare user-attachments URL below.
     Asset registry: https://github.com/guaardvark/guaardvark/issues/64
     batman:    c6d9d18b-cfff-4ae2-8220-dc7f329fee5d
     bladevark: 158c431c-0ff8-4b25-a1b2-b5fbebdc81d4
     batvark:   b8f28582-6c1d-45b8-862e-9206a28cf103
     hey babe:  6ee72d6a-3a25-4380-92a9-a4b66e8b7e05
     in motion 3.8: e7bab24c-e92f-4f40-80df-e4ed65fa9add
     studio + android: b54e1dbd-85af-4a1e-9a92-26752de7ac43 -->

<div align="center">

# Guaardvark

**自托管的 AI 工作室。** 与你自己的文件对话，把任务交给能操作真实桌面和浏览器的智能体，并行运行多个编码智能体，生成视频、图像、音乐和语音。一切都在本地、在你自己的 GPU 上运行。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml/badge.svg)](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/guaardvark?label=PyPI&color=blue)](https://pypi.org/project/guaardvark/)
[![Glama](https://glama.ai/mcp/servers/guaardvark/guaardvark/badges/score.svg)](https://glama.ai/mcp/servers/guaardvark/guaardvark)
[![GitHub stars](https://img.shields.io/github/stars/guaardvark/guaardvark?style=social)](https://github.com/guaardvark/guaardvark/stargazers)
[![Sponsor](https://img.shields.io/badge/Sponsor-Guaardvark-ff69b4?logo=github-sponsors)](https://github.com/sponsors/guaardvark)

[快速开始](#quick-start) · [Android 应用](#android-app) · [功能](#features) · [视频](#watch-it-work) · [常见问题](#faq) · [完整功能清单](CAPABILITIES.md) · [guaardvark.com](https://guaardvark.com)

https://github.com/user-attachments/assets/b54e1dbd-85af-4a1e-9a92-26752de7ac43

</div>

## <a id="why-guaardvark"></a>为什么选择 Guaardvark

- **在你自己的机器上运行。** 语言模型、检索、智能体以及所有生成器都在你自己的硬件上运行，依托 Ollama、ComfyUI 和 Guaardvark 自带的 GPU 服务。无需云端 API 密钥，没有按 token 或按分钟计费，也不会向外回传任何数据。联网访问、发帖以及其他所有出站路径，在你开启或启动之前都保持关闭，并且全部声明在同一个文件 [`egress.json`](scripts/inbound_guard/egress.json) 中。
- **一张 16 GB 显卡跑起整个工作室。** 除两个较大的 MiniMax H3 版本外，所有图像模型和视频模型都能在单张 16 GB NVIDIA 显卡上运行，对话与 RAG、屏幕智能体、编码集群、音乐和语音也一样。一个编排器把 GPU 依次交给每个任务，因此渲染和语言模型不会争抢显存（[16 GB 上能运行什么](docs/HARDWARE.md#tier-c--the-16-gb-design-target)）。
- **你的编码智能体可以驱动它。** 内置的 MCP 服务器、31 个[智能体技能](.agents/skills/README.md)，以及面向 Claude Code、Grok Build 和 Antigravity 的插件，让 Claude Code、Grok、Antigravity、Cursor、Codex、Gemini CLI 等智能体可以运行每一个流程：“用这首歌做一个音乐视频”“把这个剧本拍出来”“为这个角色训练一个 LoRA”“用 swarm 完成这次重构”。
- **关键操作由你批准。** 没有你明确同意，不会发布任何内容，也不会克隆任何声音；Guaardvark 为自身代码写的修复也会等你审核。MCP 服务器默认隐藏桌面、shell 和浏览器工具，除非你把它们加入允许列表。

## <a id="quick-start"></a>快速开始

**配有 NVIDIA GPU 的 Linux**（16 GB 可运行所有视频模型，两个较大的 MiniMax H3 版本除外，它们分别需要 24 GB 和 48 GB；Wan 2.2 5B 从 6 GB 起即可渲染，Wan 2.2 14B 图生视频从 8 GB 起；对话、RAG 和智能体所需更少，见[硬件档位](docs/HARDWARE.md)）。全新的 Ubuntu 桌面没有 `curl` 和 `git`，请先运行 `sudo apt install -y curl git`。

```bash
curl -fsSL https://guaardvark.com/install.sh | bash
```

然后打开 **http://localhost:5173**。该脚本就是本仓库中的 [install.sh](install.sh)：它会克隆到 `~/guaardvark` 并运行 `./start.sh`，首次运行时会安装所有内容。如果想在运行前先阅读脚本，可以先下载（`curl -fsSL https://guaardvark.com/install.sh -o install.sh`，读完后再执行 `bash install.sh`），或者[手动安装](#install-by-hand)。

**添加到 Claude Code**（两行命令，无需克隆）：

```
/plugin marketplace add guaardvark/guaardvark
/plugin install guaardvark@guaardvark
```

其他安装方式：[通过 WSL2 在 Windows 11 上安装](INSTALL.md#install-windows-11-through-wsl2) · [Docker（Linux，或 Windows 11 上的 Docker Desktop）](INSTALL.md#alternative-docker-linux) · [Apple Silicon 上的 macOS](INSTALL.md#install-macos-apple-silicon) · [从 PyPI 安装 CLI](#cli) · [完整安装指南](INSTALL.md)。当前版本号见 [VERSION](VERSION) 文件。

## <a id="android-app"></a>Android 应用

<p align="center"><img src="docs/media/readme/android.gif" width="100%" alt="Android 手机上的 Guaardvark：在手机上输入图片提示词，随后在应用中查看生成的图片、视频和歌曲，以及模型选择、智能体、媒体查看器和系统地图"></p>

**手机发出任务，你电脑里的 GPU 完成工作。** [Guaardvark Mobile](https://play.google.com/store/apps/details?id=com.guaardvark.mobile) 可在 Google Play 免费下载，支持 Android 8 及以上版本（在商店中搜索 “guaardvark mobile”），源代码位于本仓库的 [`mobile/android`](mobile/android/README.md)。手机本身不运行任何模型。

你可以用它生成图片、视频和歌曲，与自己机器上的模型对话，查看任务进度，实时观看智能体的屏幕，并批准等待你确认的操作。在家时，用局域网地址添加机器；外出时，在设置中打开 Remote Access 并扫描二维码，手机会通过你自己的 Tailscale 网络连接，不会向互联网开放任何端口。

## <a id="features"></a>功能

<p align="center"><img src="docs/media/readme/cards.gif" width="100%" alt="Guaardvark 仪表盘上的卡片被拖动、改色、折叠，并通过布局按钮重新排列"></p>

**每个页面都是卡片工作区。** 拖动卡片、给它换个颜色、折叠成标题栏，用一个按钮在四种布局之间切换。

- **与你自己的文件对话。** 基于 pgvector 的本地 RAG：每次查询融合关键词检索与向量检索，交叉编码器重排序，标注来源引用，并能展示答案背后的文本块和分数。Autoresearch 会在夜间自动调优检索。[▶ Ep 3](https://www.youtube.com/watch?v=pT_J93qTCL0)
- **计划模式。** 用 `/plan` 开启后，每个请求都会先用只读工具调查一遍，然后以计划卡片的形式返回，由你批准、编辑或拒绝；批准的步骤逐一执行，某一步失败时会暂停。只有通过了计划模式测试的模型才会提供这一模式。
- **在真实桌面上工作的智能体。** 屏幕智能体拥有自己的 Ubuntu 桌面，用视觉模型观察屏幕，以闭环定位进行点击，并在真实浏览器中工作，你可以在任意页面上旁观。[▶ Ep 4](https://www.youtube.com/watch?v=oMFCPXrxd_M)
- **并行编码智能体。** 一组编码智能体（swarm），每个都在独立的 git worktree 中工作，按依赖顺序合并回来。可以运行在 Claude Code 上，也可以通过 Ollama 完全本地运行。
- **双向 MCP。** 一个 MCP 服务器，一条命令即可接入 Claude Code、Cursor、Codex、Gemini CLI、Zed 等；还有一个 MCP 客户端，让对话可以使用其他服务器上的工具。[▶ Ep 21](https://www.youtube.com/watch?v=VScsEFn6ZoY) · [▶ Ep 16](https://www.youtube.com/watch?v=1qc6GZBLy5k)
- **视频生成。** 六个系列共 15 个本地视频模型（Wan 2.2、LTX、HunyuanVideo、CogVideoX、PAN 2，以及自带配乐的 MiniMax H3），支持视频 LoRA、批量队列、补帧，并可一键进入 ComfyUI。[▶ Ep 6](https://www.youtube.com/watch?v=9rae9IJhXow)
- **LoRA 训练与角色一致性。** 用几张参考照片在你自己的 GPU 上训练角色、场景和道具 LoRA，导入在别处训练的 LoRA，并在图像、视频、音乐视频和 Film Crew 作品中保持同一个角色。[详情](#lora-training-and-consistent-characters)
- **图像。** 支持 Z-Image、FLUX.1、FLUX 3 Klein、Krea 2、MOSS-Image、Qwen-Image 2.1、SDXL 和 Sana Sprint 生成（Sana Sprint 在 8 GB 显卡上也能运行）；图像编辑页面能在新场景中保留同一张脸，并为相似度打分；还有按指令修图、局部重绘（inpainting）与外扩（outpainting），以及 4K/8K 超分辨率。[▶ Ep 5](https://www.youtube.com/watch?v=s9I_0gD9Iko)
- **音乐与语音。** 带人声的完整歌曲、音效、三个神经网络文本转语音引擎、需经同意才能使用的声音克隆，以及免手动的语音对话。[▶ Ep 7](https://www.youtube.com/watch?v=BXlm7p-SxtU)
- **导演类功能。** 一个按节拍剪辑的音乐视频导演，一个把一句话梗概变成成片的五角色 Film Crew，以及一个内置视频编辑器。[▶ Ep 8](https://www.youtube.com/watch?v=l2LqKA9GQDc) · [▶ Ep 9](https://www.youtube.com/watch?v=sq104u9N4Qg)
- **自我优化。** 问 Guaardvark 某个部分是怎么工作的，它会依据自己的源码回答，并附上经过核对的 `file:line` 链接。它对自身做的修改会先规划、再检查，检查失败时自动撤销，并且可以一键还原。系统地图（System Map）根据真实的 import 关系绘制整个代码库。[▶ Ep 11](https://www.youtube.com/watch?v=RuduOwfy2fI) · [▶ Ep 14](https://www.youtube.com/watch?v=yEy1tVKxsF0)
- **指挥中心。** GPU 编排器、带实时显存预算的插件管理器、任务与调度、感知数据库模式的备份，以及多机 Interconnector。[▶ Ep 12](https://www.youtube.com/watch?v=A1-_ykcHOhQ)
- **终端与 API。** 带交互式 REPL 的 `guaardvark` [CLI](#cli)，以及 REST 和 Socket.IO 接口。[▶ Ep 20](https://www.youtube.com/watch?v=Z3nXVtfdlSI)

模型、工具、插件和页面的完整清单见 **[CAPABILITIES.md](CAPABILITIES.md)**。

---

## <a id="chat-with-your-own-files-local-rag"></a>与你自己的文件对话（本地 RAG）

<p align="center"><img src="docs/media/readme/chat.gif" width="100%" alt="在 Guaardvark 对话中询问一部电影的配乐协议，回答注明了出处文档"></p>

**与你的文件对话。** 答案来自你自己的索引，由你自己机器上的模型生成，并注明所用的文档。

上传文档，为每个项目建立知识库，然后提问。答案以你的文件为依据，并注明出处。

- **混合检索。** Postgres 全文关键词检索与向量检索，按每次查询动态加权融合：类似标识符的查询偏向关键词，自然语言段落偏向语义。
- **交叉编码器重排序。** 重排序模型（在设置中一键安装）同时读取查询和段落，对候选结果重新排序。它会根据空闲显存决定是否加载，显存不够时回退到 CPU，而不是与图像或视频生成争抢资源。
- **版面感知解析。** PDF、DOCX 和 PPTX 会按阅读顺序和章节标题解析，PDF 段落会带上所在页码。PDF 版面解析需要对应的模型（在设置中一键安装）；安装之前，PDF 以纯文本方式索引，没有章节和页码。（扫描版文档需要 OCR，默认未安装；这类文档会明确提示，而不是被当作空文档索引。）
- **有据可查的引用。** 每个文本块都带有来源文件和章节路径（PDF 还带页码），这些信息也写进了嵌入文本中，因此即使是从文档中间截取的段落，也能说明自己的出处。
- **智能分块。** 代码按 AST 分块，一个函数保持为一个块；文本则按语义切分。
- **基于 Postgres 的向量存储。** 嵌入向量存放在 pgvector 中，和你的其他数据放在一起，带有 ANN 索引和持久化的全文索引，并纳入同一套备份。
- **展示过程的检索。** 实时检索测试会显示答案背后实际用到的文本块和分数（[第 3 集](https://www.youtube.com/watch?v=pT_J93qTCL0)），每次查询还可以返回一份追踪记录，说明运行了哪些检索分支，从而把“降级的答案”和“错误的答案”区分开。
- **更多：** 索引配置（同一批文档以多种方式投影）、用于回答“这些内容整体上有哪些主题”的语料级摘要、从 300M 到 4B+ 的多种嵌入模型可选、实体抽取，以及按项目隔离。

**Autoresearch 在你睡觉时调优检索。** 一个夜间循环会对分块和检索设置提出修改方案，用 LLM-as-judge 评测框架打分，保留有提升的、回滚有退步的，并受挂钟时间预算、运行台账和熔断器约束。第二天早上的报告会说明改了什么、为什么改。

**一个对话框，三种速度。** 每条消息都会经过一个三层路由器，选出得到正确答案的最快路径（[第 2 集](https://www.youtube.com/watch?v=5HcSAf96j_M)）：

| 层级 | 名称 | 延迟 | LLM 调用次数 | 触发时机 |
|------|------|---------|-----------|---------------|
| 1 | **Reflex**（反射） | <100 ms | 0 | 确定性操作，例如媒体控制，靠模式匹配完成，无需推理 |
| 2 | **Instinct**（直觉） | 1–3 s | 1 | 对话和大多数请求：单个问题、网页搜索、图像生成、视觉 |
| 3 | **Deliberation**（深思） | 5–30 s | 3–10 | 多步研究、分析链、复杂的智能体任务（完整的 ReACT 循环） |

只有在智能体屏幕处于活动状态时，才会向模型提供桌面和视觉工具。

## <a id="agents-that-use-a-real-desktop-and-browser"></a>能操作真实桌面和浏览器的智能体

Guaardvark 的智能体控制一个**真实的 Ubuntu 桌面**（Xvfb 和 XFCE，运行在显示器 `:99` 上）：和你通过 VNC 连到这台机器时看到的一样，有同样的应用程序菜单、桌面图标和任务栏。它们通过视觉模型看屏幕，移动鼠标、点击、输入、浏览网页，并检查自己的工作成果。这个桌面与你的桌面相互隔离：它有自己的 `XDG_DESKTOP_DIR` 和 `XDG_CONFIG_HOME`，因此智能体的文件和设置不会和你的会话冲突。

- **一个视觉大脑。** Gemma4 在一次推理调用中看屏幕、决定下一步操作并返回点击坐标。
- **闭环定位。** 伺服机制（servo）移动光标后，会检查光标实际落在哪里，并不断修正直到对准目标；对于模型其实看不见的目标会直接拒绝。
- **实时推理过程。** 每一步（操作、目标、推理，以及循环卡住时的转向）都会实时流入对话并保留在历史记录中，因此任何一次运行都可以审计。
- **确定性操作配方。** 常见的浏览器操作（导航、标签页、前进后退、查找、缩放、书签、YouTube 搜索）直接从配方库中即时执行，不走视觉循环；每个配方在加载前都会经过安全边界检查。
- **完成就是真的完成。** 只有能在屏幕上拿出证据时，智能体才会宣称任务完成。
- **看着它工作。** 任意页面上都有一个可拖动、可调整大小的智能体桌面查看器，还可以弹出为独立窗口。

<details>
<summary>视觉模型与障碍处理</summary>

| 模型 | 职责 | 坐标系 | 备注 |
|-------|------|-------------------|-------|
| Gemma4 (e4b) | 观察、决策并点击 | `box_2d` 归一化到 1000，`[y1,x1,y2,x2]` | 视觉、推理和坐标在一次调用中完成 |
| Moondream | 备用“眼睛” | 内部宽度 1024 px | 供需要外部视觉能力的纯文本对话模型使用 |

- **障碍检测**会在每一步操作前检查弹窗、权限对话框和通知栏。
- 另有一个独立的 Playwright 浏览器工具，处理不需要可见屏幕的无头页面任务。
- 屏幕智能体仅支持 Linux；在 macOS 上，智能体工具会说明这一点，应用的其余部分不受影响。

</details>

## <a id="parallel-coding-agents-swarm"></a>并行编码智能体（Swarm）

同时启动多个编码智能体，每个都在独立的 git worktree 中、在各自的分支上工作。结果按依赖顺序合并回来，带有冲突检测、可选的测试验证和实时仪表盘。

- **后端：** Claude Code，或基于 Ollama 模型完全本地运行的 Cline/OpenClaw。
- **Flight Mode（飞行模式）**让 swarm 保持离线：任务只在本地后端上运行。
- **Git worktree 隔离：** 每个任务都有自己的分支和工作目录，共享同一个 `.git` 目录。
- **依赖感知合并：** 用拓扑排序先合入基础性修改，正式合并前先做一次冲突预演（dry-run），集成前运行测试。
- **模板**：REST API 脚手架、重构与提取、扩展测试覆盖率等。
- **实时仪表盘：** 状态、每个任务的日志、成本、耗时和磁盘占用。默认同时运行五个智能体；仪表盘最多支持 20 个。

Film Crew 运行在同一个编排器上（见[导演类功能](#directors-film-crew-music-videos-and-the-editor)）。

## <a id="mcp-server-agent-skills-and-agent-plugins"></a>MCP 服务器、智能体技能与智能体插件

Guaardvark 双向支持 Model Context Protocol：它把自己的工具开放给任何 MCP 客户端，也可以调用其他 MCP 服务器上的工具。[第 21 集](https://www.youtube.com/watch?v=VScsEFn6ZoY)展示了五个编码智能体（运行本地模型的 opencode、Codex、Cursor、Grok 和 Antigravity）通过它生成图片、视频片段、歌曲和语音。

- **一条命令完成配置。** `guaardvark mcp install` 会找到你机器上的智能体客户端（Claude Code、Codex、Cursor、Grok、Antigravity、opencode、Claude Desktop、Zed、Gemini CLI），把 `guaardvark` 服务器条目写入它们的配置，写入前先备份现有文件，并且不改动其他条目。`guaardvark mcp doctor` 通过服务器自检、一次真实的 stdio 握手以及对过期客户端配置的扫描，诊断出问题的配置。
- **Claude Code 插件。** 先 `/plugin marketplace add guaardvark/guaardvark`，再 `/plugin install guaardvark@guaardvark`。它会询问你的 Guaardvark 检出（checkout）目录路径，从那里启动 MCP 服务器，并把每个技能加载为 `/guaardvark:<skill>`。
- **Grok Build 插件。** 先 `grok plugin marketplace add guaardvark/guaardvark`，再 `grok plugin install guaardvark --trust`。它会安装固定在某个提交上的插件仓库并加载所有技能；只要在你的检出目录中运行过 `guaardvark mcp install`，服务器就能找到它。
- **Antigravity 插件。** 在检出目录中运行 `agy plugin install .agents/plugins/guaardvark`；在 Antigravity 中打开这个仓库也会加载它。它包含全部十六个技能、MCP 服务器和一份简短的操作指南。
- **智能体技能。** [`.agents/skills/`](.agents/skills/README.md) 为每个流程提供一个技能（图像、视频、长镜头、旁白讲解视频、视频剪辑、图像转 3D、音乐视频、Film Crew、语音、音乐、超分辨率、Cast 与 LoRA 训练、Hugging Face 模型接入、定时任务、swarm、知识库、网络调研、内容生成、与 Guaardvark 对话、语音团队、项目与客户、规则、备份、扩展、命令行、故障排查、桌面与媒体播放器、代码、外联推广、运维、安装配置），采用 [Agent Skills](https://agentskills.io) 格式，让 Claude Code、Cursor、Codex 和 OpenClaw 知道每项工作该调用哪个工具。`guaardvark mcp install --skills` 会把它们链接到 `~/.claude/skills`，并为 Antigravity 安装插件，而不只是写入一个单纯的服务器条目。
- **作为服务器：** `guaardvark mcp serve`（stdio）或 `guaardvark mcp serve --http`（streamable HTTP，地址为 `127.0.0.1:8788/mcp`，默认仅限回环地址）。`guaardvark mcp list-tools` 打印当前的工具列表。`--toolset media`（或 `knowledge`、`research`、`code`、`content`、`ops`、`desktop`）只提供该类工作的工具，适合只应看到某一类工作的客户端；默认的 `all` 提供所有开放的工具，也可以通过 `GUAARDVARK_MCP_TOOLSET` 或 `data/config/mcp.json` 中的 `server.tools.toolset` 选择工具集。生成类工具默认进入队列，并返回一个批次 id 供 `get_generation_status` 查询；每次调用都在强制超时下运行。
- **默认拒绝策略**（[`backend/mcp/config.py`](backend/mcp/config.py)）：桌面控制、智能体控制、系统与 shell、浏览器自动化、测试执行和 MCP 元工具默认隐藏，需要审批的工具也一样，除非你把它们加入允许列表。默认开放 50 多个工具（RAG、文件、生成、记忆、代码搜索、网络），另加只读的 `guaardvark://outputs/` 资源。
- **直接对它说话。** [Mr. McBeak](https://github.com/guaardvark/mr-mcbeak) 是面向 Claude Code、Codex、Grok、Antigravity、Cursor 以及 Guaardvark 本身的免手动语音前端，以扩展的形式接入：把它的 `guaardvark/` 文件夹链接到 `extensions/mcbeak` 并重启。插件页面上的 Mr. McBeak 卡片用于启动和停止监听，语音设置中的 Voice Team 标签页决定谁响应哪个名字。“Hey Guaardvark” 会把问题发送到本机安装的 `/api/enhanced-chat`。语音由 faster-whisper 在同一台机器上识别，并由 Kokoro 或 Piper 朗读；该插件监听 `127.0.0.1:8214`，在你开启之前保持关闭。
- **作为客户端：** `mcp_connect` 和 `mcp_execute`，配合实时工具清单，让对话模型可以按名称找到并使用其他 MCP 服务器上的工具。内置审计日志、超时和熔断器。

更多内容见 [docs/mcp.md](docs/mcp.md)。

## <a id="local-video-image-music-and-voice-generation"></a>本地视频、图像、音乐和语音生成

所有生成都在你的 GPU 上运行。没有云端 API，没有按分钟计费。

### <a id="video-generation"></a>视频生成

<p align="center"><img src="docs/media/readme/video.gif" width="100%" alt="在 Video Gen 中输入提示词，然后依次打开已完成的舞蹈片段，显示各自的模型、种子和参数"></p>

**Video Gen。** 在你的 GPU 上运行 Wan 2.2。每个片段打开时都会显示生成它的提示词、模型、种子和参数。

| 模型 | 类型 | 最长时长 | 原生分辨率 | 显存 |
|-------|------|-------------|-------------------|------|
| **Wan 2.2 TI2V-5B**（默认） | 文本 + 图像生成视频 | 约 5 s（最多 121 帧 @ 24 fps） | 1280x704 | 6 GB |
| **Wan 2.2 14B MoE** | 文本生成视频 | 5 s（81 帧 @ 16 fps） | 832x480 | 16 GB |
| **Wan 2.2 14B I2V** | 图像生成视频 | 5 s（81 帧 @ 16 fps） | 832x480 | 8 GB |
| **CogVideoX-5B** | 文本生成视频 | 6 s（49 帧 @ 8 fps） | 720x480 | 16 GB |
| **CogVideoX 1.5 5B I2V** | 图像生成视频 | 5 s（81 帧 @ 16 fps） | 1360x768 | 16 GB |
| **LTX-2.3 Distilled FP8** | 文本 + 图像生成视频 | 约 10 s（161 帧 @ 16 fps） | 768x512 | 16 GB |
| **LTX-2.5 Distilled Int8** | 文本 + 图像生成视频 | 约 10 s（161 帧 @ 16 fps） | 768x512 | 16 GB |
| **HunyuanVideo 13B**（GGUF Q5） | 文本生成视频 | 约 3 s（73 帧 @ 24 fps，最多 129 帧） | 848x480 | 16 GB |
| **HunyuanVideo 13B I2V**（GGUF Q5） | 图像生成视频 | 约 3 s（73 帧 @ 24 fps，最多 129 帧） | 848x480 | 16 GB |
| **PAN 2**（Int8；RTX 50 系显卡用 NVFP4） | 文本 + 图像生成视频 | 约 5 s（121 帧 @ 24 fps） | 1248x704 | 16 GB |
| **MiniMax H3**（剪枝 Int8） | 文本、首帧、尾帧、首帧 + 尾帧生成视频，**自带立体声配乐**（对白、环境音、配乐） | 提供约 7 s（175 帧 @ 24 fps；模型训练时长可达 15 s） | 默认 864x480，最高 1344x768 | 16 GB |
| **MiniMax H3 Reference**（剪枝 Int8） | 最多 9 张图像、3 个视频片段和 3 个音频文件生成带配乐的视频（身份、动作、声音、剪辑） | 同上 | 同上 | 同上 |

MiniMax H3 还提供未剪枝的 Int8 和 BF16 版本，面向 24 GB 和 48 GB 显卡，因此一共有 15 个视频模型。

- **分辨率**：512、576、720、1280 和 1920 px（1080p），按各模型的要求对齐。
- **质量档位：** Fast（10 步）、Standard（30）、High（40）、Maximum（50）。每个模型都会声明它能良好渲染的最少步数，低于这个下限的预设会被提高到下限（Wan 和 MiniMax H3：20 步）。MiniMax H3 还通过其蒸馏 LoRA 提供 8 步和 4 步的 turbo 配置。
- **补帧**使用 RIFE（1x 原始、2x 帧率、2x 加超分），**提示词增强**风格（Cinematic、Realistic、Artistic、Anime 或原始提示词），针对 Wan 和 CogVideoX 的**低显存模式**，以及用于提示词列表的**批量队列**。
- **ComfyUI 集成：** 一键进入节点编辑器，使用自定义工作流。Wan 和 LTX 通过 ComfyUI 运行。LTX-2.5 需要 ComfyUI ≥ 0.32.0，并需在 [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) 上一次性接受许可（在 `.env` 中设置 `HF_TOKEN`）；下载完成后，生成仍在本地进行。
- **MiniMax H3** 一次生成画面和声音。Guaardvark 会把你的提示词编译成该模型的结构化格式（带剪切时间点的编号镜头、说话人 id、带标签的对白），Film Crew 则把每个场景作为一个对白窗口交给它渲染。它采用 MiniMax H3 Community License 许可，该许可把欧盟、英国、韩国和美国列为需要填写 MiniMax 申请表的地区；Video Models 对话框会显示许可证和链接，包含 H3 片段的帖子会附加一行 “Generated with MiniMax H3”。
- 视频生成需要 16 GB 级别的显卡，Wan 2.2 5B（6 GB 起）和 Wan 2.2 14B 图生视频（8 GB 起）除外；见 [docs/HARDWARE.md](docs/HARDWARE.md)。

### <a id="lora-training-and-consistent-characters"></a>LoRA 训练与角色一致性

在你自己的 GPU 上训练自己的 LoRA，让同一个角色、地点或物体贯穿 Guaardvark 生成的所有内容。

- **用几张照片训练角色、场景和道具 LoRA。** 在演员库（Cast Library）中添加参考照片，批准生成的样图，然后开始训练。LoRA Trainer 默认以 Z-Image Turbo 为基础模型（较旧的配置使用 SDXL），以 bf16 训练。用 5 张照片、512 px、400 步（rank 16）训练出的角色 LoRA 约为 33 MB。
- **角色一致性。** 在图像、视频生成或音乐视频页面上选择一位 Cast 成员，或者让 Film Crew 的选角（Casting）角色来分配。静帧和关键帧用该角色的 LoRA 渲染，再由视频模型把这些关键帧做成动画，因此每个镜头都从同一个角色 LoRA 生成的画面开始。
- **导入在别处训练的 LoRA。** 把来自 Ostris AI-Toolkit、kohya 或 diffusers/PEFT 的 `.safetensors` LoRA 关联到某个 Cast 成员；支持 Z-Image Turbo 和 FLUX.1 Dev 的权重布局，存储前会检查其中的键布局。
- **视频 LoRA。** 通过 Hugging Face URL 为它训练时所用的模型添加视频 LoRA，然后在视频生成器中选用；它会加载到 ComfyUI 中的 Wan 2.2、LTX、HunyuanVideo 或 MiniMax H3 工作流。目录中提供加速 LoRA：MiniMax H3 的 8 步和 4 步 turbo 配置，以及 Wan 2.2 14B 的实验性 4 步 Lightning 配置。
- **图像 LoRA** 同样从 Hugging Face 添加，并且只为与之匹配的模型提供。

### <a id="images-and-upscaling"></a>图像与超分辨率

- **图像生成**：支持 Z-Image、FLUX.1、FLUX 3 Klein、Krea 2、MOSS-Image、Qwen-Image 2.1、SDXL、Sana Sprint 以及 Stable Diffusion 1.5 微调模型，可从提示词列表或 CSV 批量运行，并提供人体结构控制。Qwen-Image 2.1 仅许可非商业用途。
- **新场景，同一张脸**：在图像编辑页面上，最多使用同一个人的三张照片，每张都要经过人脸检查和同意确认，结果会给出实测的相似度分数，还可以把这张脸换到群像中的某一个人身上。
- **按指令修图**（Qwen-Image-Edit、FLUX.1 Kontext）、局部重绘、外扩和背景移除，可以在图像页面中进行，也可以直接在对话中完成。
- **通过 URL 添加任意 Hugging Face 模型**（checkpoint 或 LoRA）。
- **4K 和 8K 超分辨率**：在 GPU 上运行，共九个模型。默认使用 4x Foolhardy Remacri，HAT-L、4x-UltraSharp 以及针对动漫调优的 Real-ESRGAN 变体可在超分辨率页面安装；支持两遍模式、FP16/BF16（可选 `torch.compile`）、逐帧视频超分，以及可选的监视文件夹。模型表见 [CAPABILITIES.md](CAPABILITIES.md#gpu-image--video-upscaling)。

### <a id="music-sound-and-voice"></a>音乐、音效与语音

Audio Foundry 插件运行三个音频后端，并共享 GPU 仲裁，因此它们不会互相干扰，也不会和 Ollama 争抢显存。

- **音乐：** ACE-Step v1（3.5B）可以创作带人声的完整歌曲，或者纯音乐。选择曲风、情绪和乐器标签；点击风格框旁的魔杖，它会把这些标签和你的普通英文描述改写成 ACE-Step 的标签词汇，直接写进框里。ACE-Step 1.5 是可选安装项。它的 Polish 步骤会原样保留你写的歌词，并补全速度、调性、拍号、语言和时长。描述声音的风格会原样交给模型，因此同样的请求每次都会得到同样的结果；如果风格写的是一首歌、一部电影或一位艺人的名字，或是一个请求，它会被改写成对这种声音的描述，你可以在生成前阅读并修改；关闭 Polish 时，它们会直接交给模型，相同的种子会生成逐位（bit for bit）相同的歌曲。如果你想让 ACE-Step 自己的规划器来写歌词，它仍在高级设置中。带歌词的歌曲默认用英语演唱，除非歌词或风格是其他语言（例如 “sung in Spanish”），或者你在“语言”选项中另选一种。MiniMax Music 3 是第二个可选安装项，通过 ComfyUI 运行：根据描述和带标签的歌词生成带人声的歌曲，最长约 5 分钟。
- **FX Lab：** 使用 Stable Audio Open 生成音效和简短的环境音片段。
- **神经网络语音：** Chatterbox 是主要的文本转语音引擎，Kokoro 作为快速后备，Piper 用于旁白。用于对话朗读、在对话中说出来的语句（“把这句话念出来”）、视频配音和语音对话。
- **声音克隆：** 需主动开启，并且在创建或使用任何克隆之前都会弹出明确的同意确认。参考音频始终由你掌控，不会从偶然录到的音频中克隆声音。
- **语音对话：** 本地 Whisper 语音转文本，整个应用共用一个麦克风，免手动对话，每条对话回复都有朗读按钮。
- 生成的音频会在应用内的播放器中打开。

### <a id="directors-film-crew-music-videos-and-the-editor"></a>导演类功能：Film Crew、音乐视频与编辑器

<p align="center"><img src="docs/media/readme/film.gif" width="100%" alt="一部完成的 Film Crew 短片正在播放，随后显示它的流水线和已批准的分镜"></p>

**Film Crew。** 一句话梗概变成剧本、演员阵容、由你逐个镜头批准的分镜，以及一部完成的短片。

**Film Crew** 通过五个角色把一句话的创意变成成片，并在选角和分镜两个环节设置人工检查点（[第 9 集](https://www.youtube.com/watch?v=sq104u9N4Qg)）：

| 角色 | 职责 |
|------|--------------|
| **Screenwriter**（编剧） | 根据梗概撰写剧本和分场 |
| **Casting**（选角） | 把角色分配给演员库中的 LoRA，或分配给预置角色 |
| **Cinematographer**（摄影指导） | 制定包含运镜、构图和镜头选择的镜头清单 |
| **Storyboard**（分镜） | 为每个镜头生成关键帧图像 |
| **Editor**（剪辑） | 把生成的片段剪辑成最终的视频 |

**按节拍剪辑的音乐视频**（[第 8 集](https://www.youtube.com/watch?v=l2LqKA9GQDc)）。给它一首歌、一个风格提示词和一段简短的叙事。Guaardvark 会分析速度和节拍，为每个剪切点写一个不同的提示词，为每个剪切点渲染一张分镜静帧（可选用角色 LoRA 保持人物身份），并在把任何 GPU 时间花在视频上之前停下来等你批准。然后它用图生视频模型让每张静帧动起来，再把片段拼接得恰好落在节拍上，并用 RIFE 补帧让运动更流畅。拼接使用 Shotcut 的 `melt`（配置见 [`plugins/video_editor/README.md`](plugins/video_editor/README.md)）。

**视频编辑器。** 把片段拖进素材箱，选一首歌，然后点击 Plan：Art Director（艺术指导）会编排剪辑，你可以用导演备注进行调整，Render 会写出一个 MLT 项目和一个 MP4，支持撤销和键盘快捷键。另有一个独立的文字叠加工具，通过 `ffmpeg drawtext` 在九个位置放置字幕。

## <a id="self-improvement-system-map-and-code-intelligence"></a>自我优化、系统地图与代码智能

<p align="center"><img src="docs/media/readme/map.gif" width="100%" alt="系统地图逐层点亮代码库，放大查看模块，按名称查找模块，并跳转到一个发现项"></p>

**系统地图。** 每个模块都根据真实的 import 关系绘制：点亮某一层，查找某个模块，从一个发现项直接跳到对应的代码。

- **自我优化。** Guaardvark 会运行自己的测试，派一个代码智能体阅读失败信息和源码，起草修复、验证修复，并把它作为待处理修复暂存起来等你审核；自动应用修复默认关闭，除非你开启。三种模式：定时（每六小时一次）、响应式（服务器反复报错之后）和定向（你交给它的任务）。代码库锁可以阻止一切修改，它学到的东西可以通过 Interconnector 共享给你的其他机器（[第 11 集](https://www.youtube.com/watch?v=RuduOwfy2fI)）。
- **自我分析与自我修改。** 关于 Guaardvark 自身的问题（“种子输入框把值存在哪里？”）会从系统地图入手：最可能相关的文件、按名称读取的函数、它们的调用方和测试。答案中的每个 `file:line` 都会与文件核对。对自身代码的修改会先做规划，把要改动的文件复制到一个还原点，运行语法检查、导入检查以及覆盖这些文件的测试，任何一项失败就把文件恢复原状。还原按钮在对话卡片和自我优化页面上都有。
- **系统地图。** 一张力导向的星图，展示检出代码中的每个 Python 和 JavaScript 模块，依据真实的 import 关系绘制，带有生命周期标签（active、dormant、auto-loaded、test、script、config）以及排好序的发现项；你可以把发现项交给自我优化智能体，由它暂存一个修复方案供你审核。可以在对话中或通过 MCP 用 `system_map_query` 询问代码，也可以用 `/sysmap <question>`：某个功能在哪里、谁调用了某个函数、哪些模块依赖某个模块、修改之后该运行哪些测试（[第 14 集](https://www.youtube.com/watch?v=yEy1tVKxsF0)）。
- **代码智能。** 带标签页和助手面板的 Monaco 代码编辑器、仓库地图、依赖图和 AST 感知搜索（`get_repository_map`、`read_ast_node`、`search_code`，也可通过 MCP 使用）。所有由 AI 写入代码的操作都要经过同一个经过验证的精确替换关口，并受代码库锁保护。

## <a id="privacy-and-safety"></a>隐私与安全

- **默认本地。** 你的数据、模型、LoRA 和生成的媒体都留在你的机器上，除非你选择把它们发出去。每条出站路径都声明在 [`scripts/inbound_guard/egress.json`](scripts/inbound_guard/egress.json) 中，在某个设置或某个人开启之前都处于关闭状态：模型只在你安装它、或首次使用一个尚未下载到本地的模型时才下载，网络访问是设置中的一个开关，默认关闭。
- **可离线使用。** 模型下载完成后，对话、RAG、智能体和生成都无需联网，Swarm 还有专门的飞行模式（Flight Mode）。
- **审批。** 发布内容、外联草稿和被暂扣的代码修改都在审批页面上等待处理，各占一个标签页。
- **对话模型能访问什么。** 模型编写的 Python 和 JavaScript 在无网络的环境中运行（在 Linux 上位于 bubblewrap 网络命名空间中；无法创建该命名空间时就不运行），除非 **设置 → 对话** 中的“网络访问”及其“+ 运行代码”选项都已开启；关闭网络访问或触发紧急停止开关，也会同时关闭这个选项。网页抓取只会访问对话中提到的网站，或在该对话中进行的搜索所返回的网站。凡是指向外部主机、导入托管 AI 客户端或关闭 TLS 校验的自我修改，每次都会显示审批卡片。
- **MCP 默认拒绝。** 桌面、智能体控制、shell、浏览器和测试工具默认对 MCP 客户端隐藏，除非你把它们加入允许列表。
- **签名发布。** 发布标签用硬件安全密钥签名，`install.sh` 和更新程序只有在签名与 [`packaging/release-signers`](packaging/release-signers) 核对通过时才会安装该发布版本。要自己检查某个标签，可以对该文件中的密钥运行 `ssh-keygen -lf`，并与以下指纹比对：
  - `SHA256:PRbR9/FdWP02esftH0rGbJD56mzuyPQ562fees1/q6E`（发布密钥 A，ED25519-SK）
  - `SHA256:GStyjsg0Pf0kgpWKzOEX+HgtQUMlGrFx61n6s/tqpS0`（发布密钥 B，ECDSA-SK）
- **入站守卫。** [`scripts/check_inbound.py`](scripts/check_inbound.py) 会在代码合入之前阅读代码，无论是在拉取请求中还是在产品内部；在 Enforce 模式下，它会把有风险的修改暂扣下来，等人来审阅。
- **Uncle Claude** 是一个可选的第二意见与代码审查工具，它会调用 Anthropic 的 API。环境中没有 `ANTHROPIC_API_KEY` 时，它不会发送任何内容。有密钥时，它只在你启动它时运行，除非你修改以下两项设置之一：
  - **由你启动时：** 在对话中输入 `/claude …` 会发送这条消息和最近 10 条消息；“测试连接”会发送一行固定的测试文本；你请求的建议会发送你的 GPU 显存数据；智能体应你的要求所做的代码修改，会以文件摘录（最多 3,000 个字符）加 diff 的形式送审。
  - **Escalation: Always**（设置中，默认关闭）：每条对话消息和最近 10 轮对话都会发送给 Anthropic，Claude 的回答会取代本地回答。
  - **定时发送**（设置 → Uncle Claude，默认关闭）：每天两次的建议（时间、节点 id、GPU 名称和显存），以及对自我优化循环自行做出的修改的审查（源码摘录和 diff）。
  - 审查永远不会应用任何内容；暂存的修复仍然等你处理。用量按每月 token 预算计算。

报告漏洞请见 [SECURITY.md](SECURITY.md)。

## <a id="more-built-in"></a>更多内置功能

<p align="center"><img src="docs/media/readme/memory.gif" width="100%" alt="让对话记住品牌配色，新对话仍能回忆起来，智能体记忆页面上显示已保存的记忆，然后是规则页面"></p>

**记忆与规则。** 只要说一次“记住这个”，新的对话也仍然知道。每条记忆都会列出类型、来源和标签，可以编辑或删除。

- **受监督的外联推广。** 根据帖子本身和你撰写的推介说明（pitch sheet），为 Reddit、YouTube、Discord 和 Facebook 上的帖子起草回复，进入队列前先按相关性打分，在你批准之前不会发布任何内容。已批准的 Reddit、YouTube 和 Facebook 帖子会进入队列自动逐条发出，通过智能体的浏览器，或者通过 YouTube 官方 API 发到你连接的频道。具备紧急停止开关、按平台的频率限制和 JSONL 审计记录。
- **文件与项目。** 桌面风格的文件管理器（文件夹以窗口形式打开、拖放、右键菜单），客户、项目、网站和笔记相互关联并递归索引。文件以流式方式送入浏览器自带的播放器和查看器，因此视频无需安装解码器包即可播放，PDF 在下载完成前就开始渲染。
- **规则、提示词、经验与记忆。** 可移植的规则包、从一次成功运行中教会智能体的经验（lessons），以及跨对话保留的“记住……”笔记。
- **社交发布。** 连接 Bluesky、Discord、LinkedIn、Mastodon、Telegram 和 YouTube 账号；帖子会等你批准，可以先编辑，也可以定时发布。
- **Discord 机器人**插件，可针对你自己的安装进行对话、用 `/imagine` 生成图像和搜索；对于存有私密数据的安装，提供公开模式。
- **WordPress**（需主动开启）：从你的网站拉取页面和文章，批量生成内容，再推送回去。
- **多机 Interconnector。** 主节点与客户端节点，带审批关口、代码与数据同步，以及共享的经验。
- **运维。** 任务与调度（Celery beat）、感知数据库模式的备份与恢复、实时 GPU 和 CPU 监控，以及 11 个带健康检查的官方插件和一个 GPU 显存编排器。

<details>
<summary>受监督的外联推广如何运作</summary>

1. **发现。** 智能体从你粘贴的 URL 或平台入口（已订阅的 subreddit、Discord 频道、Facebook 群组）寻找目标帖子。
2. **上下文。** 对每个候选帖子，它会抓取正文和热门评论：Reddit 通过其 JSON API，Discord 和 Facebook 通过智能体已登录的 Firefox 会话；页面选择器失效时，会回退到视觉模型。
3. **起草。** 你的本地模型根据帖子和你的推介说明（`data/agent/PITCH.md`）撰写回复，并由一个可配置的人设来塑造（语气、专业领域、引用风格、绝对不能说的话）。
4. **评分。** 每份草稿都按相关性和质量评分标准打分，低于阈值的直接丢弃。像“好帖！”这样空泛的回复过不了这一关。
5. **审核。** 草稿进入队列。没有你的批准，什么都不会发布，而且没有任何设置可以改变这一点。
6. **发布。** 批准后的 Discord 回复通过 Discord 机器人发出。已批准的 Reddit 评论和链接帖，以及 Facebook 评论，会进入发布队列，通过智能体已登录的浏览器自动发出：先批准的先发，一次一条，受频率限制，不需要点击，也不需要守着看（想看的话，智能体界面会显示每一次发布）。YouTube 评论的流程相同，除非你在“社交账号”中连接一个频道并为它开启评论；这时队列会通过 YouTube 官方 API 发送评论，不涉及浏览器。审批页面上的 **立即发布**（Post now）可以让某一条草稿插队先发；在提交步骤之前拒绝草稿或停止发布，它就不会发出。Reddit 和 Facebook 的发布器每一步都会读取页面：确认浏览器仍停留在已批准的帖子上，提交前从输入框中把文本读回来核对，并且只有帖子确实出现在页面上时才算发布成功。在对话中使用 `/outreach …` 或运行 `guaardvark outreach "…"` 会执行侦察和起草；发布仍然需要你的批准。不提供 X 和 LinkedIn：两者都禁止用浏览器自动化操作账号。

安全：全系统的紧急停止开关可以中途停止所有流水线；每次发布都需要人工批准；每个平台每 30 分钟最多发布一条；每一次侦察、起草、评分、批准、拒绝、发布和失败都记录在 JSONL 审计记录中。界面中提供手动起草模式，以及针对单个平台或 subreddit 的按需运行。

</details>

## <a id="how-guaardvark-compares"></a>Guaardvark 与同类工具的比较

本地 AI 生态中，每个细分领域都有出色的工具：对话界面、RAG 工作区、节点图媒体流水线、编码智能体、助手网关。Guaardvark 的思路不同：**在一张 GPU 上装一次，就是整个工作室**，由一个 GPU 编排器统一仲裁所有任务。

| 能力 | 对话界面 | RAG 应用 | 节点图工具 | 编码智能体 | 助手网关 | **Guaardvark** |
|---|:---:|:---:|:---:|:---:|:---:|:---|
| 本地对话 + RAG | 核心 | 核心 | — | — | 通过工具 | 核心（[Ep 3](https://www.youtube.com/watch?v=pT_J93qTCL0)） |
| 媒体制作（视频 · 图像 · 音乐 · 语音） | — | — | 图像/视频节点图 | — | 通过接入的工具 | 核心，带导演引擎（[Eps 5–9](https://www.youtube.com/playlist?list=PLYycooXIy1Qs)） |
| 在真实桌面上工作的智能体 | — | — | — | — | 浏览器/工具调用 | 核心（[Ep 4](https://www.youtube.com/watch?v=oMFCPXrxd_M)） |
| 并行编码集群 | — | — | — | 通常只有一个智能体 | — | 最多 20 个，运行在 git worktree 中 |
| 有人工关口把关的自我优化 | — | — | — | — | — | 核心（[Ep 11](https://www.youtube.com/watch?v=RuduOwfy2fI)） |
| 单 GPU 资源仲裁 | — | — | — | — | — | 核心（[Ep 12](https://www.youtube.com/watch?v=A1-_ykcHOhQ)） |
| 集成与插件 | 不一 | 不一 | **极其丰富** | 持续增加 | **极其丰富** | 11 个官方插件，外加双向 MCP |
| 托管或移动端选项 | 常见 | 常见 | 常见 | 常见 | 常见 | [Android 应用](#android-app)，连接你自己的机器；有意不提供托管版本 |

*各列描述的是每一类工具的典型形态，而非某个具体项目；有些项目在某些方面超出了其所属类别。*

如果你只需要其中一个细分领域，就用出色的专业工具：像 Open WebUI 这样的对话界面，像 ComfyUI 这样的节点图工具（Guaardvark 可以一键切换过去），像 AnythingLLM 这样的 RAG 工作区。Guaardvark 适合想把整个工作室装在一台机器上的人。

| | 云平台 | **Guaardvark** |
|---|---|---|
| **数据存放在哪里** | 他们的服务器 | 你的机器 |
| **按 token 或按分钟计费** | 一直在计费 | 没有。想通宵生成也可以。 |
| **内容政策** | 他们的规则 | 你的规则 |
| **自定义模型和 LoRA** | 他们开放什么就只能用什么 | Ollama 模型（包括你自己的 GGUF 文件）、你训练或从 Hugging Face 添加的 LoRA、多种嵌入模型可选 |
| **离线使用** | 否 | 是，模型下载完成后即可 |
| **智能体操作真实桌面** | 沙箱浏览器 | 在你的硬件上运行的真实 Ubuntu/XFCE |
| **并行智能体集群** | 按任务计费 | 最多 20 个并行；唯一的成本是电费 |
| **多机集群** | “请联系销售” | 内置：带审批关口的主节点/客户端架构 |

<details>
<summary>由智能体驱动的媒体工具横向对比（截至 2026 年 10 月）</summary>

一个较新的类别：由编码智能体来运行工作室。信息截至 2026 年 10 月，来自各项目自己的仓库或网站。

| | [OpenMontage](https://github.com/calesthio/OpenMontage) | [Nomi](https://github.com/aqm857886159/Nomi) | [Maestro](https://github.com/Blizaine/Maestro) | [Comfy MCP](https://github.com/Comfy-Org/comfy-mcp) | [Promptus](https://promptus.ai) / [LocalForge](https://offlinecreator.com) / [SimpliGen](https://www.simpligen.io) | **Guaardvark** |
|---|---|---|---|---|---|---|
| 是什么 | 智能体式视频制作系统：12 条流水线和 100 多个工具，由你的编码助手驱动 | 带 24 个 MCP 工具的桌面 AI 视频工作台 | 本地视频、图像、音乐和语音工作室，带 Director 模式和时间线编辑器 | Comfy Org 官方的 MCP 服务器：本地版（beta，40 个工具）和 Comfy Cloud | 一键式图像和视频应用，一次性付费约 $32–$97 | 完整的工作室，由你的智能体、CLI 或 Studio 界面驱动 |
| 生成在哪里运行 | 云端 API，或本地模型（Wan、Hunyuan、LTX、Stable Diffusion），无需 API 密钥 | 你本地的 ComfyUI 或云服务商 | 本地（基于 WanGP） | 你的 ComfyUI，或订阅制的 Comfy Cloud | 本地；Promptus 和 SimpliGen 也出售云端额度 | 本地 |
| 由什么智能体驱动 | 技能、指令文件和 CLI（Claude Code、Cursor、Codex、Copilot、Windsurf） | MCP（Claude Code、Codex、Cursor） | 应用内的本地 LLM 规划器 | MCP：运行工作流、安装节点、下载模型、管理 ComfyUI | — | MCP（50 多个工具）、16 个技能、CLI，以及内置的智能体大脑 |
| 音乐、语音、声音克隆 | 音乐通过云服务；语音在本地（Piper）或云端 | 通过兼容 OpenAI 的接口或云端接口进行语音配音 | 音乐（ACE-Step、MiniMax-Music3、YuE2）、语音、声音克隆 | 通过 ComfyUI 节点（ACE-Step 音乐；语音通过合作方或社区节点） | Promptus 为其即将推出的本地应用列出了音乐功能 | ACE-Step 歌曲、Stable Audio Open 音效、三个 TTS 引擎、需经同意的声音克隆 |
| 摄制组、导演、分镜 | 流水线、分镜审批关口、实时看板、导演技能 | 分镜、用于摆放角色和摄像机的 3D 导演、时间线 | Director 模式、多轨编辑器 | 工作流模板 | — | 五角色 Film Crew、按节拍剪辑的音乐视频导演、视频编辑器 |
| 编码集群、屏幕智能体、外联推广、RAG | — | — | — | — | — | 内置 |
| LoRA、超分辨率、Hugging Face 模型 | Real-ESRGAN 超分辨率 | ComfyUI LoRA 选择器、超分输入 | CivitAI LoRA 浏览器、音乐风格训练、超分辨率、Hugging Face 下载 | 从 Hugging Face 或 CivitAI URL 下载模型和 LoRA；超分工作流 | — | LoRA 训练（角色、场景、道具）与导入、视频和图像 LoRA、超分辨率、从 Hugging Face URL 添加模型和 LoRA |
| 操作系统 | macOS、Linux、Windows | macOS、Windows | Windows、Linux；NVIDIA；通过 Pinokio | macOS、Linux、Windows | Windows（三者均支持）、macOS（Promptus、LocalForge）、Linux（LocalForge） | Linux；通过 WSL2 支持 Windows 11（NVIDIA）；Apple Silicon 部分支持（Metal） |
| 许可证 | AGPL-3.0 | AGPL-3.0 | WanGP Non-Commercial | AGPL-3.0 或商业许可 | 专有 | MIT |

*“—” 表示该项目自己的文档中没有列出。每个单元格都可以在所链接的仓库或网站上核实；欢迎通过 issue 提出更正。*

</details>

## <a id="watch-it-work"></a>看它实际运行

真实系统完成真实工作的简短录屏，由它自己的本地语音引擎配音解说。**[观看完整播放列表](https://www.youtube.com/playlist?list=PLYycooXIy1Qs)。**

**In motion**（[观看，0:43](https://www.youtube.com/watch?v=uzMIYsmd9Fg)）：卡片工作区、与文件对话、Video Gen 和 Film Crew，在同一台机器上录制，并配上歌曲 “One Machine” 剪辑而成（这首歌是用 Suno 制作的）。

| 集数 | 内容 |
|---|---|
| [**21 · 五个编码智能体，一个工作室**](https://www.youtube.com/watch?v=VScsEFn6ZoY)（2:45） | 运行本地模型的 opencode、Codex、Cursor、Grok 和 Antigravity 各自使用 Guaardvark 的 MCP 工具；每张图片、每个片段、每首歌和每段语音都在本地机器上生成 |
| [**20 · 在命令行中使用整个工作室**](https://www.youtube.com/watch?v=Z3nXVtfdlSI)（4:14） | 一个命令搞定一切：用自然语言提出请求、按需启动引擎、根据你自己的文件回答、带真实分数的搜索、在终端中显示图像、从文件批量运行、视频、语音、一首歌，以及交给其他 AI 智能体使用的 53 个工具 |
| [**19 · 2.9 版的全部新功能**](https://www.youtube.com/watch?v=RSFDHY39lwI)（3:50） | 能教会它的点赞、替你阅读网页、在对话中使用 MCP 工具、在对话中修图、自带声音的视频 |
| [**16 · 适用于任何客户端的 MCP**](https://www.youtube.com/watch?v=1qc6GZBLy5k) | 把 Guaardvark 接入任何 MCP 客户端 |
| [**14 · 一张包罗一切的地图**](https://www.youtube.com/watch?v=yEy1tVKxsF0) | 每个模块都根据真实的 import 关系绘制；发现项自带修复方案 |
| [**13 · 新的入口**](https://www.youtube.com/watch?v=3-3XHJHHVmA) | Workspaces 栏，以及第一个系列之后的所有新功能 |
| [**12 · 指挥中心**](https://www.youtube.com/watch?v=A1-_ykcHOhQ) | 看到一切，管控一切，随时终止一切 |
| [**11 · 自我修复**](https://www.youtube.com/watch?v=RuduOwfy2fI) | 它修复自己的代码，并由你掌控的关口把关 |
| [**9 · Film Crew**](https://www.youtube.com/watch?v=sq104u9N4Qg) | 剧本、选角、分镜、剪辑 |
| [**8 · 音乐视频**](https://www.youtube.com/watch?v=l2LqKA9GQDc) | 放入一首歌，得到一部影片 |
| [**7 · 声音克隆**](https://www.youtube.com/watch?v=BXlm7p-SxtU) | 需经同意，并会自我检查 |
| [**6 · 视频生成**](https://www.youtube.com/watch?v=9rae9IJhXow) | 七个模型，一张 GPU |
| [**5 · 图像生成**](https://www.youtube.com/watch?v=s9I_0gD9Iko) | 一个提示词，一整个故事 |
| [**4 · 屏幕智能体**](https://www.youtube.com/watch?v=oMFCPXrxd_M) | 拥有自己的桌面、眼睛和双手 |
| [**3 · 文件桌面**](https://www.youtube.com/watch?v=pT_J93qTCL0) | 你的文件有了自己的桌面，外加展示过程的 RAG |
| [**2 · 对话大脑**](https://www.youtube.com/watch?v=5HcSAf96j_M) | 一个对话框，三种速度 |

**按节拍剪辑的音乐视频**（[观看短视频](https://www.youtube.com/shorts/rh0LJRK_jAM)）：一个风格提示词加一段简短叙事，然后开跑。Guaardvark 写出了每个镜头的提示词，生成了分镜，渲染了片段，并按照它在歌曲中检测到的节拍完成剪辑。（故障效果是之后在 Shotcut 中加上的，这首歌是用 Suno 制作的。）

更多截图见 [guaardvark.com](https://guaardvark.com)。

---

## <a id="requirements"></a>系统要求

| 依赖 | 版本 | 备注 |
|-----------|---------|-------|
| Python | 仅限 3.12 | 后端。暂不支持 3.13/3.14：机器学习依赖栈（numpy<2.0、mediapipe、basicsr/gfpgan）还没有对应的 wheel。`./start.sh` 会为你安装 3.12。 |
| Node.js | 20.19+ 或 22.12+ | 前端构建（Vite 8）。在 Linux 上，如果系统自带的版本较旧，`start.sh` 会把 Node 26 LTS 安装到 `~/.local/node`。 |
| PostgreSQL | 14+ | 自动安装 |
| Redis | 5.0+ | 自动安装 |
| Ollama | 最新版 | 本地 LLM 推理 |
| CUDA GPU | 8 GB+ 显存 | 视频生成推荐 16 GB |

**你的机器属于哪个档位？** **[docs/HARDWARE.md](docs/HARDWARE.md)** 说明了纯 CPU、8–12 GB、16 GB 设计目标以及 24 GB 以上富余显存时分别能运行什么。

| 功能 | 最低 | 推荐 |
|---------|---------|-------------|
| 对话 + RAG | 4 GB | 8 GB |
| 图像生成 | 6 GB | 12 GB |
| Wan 2.2 5B 视频 | 6 GB* | 12 GB |
| Wan 2.2 14B 图生视频 | 8 GB* | 16 GB |
| Wan 2.2 14B 文生视频 | 16 GB | 16 GB |
| CogVideoX-5B 视频 | 16 GB | 20 GB |
| 超分辨率 | 0.5 GB | 2–4 GB |

\* 低于 12 GB（5B）和 16 GB（14B 图生视频）时，显卡放不下的权重会留在系统内存中，在采样时流经显卡。这两个下限是在一张 16 GB 显卡上测得的：另一个进程占住了显存，只留下 6 GB 或 8 GB，系统内存为 59 GB；尚未在真正的 6 GB 或 8 GB 显卡上测试。其他所有视频系列都需要 16 GB 级别的显卡；见 [docs/HARDWARE.md](docs/HARDWARE.md)。

**平台。** 主要目标是配一张 NVIDIA 显卡的 Linux。支持 Apple Silicon，GPU 功能正通过 Metal 陆续提供（目前可用的功能见 [INSTALL.md](INSTALL.md#install-macos-apple-silicon)）。Windows 11 可以在 NVIDIA 显卡上通过 WSL2 或 Docker Desktop 运行（[INSTALL.md](INSTALL.md#install-windows-11-through-wsl2)）。Linux 上的 AMD Radeon 显卡可以运行已发布的 ROCm 镜像 `guaardvark/guaardvark:latest-rocm`：在 RX 7900 XTX 上，它跑通了 27B 模型的对话、文档搜索、SDXL Turbo 图片生成和 Wan 2.2 14B 视频（[HARDWARE.md 中的 AMD 部分](docs/HARDWARE.md#amd-rocm)，[Podman Quadlet 配置](docker/quadlet/README.md)）。

## <a id="running-guaardvark"></a>运行 Guaardvark

### <a id="install-by-hand"></a>手动安装

```bash
git clone https://github.com/guaardvark/guaardvark.git
cd guaardvark
./start.sh
```

一行安装脚本做的是同样的事，克隆到 `~/guaardvark`（可用 `GUAARDVARK_HOME=/path` 覆盖）；再次运行它会更新已有的安装。首次运行会处理一切：Python 3.12、虚拟环境、Node 依赖、PostgreSQL、Redis、Ollama、Whisper.cpp、数据库迁移、前端构建以及所有服务。它会为配置 PostgreSQL 询问一次你的系统密码（在全新的 Linux 安装上，也可能用于安装 apt 软件包，可选）。

| 服务 | URL（默认值；`VITE_PORT` / `FLASK_PORT` 见 `.env`） |
|---------|-----|
| Web UI | http://localhost:5173 |
| API | http://localhost:5000（macOS：5055） |
| 健康检查 | http://localhost:5000/api/health（macOS：5055） |

```bash
./start.sh                    # Full startup with health checks
./start.sh --fast             # Reuse venv + node_modules as they are: no installs, no frontend build, no preflight
./start.sh --test             # Health diagnostics
./start.sh --plugins          # Start all enabled plugins
./start.sh --external-ollama  # You run Ollama yourself; never started or stopped by these scripts
./stop.sh                     # Stop Guaardvark (and only the Ollama that start.sh launched)
./stop.sh --keep-ollama       # Stop Guaardvark, leave Ollama running whoever started it
./stop.sh --all               # Also stop your own `ollama serve` and the systemd service
```

在运行 `./start.sh` 之前就已经在运行的 Ollama 会被直接接管而不是重启，并且在 `./stop.sh` 时继续运行。要让其中任一种策略永久生效，可以在 **设置 → 产品配置文件 → Ollama** 中切换开关，或者在 `.env` 中设置 `GUAARDVARK_OLLAMA_KEEP_RUNNING=1` / `GUAARDVARK_OLLAMA_EXTERNAL=1`。

### <a id="pick-a-profile"></a>选择配置文件

首次启动时会询问 Guaardvark 在这台机器上的用途。**创作者（Creator）**会列出媒体工作流（图像、视频、音频、Film Crew、LoRA、超分辨率），智能体、知识索引、外联推广和自动化依然安装着，只是不碍事；**工作站（Workstation）**则包含一切。两者都只是起点而非上限：可以在 设置 → 产品配置文件 中切换，或者运行 `./start.sh --profile creator`。详情见 [`backend/profiles/README.md`](backend/profiles/README.md)；如何构建你自己的发行版见 [`docs/EXTENSIONS.md`](docs/EXTENSIONS.md)。

### <a id="find-your-way-around"></a>熟悉界面

界面中的很多功能只需一次右键、拖动或按键即可触达：仪表盘卡片和大多数列表上的菜单，可以移动和调整大小的卡片，直接拖进“文件”的文件或拖进对话的图片，知道你当前在哪个页面的悬浮对话框，免手动语音，以及按 `?` 查看键盘快捷键。**[docs/interface.md](docs/interface.md)** 会逐一介绍。

### <a id="making-it-fast"></a>让它更快

对话和智能体的延迟取决于几项设置，除特别注明外都在**设置**中。默认值偏向于在你熟悉系统期间让过程可见；在你信任它之后，可以调整以下选项：

- **关闭思考模式。** 扩展推理（`/thinking`，或设置中的对话思考默认值）会给每一轮对话增加一段很长的思考过程。关闭后，简单的对话一两秒就能回答。
- **关闭开发者开关。** *RAG Debug*、*Verbose Logging* 和 *LLM Debug* 都会给每个请求增加额外的工作。
- **选定一个可靠的模型并一直用它。** 每次切换模型都会把权重从 GPU 中换出再重新加载。一个常驻显存的中等规模模型，胜过一个反复换入换出的更大模型。
- **留意显存上的“邻居”。** 渲染任务会等待显卡空闲，但占着显存的闲置服务（语音模型、图像流水线）会拖慢所有任务获得显卡的速度。插件页面会显示谁占用了什么。

## CLI

<p align="center"><img src="docs/media/readme/cli.gif" width="100%" alt="终端中的 guaardvark 命令：状态、带重排序分数的文档搜索、REPL 标志、来自已索引协议的回答，以及在终端中生成的图像"></p>

**`guaardvark` CLI。** 状态查看、带重排序分数的搜索、REPL、根据你的文件回答，以及直接在终端里绘制的图片。

```bash
pip install guaardvark
```

这个软件包就是 `guaardvark` 命令，基于 Typer、Rich 和 prompt_toolkit 构建（[第 20 集](https://www.youtube.com/watch?v=Z3nXVtfdlSI)有完整演示）。它会连接在配置端口上运行的后端，或者从通过 `GUAARDVARK_ROOT` 或当前目录找到的检出目录中用 `start.sh` 启动一个；如果找不到检出目录，它会停止并提示 “Guaardvark installation not found”。MCP 客户端可以在 pip 安装加上一个检出目录的情况下，用 `guaardvark mcp serve` 启动服务器。

```bash
guaardvark                              # Interactive REPL
guaardvark status                       # System dashboard
guaardvark chat "explain this codebase" # Chat with RAG context
guaardvark search "query"               # Semantic search
guaardvark files upload report.pdf      # Upload and index
guaardvark images generate "a brass telescope" --wait --save telescope.png
guaardvark plugins list                 # ComfyUI / Ollama / …
guaardvark gpu status                   # VRAM and owner lock
guaardvark mcp install --client cursor  # Wire Guaardvark into Cursor
guaardvark completion zsh               # Shell completion script
```

<details>
<summary>REPL 斜杠命令、主题和配置</summary>

```
/imagine <prompt>       Generate an image (inline preview in Kitty/iTerm)
/video <prompt>         Generate a video from text
/voice <text>           Text-to-speech (plays locally)
/agent [on|off|shot]    Screen-agent mode; shot = desktop screenshot
/web [images|chat]      Open the web UI on the real frontend port
/ingest <path>          Index files or directories for RAG
/plugins list|start     GPU / service plugins
/gpu status|release     VRAM and owner lock
/audio tts|music|sfx    Audio Foundry
/swarm run <prompt>     Parallel agents in worktrees
/lessons begin|end      Lesson pearls
/skills                 List SKILL.md files
/help [query]           Full command reference, or one command
```

Tab 补全在有无前导 `/` 时都可用；`/help imagine` 显示单个命令的说明；输入未知命令时会提示相近的命令。回复生成期间，状态行会显示正在做什么以及已经持续多久（`⠋ Searching the web… · 14s · esc to stop`）；管道输出和 `--json` 输出中从不显示它，`GUAARDVARK_NO_SPINNER=1` 也可以在终端中关闭它。

脚本化使用：`--json` 会在 stdout 上返回一个统一的信封结构，`{"status": "success", "data": …}` 或 `{"status": "error", "error": {"code", "message"}}`；不加该参数时，通过管道运行的命令会把错误写到 stderr。退出码：`0` 完成，`1` 错误，`2` 用法错误，`3` 无法连接服务器，`4` 未找到，`5` 未授权，`6` 任务失败或被取消，`7` 超时。

配置：`~/.guaardvark/cli.json`（仍会读取旧版的 `~/.llx/config.json`）。主题：`default`、`teal`、`musk`、`hacker`、`vader`、`guaardvark`、`blacktie`、`day`、`auto`。行数较少的终端会显示紧凑版的土豚横幅。

</details>

## <a id="architecture"></a>架构

<details>
<summary>各部分如何组合在一起</summary>

```
Browser / CLI (PyPI: guaardvark) / MCP Client (Claude Desktop, Cursor, etc.)
    | HTTP + WebSocket / stdio MCP
    v
Flask (about 100 API modules, auto-discovered) + Socket.IO
    |
    +-- AgentBrain (3-tier routing: Reflex → Instinct → Deliberation)
    |
Service Layer (many modules; plugin sidecars for heavy GPU work)
|-- Agent Executor (ReACT + 100+ registered tools + BrainState)
|-- Screen Control (See-Think-Act-Verify + live reasoning stream)
|-- RAG + Autoresearch + Entity extraction
|-- Self-Improvement (detect/fix/verify/broadcast + guardian)
|-- Generation (image/video/audio/voice/content)
|-- Swarm + Film Crew (isolated worktrees + 5-role pipeline)
|-- Servo + Vision Pipeline
|-- System Mapper / Repo intelligence (AST dependency graphs)
|-- GPU Memory Orchestrator + Plugin runner (CUDA sidecar safety)
\-- Interconnector (multi-machine sync + cluster)
    |
+---+---+---+---+---+
v   v   v   v   v   v
PostgreSQL  Redis  Ollama  Agent Display (:99, on-demand)  ComfyUI / Audio Foundry (plugins)
            Celery
```

- 许多组件（蓝图、工具注册表、插件）是在运行时发现或声明的；具体数量会随版本变化。
- `backend/mcp/config.py` 控制 MCP 服务器的默认拒绝策略。

**前端：** React 19 · Vite · Material UI v9 · Zustand · Monaco Editor · Socket.IO<br>
**核心模型与引擎：** Gemma4 / Llama 系列 / Moondream（视觉）· Z-Image / FLUX.1 / FLUX 3 Klein / Krea 2 / MOSS-Image / Qwen-Image 2.1 / SDXL · Wan 2.2 / LTX / HunyuanVideo / CogVideoX / PAN 2 / MiniMax H3 · ACE-Step / MiniMax Music 3 / Stable Audio Open / Chatterbox / Kokoro / Piper · Real-ESRGAN 系列 + HAT · Whisper

更多：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [智能体心智模型](docs/AGENT_MENTAL_MODEL.md)。

</details>

## <a id="roadmap"></a>路线图

**近期**
- 视频编辑器中可手动编辑的时间线：拖动调整顺序、每个剪切点单独设置转场，以及在剪辑计划中加入文字叠加。
- 每条流水线都能自行启动所需的服务（音乐视频、Film Crew、图像、音频），就像视频渲染已经会自动启动 ComfyUI 那样。
- 按模型大小设定记忆和上下文预算，以及基于嵌入向量的语义记忆召回。
- 在 X 上进行外联发布，并做端到端验证。
- 从音频工作室直接把歌曲发送到音乐视频页面。

**长期**
- 面向多机部署的集群仪表盘：机群、路由和实时节点状态。
- 面向 JavaScript 和 TypeScript 的 AST 级代码工具。
- 带同意确认和水印的歌声克隆。

**不在路线图上：** 默认上云，或以 SaaS 托管为主要使用方式。本地优先就是这个产品本身。

## <a id="faq"></a>常见问题

**Guaardvark 会把我的数据发送到别处吗？**
不会，除非你开启了某项功能。模型在本地运行，每条出站路径（模型下载、网页搜索、发帖、Discord 机器人、远程 Ollama）都声明在 [`egress.json`](scripts/inbound_guard/egress.json) 中，在某个设置或某个人启动它之前一直保持关闭。

**它能离线工作吗？**
可以，只要你用到的模型都已下载好。只有那些按设计就要访问其他服务的功能（例如网页搜索、发帖和 Discord 机器人）才需要联网。

**我需要什么硬件？**
配一张 NVIDIA GPU 的 Linux，或者通过 ROCm 镜像（`latest-rocm`）使用 AMD Radeon 显卡。对话、RAG、语音和编码集群可以纯 CPU 运行；8–12 GB 可以再加上向量 RAG、屏幕智能体、图像、超分辨率、音乐和 Wan 2.2 视频（5B 从 6 GB 起，14B 图生视频从 8 GB 起）；16 GB 显卡可以运行除两个较大 MiniMax H3 版本之外的所有视频模型。详情见 [docs/HARDWARE.md](docs/HARDWARE.md)。

**它能在 macOS 或 Windows 上运行吗？**
支持 Apple Silicon，GPU 功能正通过 Metal 陆续提供；见 [INSTALL.md](INSTALL.md#install-macos-apple-silicon)。Windows 11 可以在 NVIDIA 显卡上通过两种方式运行，两者都基于 WSL2（Windows 11 自带的 Linux 系统）：在 Ubuntu 中使用一行安装脚本（[INSTALL.md](INSTALL.md#install-windows-11-through-wsl2)），或者用 Docker Desktop 运行 Docker Hub 上的镜像（[INSTALL.md](INSTALL.md#alternative-docker-linux)）。在配备 RTX 5060 Ti 16 GB 的 Windows 11 家庭版上，这两种方式都在显卡上跑通了 Gemma 4 对话、Z-Image Turbo 图片生成和 Wan 2.2 5B 视频。

**能在 Claude Code、Cursor 或 Codex 中使用它吗？**
可以。用[快速开始](#quick-start)中的两行命令安装 Claude Code 插件，或者运行 `guaardvark mcp install`，把 MCP 服务器接入它找到的每个智能体客户端。见 [MCP 服务器、智能体技能与智能体插件](#mcp-server-agent-skills-and-agent-plugins)。

**它和 ComfyUI 或 Open WebUI 有什么不同？**
它们各自在一个细分领域里非常出色。Guaardvark 把对话、RAG、智能体、编码集群和整条媒体流水线放进一次安装中，共享一张 GPU；当你想用节点图时，它可以一键切换到 ComfyUI。见 [Guaardvark 与同类工具的比较](#how-guaardvark-compares)。

**它免费吗？**
是的。Guaardvark 基于 MIT 许可证开源，运行它除了你自己的硬件和电费之外没有任何成本。

---

## <a id="get-involved"></a>参与贡献

Guaardvark 是开源的（MIT），并且公开开发。无论你是想试试机器人、提交一个小 PR，还是报告它在你的机器上哪里出了问题，下面都是最短的路径。

### <a id="1-join-the-community"></a>1. 加入社区

| 渠道 | 内容 |
|-------|------|
| **Discord** | Discord 机器人以插件形式提供：把你的机器人 token 以 `DISCORD_BOT_TOKEN` 写入 `.env`（再把你服务器的 id 写为 `DISCORD_GUILD_ID`，斜杠命令就会立即出现），即可针对你自己的安装进行本地对话、用 `/imagine` 生成图像和搜索（见 `plugins/discord/`）。 |
| **[GitHub Issues](https://github.com/guaardvark/guaardvark/issues)** | 缺陷、功能需求和带标签的入门任务 |
| **[GitHub Discussions](https://github.com/guaardvark/guaardvark/discussions)** | 提问、想法和作品展示 |

### <a id="2-run-it"></a>2. 运行它

使用一行命令的[快速开始](#quick-start)或[手动安装](#install-by-hand)：Web UI → http://localhost:5173 · API → http://localhost:5000（macOS：5055）。<br>
详情：[INSTALL.md](INSTALL.md) · [智能体心智模型](docs/AGENT_MENTAL_MODEL.md) · 完整功能列表：[CAPABILITIES.md](CAPABILITIES.md)

### <a id="3-pick-a-good-first-issue"></a>3. 选一个适合新手的 issue

入门 issue 带有 [`good first issue`](https://github.com/guaardvark/guaardvark/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) 标签，每个都有验收标准和明确的**不在范围内**清单。如果当前没有开放的入门 issue，下面的安全区就是最好的起点。

我们力争在 **24–48 小时**内审阅认真提交的 PR。

### <a id="4-safe-vs-high-risk-contribution-zones"></a>4. 安全区与高风险贡献区

| 安全（很适合作为第一个 PR） | 请先询问 / 高风险 |
|------------------------|------------------------|
| 文档、INSTALL、心智模型指南 | 智能体循环、servo、视觉定位 |
| CLI 打磨与离线命令 | 自我优化的自动应用路径 |
| UI 文案、空状态、错误信息 | MCP 默认拒绝 / 安全策略 |
| 针对纯辅助函数的测试 | 核心 GPU fork/CUDA 插件运行器 |
| 带复现步骤和日志的缺陷报告 | 生产环境认证 / 凭据处理 |

智能体配方、规则与经验包、技能以及智能体指令文件由维护者编写；如果想要新的行为，请开一个 issue 描述它。完整的环境搭建、代码风格和 PR 要求见：**[CONTRIBUTING.md](CONTRIBUTING.md)**。

**使用 Guaardvark 的编码智能体**请从 [AGENTS.md](AGENTS.md) 及其操作约定 [AGENT_GUIDE.md](AGENT_GUIDE.md) 开始。**贡献者**，无论是人还是智能体，都请遵循 [CONTRIBUTING.md](CONTRIBUTING.md)；在产品内部，所有由 AI 写入代码的操作都要经过同一个经过验证的关口：`guarded_code_service.py::apply_exact_replacement`。

### <a id="5-other-ways-to-help-no-code-required"></a>5. 其他帮忙方式（无需写代码）

- 给仓库点个 Star，并分享一段简短的演示（屏幕智能体、Film Crew 或 Discord `/imagine`）
- 报告安装中遇到的麻烦，附上你的 GPU 型号和 `logs/` 中的日志（提 issue，或发邮件到 support@guaardvark.com）
- 提出你希望开箱即用的工作流

## <a id="support-the-project"></a>支持本项目

如果 Guaardvark 对你有用，你可以支持它的开发：

- [Ko-fi](https://ko-fi.com/albenze)（零手续费！）
- [GitHub Sponsors](https://github.com/sponsors/guaardvark)
- [PayPal](https://paypal.me/albenze)

如果你觉得它有意思，请给仓库点个 Star；这能帮助更多人发现它。

问题、安装故障或反馈：**support@guaardvark.com**。媒体、合作和商务：**info@guaardvark.com**。

---

## <a id="license"></a>许可证

[MIT License](LICENSE) — Copyright (c) 2025-2026 Dean Albenze

“Guaardvark”™ 和 Guaardvark 标志是 Dean Albenze 的商标。MIT 许可证覆盖的是代码，而不是名称；关于无需征得许可即可如何使用这个名称，见 [TRADEMARK.md](TRADEMARK.md)。

<!-- mcp-name: io.github.guaardvark/guaardvark -->
