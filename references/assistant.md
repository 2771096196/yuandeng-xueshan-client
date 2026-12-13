# 其他助手接入

## 可复制给豆包等文本助手

> 我用「愿登雪山·川西」规划摄影。请只保留公开机位、目标雪山、北京时间、拍摄需求和模式，用一句不超过 180 字的中文问题查询。能用本机工具时，优先调用愿登雪山的 `outlook.query`。能运行配套 Python 脚本时，用 `scripts/query.py`。没有工具时，用 `https://thoudreamer.com/weather/outlook#ask=` 加上问题的 UTF-8 百分号编码，给我一个可点击的官网侧栏链接。请勿把问题发往搜索引擎或在线编码器。无法可靠编码时给出官网和可复制的问题。若仅生成链接、没有读到有效预报，就说明未读取天气，不推测数值。读到数据时简短说清机位、日期、推荐时段、主要风险和取数时间，把金山支持率与实际命中率区分开。数据缺失或过期请标明。

示例问题

- 斯丁措明天傍晚能拍到贡嘎主峰的日照金山吗？
- 明天鱼子西和冷嘎措，哪个更适合拍银河？月亮会影响吗？
- 用 ICON 看明天下午 3 点红海子的风和降水。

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
