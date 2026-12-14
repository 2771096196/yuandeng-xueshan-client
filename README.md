# 愿登雪山·川西

**[在线查看](https://thoudreamer.com/weather/outlook)　·　[免费下载 Windows 客户端](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest/download/ChuanxiWeather-Windows-x64.zip)　·　[下载查询 Skill](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest/download/yuandeng-weather.zip)　·　[查看最新发布和校验值](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest)**

第一次去川西，想知道站在哪儿、朝哪儿拍、要等到几点？在[全域窗口](https://thoudreamer.com/weather/#windows)选几个机位，对照多天的逐时云量。再打开机位日历，查看山脊遮挡、蓝调、金山、月亮和银河的候选时段。山地预报有误差，请结合现场情况。

## 电脑上预演光照和星空

1. 在 [Releases](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest) 的 Assets 中选择 **ChuanxiWeather-Windows-x64.zip**。GitHub 自动列出的 Source code 只有 Skill，不能启动桌面程序。
2. 将 ZIP 完整解压至独立文件夹，保留 data、site 和其他随包文件。双击 **ChuanxiWeather.exe**。升级前退出旧程序，新版单独解压。
3. 使用 Windows 10/11 x64，需 .NET Framework 4.8 与 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。可在底部「页面」进入 3D 取景，用时间轴找出太阳和银河相对雪山的方向。

客户端可以独立启动，无需 AI 账号、Skill 或公告服务。随包资料可离线浏览。新的天气需要联网，本机逐时天气和 3D 云层可以直接访问气象服务。区域综合简报由官网更新。关闭「页面 → 自动同步官网六日预报」仍可手动检查。请留意取数时间和有效期。

## 把它交给你的助手

将 [yuandeng-weather.zip](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest/download/yuandeng-weather.zip) 解压，把整个 `yuandeng-weather` 文件夹放进助手支持的技能目录，保留 [SKILL.md](SKILL.md) 与 scripts、references 的相对位置。支持 Python 3.10+ 的助手可执行查询，无需安装第三方 Python 包。仅文本助手可用[简版提示词和查询链接](references/assistant.md)。

> 鱼子西和斯丁措今晚哪边更适合拍银河？请查两个地方的时间窗口、风和云量，如果时间冲突就告诉我。

同一个 Skill 还可以帮你准备三种拍摄计划。把日期、地点和拍摄想法告诉助手即可。

- [视频与延时](references/video.md)　“想拍 8 秒贡嘎日落延时，至少要拍多久，几点架机？”
- [人像旅拍](references/portrait.md)　“想在新都桥拍白裙和雪山，山顶进云了还有什么构图？”
- [COS 外景](references/cosplay.md)　“两个人带脚架自拍，换装要 40 分钟，怎样在末班车前收工？”

在 Skill 所在目录试用以下命令。

```sh
python -X utf8 scripts/query.py --install-guide
python -X utf8 scripts/query.py "明天鱼子西几点日落" --web
python -X utf8 scripts/route.py --web --day 鱼子西,斯丁措 --day 新都桥 --prefer 银河 --model icon
```

要在桌面端侧栏看结果，打开客户端的拍摄预报页，给查询命令加上 `--client "客户端解压后的绝对目录"`，去掉 `--web`。只使用本机数据时加 `--local-only`。普通查询按需检查官网公开预报，`--check-updates` 查看版本与公告，`--refresh` 复核天气缓存。命令不会静默安装软件。

路线结果按原顺序列出各站预报和重叠时段，车程、通行和住宿需另行核实。高原出行请参考[行前提醒](references/highland.md)。只传入公开机位和时段，不输入个人健康资料。

## 联系作者

反馈问题或建议，微信 **wxthou**。若要反馈预报差异，请注明机位、日期、时刻和天气模式，无需提供个人行程或定位轨迹。

## 许可

本仓库仅包含 **yuandeng-weather 查询 Skill** 的源码和说明，使用 [MIT 许可](LICENSE)。Windows 客户端作为免费编译包在 Releases 提供，客户端、图像、地形与第三方资源不适用本仓库的 MIT 许可，请查阅安装包内的声明。气象数据由 [Open-Meteo](https://open-meteo.com/en/terms) 等提供，使用时遵守各自的许可、署名和请求额度。
