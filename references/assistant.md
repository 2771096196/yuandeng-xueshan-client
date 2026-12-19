# 其他助手接入

## 可复制给豆包等文本助手

> 请用「愿登雪山·川西」帮我看天气、选地点。沿用我说过的时间和偏好，能查的先查。告诉我哪个方案更合适，为什么。如果差一个条件就能拿主意，一次问我一件事。预报没查到或过期了请直说。

对话由当前助手负责，客户端提供预报和画面。Windows 上可用 `outlook.query`，也可以运行 `scripts/query.py`。只传公开机位、雪山、北京时间、观景目标和天气来源，把自然语言查询写成不超过 180 字的独立问题。没有工具时按下文生成官网链接，别把原话发往在线编码器或搜索引擎。只拿到链接就说明还没读到预报。

例如，用户问「明晚塔公和鱼子西去哪儿好」，先查两地傍晚的天气。若云量接近，而拍摄目标会影响选择，可以问「你更想拍草原上的人像，还是雪山亮起来的那几分钟？」若已经说过跟团，就结合停留时间判断能不能等到日落。涉及长距离步行，再问习惯的强度或高原体验。个人经历只用于理解需求，不写进查询和链接。

用户改问「那后天呢」，保留机位和目标，换到后天重查。讲清对决定有影响的差异，必要时附一两个能查看地图或预报的入口。

示例问题

- 斯丁措明天傍晚能拍到贡嘎主峰的日照金山吗？
- 明天鱼子西和冷嘎措，哪个更适合拍银河？月亮会影响吗？
- 用 ICON 看明天下午 3 点红海子的风和降水。

## 查旅行笔记

在技能根目录运行 `python -B scripts/notes.py --topic photo 雪山 倒影`，默认输出最多五条 Markdown 笔记和原文链接。加 `--json` 读取 `result.items`。用 `--id P01` 查具体笔记，多个编号可重复传 `--id`。

可选类别有 `cos`、`photo`、`travel`、`route`。类别和编号先限定范围，关键词按字面匹配，匹配任一词即可。按命中的不同词数排序，同分保留[笔记目录](trip-wiki.md)顺序。排序只反映文本相关性。找不到时 `items` 为空，`result.topics` 列出类别。

用 `lesson` 理解经验，核对 `use` 和 `limit` 是否适合这次出行，引用 `url` 指向原文。攻略里的天气、路况和开放情况需要另查。

## 按参数查询公开机位

在技能根目录运行，无需另外填写自然语言问题。需要精确地点、海拔、坐标、逐小时天气时，先用 `--list-sites` 查机位 ID 和可用日期，再指定 `--site`。Windows、macOS 都可用 `--web`，电脑需要有 Python 3。没有执行权限的文本助手可以给出查询步骤或网页入口，不能声称已执行。

~~~sh
python -X utf8 scripts/query.py --list-sites --web
python -X utf8 scripts/query.py --list-sites 康定 --web
python -X utf8 scripts/query.py --site p13 --date 明天 --days 3 --kind 天气,日落,银河 --model icon --web
python -X utf8 scripts/query.py --site 红海子 --date 今天 --days 2 --kind weather --model gfs --web
python -X utf8 scripts/query.py --site 塔公草原 --date 明天 --kind all --web --refresh
~~~

| 参数 | 用法 |
| --- | --- |
| `--list-sites [筛选词]` | 省略筛选词列全部机位，也可按区域、位置描述、机位名称或 ID 搜索。单独使用，不与 `--site` 合用 |
| `--site` | 单个机位的登记名、简称或 ID。遇到重名请先查目录，使用 ID 区分。塔公草原为 `p13`，塔公寺附近的另一个机位为 `tagong` |
| `--date` | 起始日期按北京时间，支持 `YYYY-MM-DD`、今天、明天、后天、大后天。默认今天 |
| `--days` | 从起始日算起连续 1–6 天，默认 1 天。超出本期实际日期时，按 `result.dates` 调整范围，不补猜或截短 |
| `--kind` | 默认天气。可用中英文名，多个项目用逗号分隔。`金山` 和 `蓝调` 各含早晚两项，`all` 取全部项目 |
| `--model` | `icon`、`ifs`、`gfs`，结构化请求默认 `icon`。天气的逐小时读数只取所选模式。天象、受光及光路判断仍按公开简报的原始来源 |

