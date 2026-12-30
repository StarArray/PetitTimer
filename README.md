# 种星时间 · PetitTimer

> 种星人的时间搭档 —— 本地《星布谷地》游玩时长统计小工具（非官方粉丝作品）

<p align="center">
  <img src="web/media/app-icon-256.png" width="140" alt="种星时间图标" />
</p>

## 下载使用

[Releases](https://github.com/StarArray/PetitTimer/releases/latest) |
[蓝奏云](https://wwbrk.lanzoue.com/irbLa4l9yfyd)密码:g8h6|
[百度云](https://pan.baidu.com/s/1kQDZGrkvUVjZapsRL01X5A?pwd=b9h9)提取码: b9h9

1. 完整解压到一个固定文件夹（不要直接在压缩包预览里运行）；
2. 双击 `种星时间.exe` 即可使用，**不需要安装 Python 或任何运行库**（Win10 / Win11 64 位）；
3. 首次运行会自动在桌面创建「种星时间」快捷方式。

> 默认按需运行：关掉窗口约 25 秒后后台自动退出；只有在设置里主动打开「开机自动后台统计」才会常驻。

## 功能

- **这三天玩了多少**：今天 / 昨天 / 前天时长，按自然日 0 点切分，跨零点也精确；同时给出“整段归启动日”口径
- **每日目标进度**：自定义每日时长目标（0.5–24 小时），带进度条和提示
- **游玩节律**：7 / 14 / 30 天柱状图（含每日目标红线）、三日时间轴
- **星野日历**：每日游玩热度热力图
- **明细账本**：每次启动与退出记录，支持导出 CSV
- **设置偏好**：每日时长目标、短暂退出重进合并间隔、开机自启等

### 数据说明

- 游玩时长**全部实时解析本机游戏日志**（`%USERPROFILE%\AppData\LocalLow\miHoYo\星布谷地`），不存数据库、不联网、不上传；
- `data/settings.json` 只保存两个个人偏好（每日目标分钟数、合并间隔秒数）；
- 自动适配不同电脑的用户名；日志目录特殊时可在 exe 旁新建 `config.json`：
  ```json
  { "localLowDir": "你的星布谷地日志文件夹完整路径" }
  ```

## 从源码运行

环境：Windows，Python 3.11+（已在 3.11 / 3.13 测试）。仅使用 Python 标准库，无第三方运行时依赖。

```bash
python tracker.py --open-app           # 启动本地服务并打开窗口
python tracker.py --quiet              # 仅后台常驻（开机自启用）
python tracker.py --cli                # 命令行输出今天/昨天/前天/累计
python tracker.py --backfill           # 解析日志并打印统计
python tracker.py --toggle-autostart   # 切换开机自启
```

### 自行打包单文件 exe

```bash
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name "种星时间" --icon "web/media/app-icon.ico" tracker.py
```

产物在 `dist/种星时间.exe`，需要与 `web/` 文件夹放在同一目录使用。

## 项目结构

```
tracker.py              本地服务 + 日志解析 + 统计 + 窗口启动（纯标准库）
web/
  index.html            页面结构
  app.js                前端交互（WCO 标题栏配色、目标线、图表等）
  styles.css / fonts.css
  manifest.webmanifest  PWA 清单
  使用说明.txt
  media/
    hero.jpg            顶部头图
    app-icon-*.png/.ico 应用图标
    fonts/              寒蝉圆黑体子集 woff2 + OFL 许可
使用说明.txt
```

## 素材与声明

- 本项目为**非官方粉丝作品**，与米哈游官方无关；《星布谷地》及相关游戏内容的权利归米哈游所有。
- 顶部头图 `web/media/hero.jpg` 来自《星布谷地》官网公开主视觉，仅用于非商业同人展示，版权归米哈游所有，如有侵权请联系删除。
- 字体为 **寒蝉圆黑体 Chill Round Gothic**（SIL Open Font License 1.1，基于思源黑体圆角化），许可文件见 [`web/media/fonts/OFL-License.txt`](web/media/fonts/OFL-License.txt)。
- 图标与插图为AI生成。
- 代码使用 MIT 许可，详见 [`LICENSE`](LICENSE)。
