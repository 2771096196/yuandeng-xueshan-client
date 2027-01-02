# 愿登雪山·川西

[大小环线怎么选](references/western-loops.md) · [徒步和风光摄影](references/hiking-photo.md) · [Cos 旅拍通告单](references/field-production.md)

可以直接问「成都往返七天，想去塔公拍一组雪山外景，给我一份有阴天备选的 Markdown 行程」。在支持执行 Python 的助手中，也可以离线运行 `python -X utf8 scripts/roadbook.py --route small --days 7 --style cos --out 川西旅拍.md`，生成后再按出发日查实际天气。离线查攻略用 `python -X utf8 scripts/query.py --wiki "长坪沟徒步"`。

[川西观景与旅拍 Wiki](references/field-guide.md)　出行前核对门票、站点、返程、拍摄许可、换装时间和备选地点。

**[macOS 通用版 · 百度网盘](https://pan.baidu.com/s/1PAmJ1sL3dm8dA8AKe4BmhA?pwd=24fx)　·　[macOS · GitHub](https://github.com/2771096196/yuandeng-xueshan-client/releases/download/v1.2.23/ChuanxiWeather-macOS-Universal.dmg)　·　[免费查官网 · 不用安装](https://thoudreamer.com/weather/outlook)　·　[下载开源 Skill](https://thoudreamer.com/weather/skills/current/yuandeng-weather.zip)　·　[Windows 客户端 · 百度网盘](https://thoudreamer.com/weather/windows/ChuanxiWeather-Windows-x64.zip)　·　[GitHub 备用下载](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest/download/ChuanxiWeather-Windows-x64.zip)**

## 给助手发一句话

**Windows 电脑上同时安装技能和客户端**

> 帮我从 GitHub 下载并安装愿登雪山·川西的 Skills及其release包。官方仓库 https://github.com/2771096196/yuandeng-xueshan-client 。安装后告诉我客户端放在哪里。

支持本地命令的助手可在技能目录使用 `python -X utf8 scripts/download_client.py --install`。核验通过后会解压到新版本目录，原有目录保留。双击 ChuanxiWeather.exe 启动，从「页面 → 新手教程」可重新查看引导。

**只安装技能，免费在线查**

> 请从 https://github.com/2771096196/yuandeng-xueshan-client 下载并安装 yuandeng-weather 技能。只安装技能，完成后帮我查明天斯丁措和鱼子西的日落时刻。

在能访问 GitHub 并支持本地安装技能的助手里试用。按提示确认权限。没有导入能力时，手动上传上方的 Skill 压缩包即可。

装好可以接着说“帮我下载 Windows 客户端”。助手能在本机运行 Python 时，会从 GitHub 下载正式版，核对 SHA-256，告诉你 ZIP 的保存位置。只想看预报就说“不下载，直接免费查官网”。

只下载时，在技能文件夹中执行 `python -X utf8 scripts/download_client.py --download`。不带参数只显示入口。已有相同文件会校验后复用。

[愿登雪山AI助手](https://thoudreamer.com/weather/outlook#assistant) · [许愿与工单](https://thoudreamer.com/weather/outlook#wish)

客户端可在本地运行，完全永久免费。选好机位和海拔，就能把天气、雪山、日照和天象叠在一起模拟。配套 Skill 已开源，可在「愿登雪山AI助手」里打开行前自查。完整程序的自有源码即将开放，欢迎一起提 PR。讨论预报与实拍、反馈建议，可加入 QQ 群 **1137815535**。

网盘链接附带提取码。若需要手动填写，macOS 通用版提取码为 `24fx`，Windows 与 Skill 提取码请在官网「数据与更新」中查看。请用对应渠道的校验值核对文件。[网盘版参考校验值](https://thoudreamer.com/weather/windows/ChuanxiWeather-Windows-x64.zip.sha256)　·　[macOS 版校验值](https://github.com/2771096196/yuandeng-xueshan-client/releases/download/v1.2.23/ChuanxiWeather-macOS-Universal.dmg.sha256)　·　[GitHub 版校验值](https://github.com/2771096196/yuandeng-xueshan-client/releases/latest/download/SHA256SUMS.txt)

第一次去川西，想知道站在哪儿、朝哪儿拍、要等到几点？在[川西纵览](https://thoudreamer.com/weather/#windows)选几个机位，对照多天的逐时云量。再打开风景点位，查看山脊遮挡、蓝调、金山、月亮和银河的候选时段。山地预报有误差，请结合现场情况。

## 离线查川西攻略

在技能目录运行第一行看问题目录，或用地点和关键词找正文。没有网络或未安装客户端也能查。

~~~sh
python -X utf8 scripts/query.py --wiki
python -X utf8 scripts/query.py --wiki "带爸妈去双桥沟，末班车怎么查"
python -X utf8 scripts/query.py --wiki "牛背山多云还能看到云海吗"
python -X utf8 scripts/query.py --wiki "双人 COS 换装和试拍"
~~~

返回的 JSON 中，`result.items` 列出匹配问题，`body` 是对应攻略。没有匹配时可换短关键词。请单独使用 `--wiki`，查询过程不会联网或检查版本。出发前另查天气，并复核景区当天的票务、开放及交通公告。

## 按设备开始使用

**Mac（macOS 13+ · Apple Silicon / Intel 通用版）**

1. 从[百度网盘（提取码 24fx）](https://pan.baidu.com/s/1PAmJ1sL3dm8dA8AKe4BmhA?pwd=24fx)或 [GitHub Mac 发行页 v1.2.23](https://github.com/2771096196/yuandeng-xueshan-client/releases/tag/v1.2.23) 的 Assets 下载 **ChuanxiWeather-macOS-Universal.dmg**（内含离线预报、3D 现场与分层云直连）。
2. 双击打开 DMG，将「愿登雪山·川西」拖入 `Applications`（应用程序）。因未做苹果商业开发者签名，首次打开若提示拦截，请**右键（或按住 Control 单击）应用 → 选择「打开」**，或在 **系统设置 → 隐私与安全性** 点击 **「仍要打开」**（DMG 内附 `首次打开说明.txt`）。
3. 仅查六日预报或手机/网页使用，可直接打开[在线版](https://thoudreamer.com/weather/outlook#site-view)。Mac 上运行查询脚本请加 `--web`。

**Windows**

1. 从[百度网盘](https://thoudreamer.com/weather/windows/ChuanxiWeather-Windows-x64.zip) 下载 **ChuanxiWeather-Windows-x64.zip**。GitHub 自动列出的 Source code 只有 Skill，不能启动桌面程序。
2. 将 ZIP 完整解压至独立文件夹，保留 data、site 和其他随包文件。双击 **ChuanxiWeather.exe**。升级前退出旧程序，新版单独解压。
3. 使用 Windows 10/11 x64，需 .NET Framework 4.8 与 Microsoft Edge WebView2 Runtime。可在底部「页面」进入 3D 取景，用时间轴找出太阳和银河相对雪山的方向。

客户端可以独立启动，无需 AI 账号、Skill 或公告服务。随包资料可离线浏览。新的天气需要联网，本机逐时天气和 3D 云层可以直接访问气象服务。区域综合简报由官网更新。关闭「页面 → 自动同步官网六日预报」仍可手动检查。请留意取数时间和有效期。

## 把它交给你的助手

只导入 **yuandeng-weather.zip**。Windows 大包留给电脑解压。

- 豆包工作　打开电脑版的工作入口，在「技能」里添加本地技能。选择下载的小包，若界面只接受文件夹，先解压，选含 SKILL.md 的那一层。要联动桌面窗口，请用本地电脑模式。
- WorkBuddy　进入「专家·技能·连接器 → 技能 → 添加技能 → 上传技能」，选择小包，在已安装列表中确认启用。

使用文件夹导入时，解压 [yuandeng-weather.zip](https://thoudreamer.com/weather/skills/current/yuandeng-weather.zip)，把整个 `yuandeng-weather` 文件夹放进助手支持的技能目录，保留 [SKILL.md](SKILL.md) 与 scripts、references 的相对位置。支持 Python 3.10+ 的助手可执行查询，无需安装第三方 Python 包。仅文本助手可用[简版提示词和查询链接](references/assistant.md)。

> 鱼子西和斯丁措今晚哪边更适合拍银河？请查两个地方的时间窗口、风和云量，如果时间冲突就告诉我。

同一个 Skill 还可以帮你准备三种拍摄计划。把日期、地点和拍摄想法告诉助手即可。

- [视频与延时](references/video.md)　“想拍 8 秒贡嘎日落延时，至少要拍多久，几点架机？”
- [人像旅拍](references/portrait.md)　“想在新都桥拍白裙和雪山，山顶进云了还有什么构图？”
- [COS 外景](references/cosplay.md)　“两个人带脚架自拍，换装要 40 分钟，怎样在末班车前收工？”

在 Skill 所在目录试用以下命令。

```sh
python -X utf8 scripts/query.py --install-guide
python -X utf8 scripts/query.py "明天鱼子西几点日落" --web
python -X utf8 scripts/query.py --web --site 斯丁措 --date 今天 --days 15 --kind 天气 --refresh
python -X utf8 scripts/route.py --web --day 鱼子西,斯丁措 --day 新都桥 --prefer 银河 --model icon
```

上面的 15 日查询按官网本期首日计算，含当天。前 6 天提供常规预报，第 7–15 天用于比较天气趋势。跨到远期时，仅查询天气，省略 `--model`。远期云量来源见每小时的 `cloud_source`，可能只有一个模式，气温、风速和降水来自 GFS。临近出行请再次核对。只查某地的一天也可以把日期改成 `YYYY-MM-DD`，并将 `--days` 设为 `1`。

要在桌面端侧栏看结果，打开客户端的拍摄预报页，给查询命令加上 `--client "客户端解压后的绝对目录"`，去掉 `--web`。只使用本机数据时加 `--local-only`。普通查询按需检查官网公开预报，`--check-updates` 查看版本与公告，`--refresh` 复核天气缓存。联网查询和排路线时，每 6 小时自动检查一次 GitHub 正式版。Skill 和 Windows 客户端分别显示更新状态。用 `--check-updates` 可立即复查。离线模式不联网，检查不会安装软件。

路线结果按原顺序列出各站预报和重叠时段，车程、通行和住宿需另行核实。高原出行请参考[行前提醒](references/highland.md)。只传入公开机位和时段，不输入个人健康资料。

## 让助手操作 Windows 客户端

先打开 ChuanxiWeather.exe，再让能运行本机命令的豆包工作或 WorkBuddy 试一句。

> 请先检查愿登雪山客户端能做什么，帮我比较明后两天塔公草原和鱼子西的云量。再打开塔公看雅拉的 3D 现场，对比晨光和夕照，告诉我峰顶有没有被挡。

客户端提供 [18 个命令与完整调用示例](references/assistant.md)。助手会先用 capabilities 确认当前版本能做什么，再读取 status。也可以说“打开云层视角，模拟飞到海拔 6000 米，读出实际视点高度，再回机位”。机位直连更新和全区预报更新应分开查询进度。已受理、更新成功、仍在用旧数据是三种不同状态。

**可选的 AI 在线解析** 支持在同一个问题中指定多个地点和日期。它会把问题与公开机位信息发送给第三方模型。只在你明确选择后使用。请勿输入私人行程、联系方式、精确定位、健康信息或凭据。

~~~sh
python -X utf8 scripts/query.py '比较塔公草原、鱼子西明天和后天的日落与银河窗口' --agent
~~~

只想免费查预报也可继续用在线版。Mac 客户端不使用 Windows 控制程序。

## 联系作者

反馈问题或建议，微信 **wxthou**。若要反馈预报差异，请注明机位、日期、时刻和天气模式，无需提供个人行程或定位轨迹。

## 许可

本仓库的 **yuandeng-weather 查询 Skill** 代码使用 [MIT 许可](LICENSE)。随包路网 © OpenStreetMap contributors，采用 ODbL 1.0 许可。Windows 与 macOS 客户端均作为免费编译包在 Releases 提供，客户端、图像、地形与第三方资源不适用本仓库的 MIT 许可，请查阅安装包内的声明。气象数据由 Open-Meteo 等提供，使用时遵守各自的许可、署名和请求额度。