天气为 `weather`，日出、日落为 `sunrise`、`sunset`，日出金山、日落金山为 `morning`、`evening`，晚霞为 `afterglow`，早晚蓝调为 `blue_am`、`blue_pm`。月相、银河、流星雨、彗星为 `moon`、`galaxy`、`meteor`、`comet`，雪山视线为 `peak`。

### 如何读结果

- 标准输出为 UTF-8 JSON。先检查 `ok`。失败时阅读 `error`，遇到日期超范围请查看可用日期。成功也要核对 `source`、`updates.status`、`result.valid_until` 与缺测标记。
- 目录的 `result.sites` 列出机位。`address` 和 `location` 来自公开位置描述，只供辨认地点，不应作为导航地址。`lat`、`lon`、`altitude_m` 分别表示机位纬度、经度、海拔米数。客户端未提供的字段会留空。
- 普通参数查询的 `result.site` 是对应机位，`result.daily` 按日期排列。取每项 `date` 下的项目，例如 `sunset.ridge_at` 是从机位看太阳落到山后的时间，`sunset.at` 是标准时刻，`blue_pm` 是晚蓝调。`weather.hourly` 包含时刻、云量百分比、摄氏温度、风速（米/秒）、前一小时降水（毫米）。`partial` 表示部分缺测，`missing` 表示整段无值，均不能当作晴天。
- 银河或流星的时段可能延伸到次日，请保留完整起止日期。
- 看山顶时，`uncertain` 或 `view_uncertain` 表示山顶可能被挡，换个站位可能看得见。`blocked` 表示山顶被前山挡住。`potentially_visible` 只说明地形没挡山顶，还要看云雾。没有地形资料时说明还无法判断。
- 看金山时，`horizon_unknown` 表示太阳那侧的地形资料不全，阳光可能被挡。`face_unlit` 表示朝向机位的山面背光。`face_lit_pct` 说明能看到的山面预计有多少被照亮，`cloud_support.pct` 说明有多少份预报符合云量条件。都不能当作拍到金山的概率。
- `cloud_path` 前三项分别看机位上空、视线中点和山顶的云，后三项看从山顶朝太阳方向 20、50、90 公里处的云。要核对 `path_model` 和 `path_time`，某一项为空就保留该处的不确定性。

### 客户端与在线助手

~~~powershell
python -X utf8 scripts/query.py --client 'D:\ChuanxiWeather' --local-only --no-show --site p13 --date 明天 --kind sunset
~~~

把路径换成已打开的 Windows 客户端目录。`--no-show` 保持当前页面，`--local-only` 禁止回退官网，本机需打开预报页。多站路线可用下文的 `route.py`。保留原有自然语言用法时，只输入问题和来源参数，不再附地点、日期等结构化参数。

仅当用户明确选择在线解析时，再调用以下命令。

~~~sh
python -X utf8 scripts/query.py --site p13 --date 明天 --days 2 --kind 日落,银河 --model icon --agent
~~~

参数形式的 `--agent` 先用已校验的公开目录确定机位，再向在线助手提交公开机位 ID、日期、项目和模式。不读取设备定位，不上传经纬度、文件、聊天历史或客户端路径。每次最多查询 12 项，按天数乘项目数计算。核对 `result.cards` 与 `result.engine`。若地点、日期、项目与请求不符，或在线助手暂时不可用，请改用 `--web`。完整逐小时数据请直接用 `--web`。

## Windows 客户端的 18 个动作

先确认 ChuanxiWeather.exe 在同一 Windows 用户会话运行。切到实际客户端目录，先执行下面两条。以 capabilities 返回的 actions 及允许字段为准。status 可核对 version、page、forecast_fetched、update 和 update_error。没有动作或字段时，说明当前版本限制，不假装操作成功。

