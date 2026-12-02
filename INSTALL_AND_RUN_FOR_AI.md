# 给 AI Agent 的一键安装与使用指南（AI 必读）

当用户把本仓库（`shortvideo-toolkit-mcp`）交给并要求「**安装这个短视频工具包 / MCP / Skill**」时，请按以下 3 步全自动完成，无需让用户手工复制配置：

---

## 第 1 步：一键安装并完成 MCP 自检

在仓库根目录直接执行：
```bash
python install.py
```

- 如果用户明确需要「**4×4 审片拼图**」或「**yt-dlp 兜底下载**」，追加参数：
  ```bash
  python install.py --with-pillow --with-ytdlp
  ```
- 如果用户明确需要「**单视频 AI 抠图换背景裂变**」，追加参数：
  ```bash
  python install.py --with-matting
  ```
- 如需自动写入当前客户端的 MCP 配置文件，可追加 `--mcp-config <配置文件路径>`；否则直接使用 `install.py` 打印出的 `mcpServers` JSON 片段完成注册。

脚本会自动：
1. 将独立可运行的 `shortvideo-toolkit` 技能及全部源码安装到目标 Agent 技能目录；
2. 对 `mcp_server.py` 执行真实 JSON-RPC `initialize` → `tools/list` → `tools/call(check_environment)` 冒烟测试；
3. 输出本机就绪能力与缺失可选组件的一行安装建议。

---

## 第 2 步：加载技能并核对本机环境

安装完成后，读取已安装的 `SKILL.md`，并根据用户意图调用对应 MCP 工具（或直接运行 `cli.py`）：

- **环境体检**：`check_environment` / `python cli.py doctor`
- **无水印批量下载 TikTok**：`tiktok_download` / `python cli.py download --url ... --out-dir ...`
- **批量清洗分仓杂乱视频**：`clip_wash` / `python cli.py wash --src-dir ... --out-dir ...`
- **单视频 AI 抠图换背景裂变**：`video_matting` / `python cli.py matting --src ... --bg-dir ... --out-dir ...`

---

## 第 3 步：开跑前提醒

- 清洗素材默认采用 `action="copy"`（不破坏原文件）；除非用户明确要求，不要使用 `move`。
- 做长视频抠图换背景时，建议先用 `max_frames=24` 快速渲染 1 秒样片查看 `<视频名>_matting_preview.jpg` 确认边缘效果，再跑全片。
- 如果用户环境尚未安装 `ffmpeg`/`ffprobe`，提示用户一行安装（Windows：`winget install Gyan.FFmpeg`；macOS：`brew install ffmpeg`；Ubuntu：`sudo apt install ffmpeg`）。
