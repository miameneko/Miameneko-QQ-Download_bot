# Bot-Download

基于 [NoneBot2](https://nonebot.dev/) 与 [OneBot v11](https://github.com/botuniverse/onebot-11) 的 QQ 视频下载机器人：监听群/私聊中的视频链接，自动下载并回传到 QQ。

---

## 用户侧（使用说明）

### 能做什么

- 图形界面配置 **NapCat 路径**、**允许的群号**，一键启动机器人与 NapCat。
- 自动识别消息中的视频链接并下载，完成后以视频消息或群文件形式发送（视 NapCat/QQ 能力而定）。
- 支持的平台关键词包括：**哔哩哔哩**（含 `b23.tv` 短链）、**小红书**、**YouTube**（含 `youtu.be`）、**X / Twitter** 等（具体以解析器支持为准）。

### 环境要求

- **Windows**（当前脚本中的代理检测、浏览器路径、ffmpeg 路径等按 Windows 场景编写）。
- **Python 3.8+**。
- 已安装并可在本机登录的 **[NapCat](https://github.com/NapNeko/NapCat)**（用于 QQ 协议与 OneBot 对接），需与 NoneBot 的 WebSocket 配置一致。
- 建议自备 **ffmpeg**（可将 `ffmpeg.exe` 置于项目内 `ffmpeg/bin/`，用于部分分轨合并；亦可使用系统 PATH 中的 ffmpeg）。

### 安装

1. 克隆仓库后进入项目根目录：

   ```bash
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. 复制示例配置并编辑：

   ```bash
   copy .env.example .env
   copy config.json.example config.json
   ```

3. 在 **`.env`** 中保持 `HOST`/`PORT` 与 NapCat 里配置的 NoneBot **正向 WebSocket** 地址一致。

4. 在 **`config.json`** 中填写 NapCat 可执行路径、允许的群号等。

5. 自行下载并配置 [NapCat](https://github.com/NapNeko/NapCat)，在 NapCat 中完成 QQ 登录。

### 运行

```bash
python main.py
```

### 在 QQ 里怎么用

| 场景 | 说明 |
|------|------|
| **群聊** | 将机器人拉入已在「允许的群号」中配置的群，发送包含视频页 **http(s) 链接** 的消息。 |
| **私聊** | 发送视频链接下载；另支持维护类命令。 |

**私聊命令（`main.py`）：** `/help`、`/cookies`、`/cookie`（状态）等。

### 可选文件

- **`cookies.txt`**：哔哩哔哩（支持 JSON 或 Netscape 格式）。
- **`youtube_cookies.txt`**：YouTube；可通过私聊 `/cookies` 导入。

### 注意事项

- 遵守各平台服务条款与版权规定。
- 视频体积受 QQ 限制；外网资源需合规网络环境。
- 勿将 **`config.json`、`.env`、cookies 文件** 提交到公开仓库。

---

## 开发侧

| 路径 | 说明 |
|------|------|
| `main.py` | 入口：GUI、NoneBot、私聊命令 |
| `plugins/video_download.py` | 群聊下载与上传 |
| `.env` | NoneBot 驱动与端口（从 `.env.example` 复制） |
| `config.json` | 从 `config.json.example` 复制 |

依赖见 **`requirements.txt`**。

### 许可证

MIT License