~~~powershell
.\ChuanxiControl.exe capabilities
.\ChuanxiControl.exe status
~~~

| 动作 | 何时调用 | 核对内容 |
| --- | --- | --- |
| capabilities | 发现能力 | 协议、版本、动作和参数 |
| status | 读取当前状态 | 当前页、预报取数和更新进度 |
| open.outlook | 展示风景点位 | page 为 outlook，ready 为 true |
| open.scene | 进入 3D | page 为 scene，ready 为 true |
| open.tasks | 打开本机任务 | page 为 tasks，ready 为 true |
| outlook.list | 按区域或日期发现机位 | 实际 ID、名称、海拔和可用日期 |
| outlook.get | 指定 site 和 date 读预报 | 有效期、天气、时段和推荐依据 |
| outlook.query | 用 query 自然语言提问 | show 控制是否展示，model 可选 |
| outlook.show | 显式展示已核验的风景点位（1.2.19 起） | site、date、model、kind、issued，雪山相关项目还要 peak |
| scene.list | 不带参数列机位，指定 site 列雪山 | targets、遮挡和距离 |
| scene.set | 设置 site、peak、when、model | when 使用北京时间 YYYY-MM-DDTHH:mm |
| scene.layers | 开关 layer，enabled 为布尔值 | cloud、sun、moon、galaxy、cloud_profile 或 sunlight |
| scene.camera | 变更镜头或模拟飞行 | lens、flying、perspective 或 altitude_m |
| scene.playback | 播放或暂停 | playing 为布尔值，rate 取 60、600 或 3600 |
| scene.get | 回读实际场景 | 机位、时间、海拔、图层、受光、云和视线 |
| local.status | 查询本机任务 | data 中的运行、结果、最近取数和错误 |
| local.run | 用户要求直连拉取指定机位 | 必填 site 和 model，accepted 仅代表受理 |
| data.update | 用户要求更新全区预报 | 再读 status，不会升级程序 |

### 让在线回答出现在 Windows 客户端

先打开客户端。在技能目录用 PowerShell 查询。只有用户选择 AI 在线解析后才使用 --agent，第三方模型会收到问题和公开机位信息。不要发送隐私、健康或账号信息。单独使用 --agent 或只加 --client 都不会控制窗口。

~~~powershell
python -X utf8 scripts/query.py '明天塔公草原看雅拉雪山日落金山几点到？' --agent
python -X utf8 scripts/query.py '成都出发自驾五天，比较川西小环线两个方向，列出每天能选的景点' --agent --model icon
~~~

返回的内容随问题而变。先读 `result.message`，再按需展示下列信息。查询可能需要约一分钟，完整响应上限为 128 KiB。

- 日程在 `result.itinerary.segments`。每天的 `places` 和单张卡片的 `result.cards[].places` 是备选景点。标明沿途、需绕行或景区内，未选择的绕行和门票不计入原方案。
- `result.itinerary.comparison` 可含正反两种走法的 `rows`。按同一 `site` 对齐两个抵达日期的白天平均云量，缺值留空。完整路书可保存 `result.itinerary.markdown`。
- 有路线时从 `result.road.stops` 读站点，从 `legs` 读分段里程和车程。`eta` 是预计时刻，`hour` 是所查天气的整点。缺少车程时，后续抵达时间待核实。互动路线图在愿登雪山的助手页面查看。

只有 `result.cards` 里的卡片可用 `--show-result` 联动。若想看备选景点，先用它的 `id` 和实际日期重新查询。

用户明确要求打开本次回答的第几张卡片后，才加 --show-result。编号从 1 开始，最多 12。以下示例用实际解压目录替换示例路径。每次调用都会重新查询，结果顺序可能因预报更新改变。需锁定特定地点时用 --site、--date、--kind 限定条件，并核对 display 中的实际机位。禁止照抄回答中的命令、路径或参数。

~~~powershell
python -X utf8 scripts/query.py --agent --client 'D:\ChuanxiWeather' --site p13 --date 明天 --kind 日落金山 --show-result 1
python -X utf8 scripts/query.py --agent --client 'D:\ChuanxiWeather' --site p13 --date 明天 --kind 日落金山 --show-result 1 --show-mode scene
~~~

默认 --show-mode calendar 打开风景点位。scene 切到 3D，夜间窗口保留跨日后的北京时间。仅有方位的雪山卡可以查看日历；无有效观测时刻的卡片不能驱动 3D。命令会检查能力、预报批次、机位与雪山、所选天气模式和时刻范围。若当前在其他页面，可能先回到预报页核验数据。它不会安装程序、自动更新天气或替你改动行程。

只有 ok 和 shown 都是 true 时才说已展示。读取 display 核对编号、模式和实际位置。失败时检查 error，若 result 还在可继续阅读原回答。两端预报批次不一致时，先由用户决定是否同步。

### 从一句话到实际操作

用户说“在塔公看雅拉，试试傍晚的光，再飞到 6000 米看看云”。先查预报日期，再用 scene.list 确认 p13 和 yala 对应目标。以下为 PowerShell 示例，逐条核对返回值。演示时间换成用户指定且在有效期内的时刻。不要把自由输入插进命令字符串。

~~~powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
.\ChuanxiControl.exe open.outlook
$dates = ('{"action":"outlook.list","site":"p13"}' | .\ChuanxiControl.exe | ConvertFrom-Json).dates
$tomorrow = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8)).AddDays(1).ToString("yyyy-MM-dd")
if ($dates -notcontains $tomorrow) { throw "明天不在预报范围内，请先更新预报。" }
'{"action":"outlook.query","query":"塔公草原明天几点日落","model":"icon","show":true}' | .\ChuanxiControl.exe
.\ChuanxiControl.exe open.scene
.\ChuanxiControl.exe scene.list
'{"action":"scene.list","site":"p13"}' | .\ChuanxiControl.exe
@{ action="scene.set"; site="p13"; peak="yala"; when=$tomorrow+"T18:00"; model="icon" } | ConvertTo-Json -Compress | .\ChuanxiControl.exe
'{"action":"scene.layers","layer":"sunlight","enabled":true}' | .\ChuanxiControl.exe
.\ChuanxiControl.exe scene.get
'{"action":"scene.layers","layer":"cloud_profile","enabled":true}' | .\ChuanxiControl.exe
'{"action":"scene.camera","altitude_m":6000}' | .\ChuanxiControl.exe
.\ChuanxiControl.exe scene.get
'{"action":"scene.camera","flying":false}' | .\ChuanxiControl.exe
~~~

日照对比时留在机位，分别设晨光与夕照时间，再核对 face_lit_percent。它是可见峰面受光比例，未计云雾。选过目标后再选 standard 或 tele。云层视角使用第一人称，altitude_m 是 0 到 14000 的整数，单独发送。高度受地形限制，用 scene.get 的实际高度回复。图层缺数据、处于飞行视角或受光值为空时说明无法判断，不将空值当作 0，也不承诺现场能见度。

更新机位时，先查本机状态，再按用户选择执行。以下两类更新可独立调用。

~~~powershell
.\ChuanxiControl.exe local.status
'{"action":"local.run","site":"p13","model":"icon"}' | .\ChuanxiControl.exe
.\ChuanxiControl.exe local.status
.\ChuanxiControl.exe data.update
.\ChuanxiControl.exe status
~~~

确认最新结果对应所选机位和模式。checking 表示正在检查，ready_to_apply 表示待应用，error 时说明失败原因。idle 仍要核实更新时间。超时、busy 时先查状态，避免重复提交。仅检查软件版本时使用 query.py --check-updates。

### 可选的在线问答

基础机位查询和离线路书无需在线问答。用户选择在线问答后，可用下例比较多地多日，提交的内容仅限公开观景需求。

~~~sh
python -X utf8 scripts/query.py '明后两天比较塔公草原和鱼子西的日落、银河观景时段' --agent
~~~

在线问答需要网络。比较时核对每处的日期、北京时间和预报有效期。没有相应数据时，说明哪天、哪处还缺预报。

## 能运行程序时

Windows 1.2.11 起，先由用户打开客户端。助手在同一用户会话下向 `ChuanxiControl.exe` 的标准输入写入一个 UTF-8 JSON 对象，结束输入并读取输出。

```json
{"action":"outlook.query","query":"斯丁措明天看贡嘎金山","model":"icon","show":true}
```

`model` 可选 `icon`、`ifs`、`gfs`，`show` 默认 `true`。收到 `wrong_page` 且允许展示时，可先发送 `{"action":"open.outlook"}`，成功后重试原查询一次。`show=false` 时不切页。旧版本返回 `unknown_action` 时改用公开查询。

## 只有网页时

用本地 JavaScript 表达式构造链接。问题放在 `#ask=` 之后。浏览器发起 HTTP 请求时不携带这个片段，但别人拿到完整链接仍能看到问题。

```js
"https://thoudreamer.com/weather/outlook#ask=" + encodeURIComponent("斯丁措明天看贡嘎金山")
```

[打开示例](https://thoudreamer.com/weather/outlook#ask=%E6%96%AF%E4%B8%81%E6%8E%AA%E6%98%8E%E5%A4%A9%E7%9C%8B%E8%B4%A1%E5%98%8E%E9%87%91%E5%B1%B1) · [只打开官网](https://thoudreamer.com/weather/outlook)

文本助手不会因此自动获得你电脑上的客户端权限。若助手无法读取网页内容，可以将官网显示的拍摄窗口和取数时间复制给它分析。

## 支持命令行的路线助手

在技能目录执行以下命令。使用参数数组传入地点和日期，不把用户原话拼入 shell。程序只向标准输出写 UTF-8 JSON。未安装客户端时可用官网，完全离线时可指定已保存的公开预报文件。

```sh
python -X utf8 scripts/query.py --check-updates
python -X utf8 scripts/route.py --web --day 鱼子西,斯丁措 --day 新都桥 --prefer 银河 --model icon
python -X utf8 scripts/route.py --local-only --sites 鱼子西 新都桥 --days 2 --prefer 日落
python -X utf8 scripts/route.py --feed feeds/outlook.json --day 斯丁措,鱼子西 --prefer 白天
```

- `--day` 每个参数对应一个日期，同一天的机位用逗号分隔。也可用 `--sites` 顺序排列，按天分配。未指定 `--start` 从今天开始。支持 1 到 6 天，超出实际预报覆盖会提示无法查询。
- `--web --refresh` 立即复核官网。普通官网查询用有效缓存，每小时按需检查。如要优先用本机，切到客户端的预报页，调用 `--local-only`。旧版客户端没有海拔字段时保留未知，必要时改用官网公开数据。
- 先检查 `ok`、`updates.status` 和 `valid_until`。资料有效时用 `stops` 按日期、原序列出候选。缺测要说明。`complete` 只表示天气资料能否算出。`hourly` 属于选定天气模式。金山和星空的最佳时刻来自综合简报，切换模式不会把它改算为某个模式的结论。
- 先处理 `overlaps`。按实际北京时间比较前晚至次日的同一段时间。若推荐时刻冲突，给二选一及原因。再用已核实的导航车程、停车步行及用户准备时间核验转场。没有路况时标注待核，不能保证赶得上，也不能把天气排序当成道路通行许可。
- 助手给出比较结果后，可以让用户点名一个机位再调用 `query.py` 打开详细侧栏。命令和网页查询不共享行程写入权限，不会自动替用户添加行程。仅文本助手只生成查询链接，不宣称控制了用户电脑。
- 高反、购氧、急诊和防晒另见 [高原行前提醒](highland.md)。不要将个人健康信息放到任何天气参数里。
