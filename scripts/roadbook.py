"""Offline Chengdu round trips shared by the portable Skill and the online assistant."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import sys

# One main activity on a travel day. A station id refers to a nearby stop, not an entire county.
# destination, purpose, alternative, optional weather station
STOPS = {
    "wolong": ("四姑娘山镇", "经卧龙方向到四姑娘山镇，先落实次日入沟和返程安排。", "晚到就直接入住，不追猫鼻梁的最后一束光。", "p22"),
    "kang": ("康定", "经泸定到康定，先安顿，傍晚在情歌广场附近散步。", "到得晚就直接入住，不追山口日落。", "p01"),
    "lake": ("康定", "核实木格措接驳，选湖边的开放步道，下午回城。", "起雾或接驳时间紧就留在康定城里。", "p20"),
    "bridge": ("新都桥", "翻越折多山方向去新都桥，下午留给一段河谷光影。", "远山入云就拍树影、溪流和村落。", "xinduqiao"),
    "grass": ("新都桥", "往返塔公草原。先找雅拉的方向，给环境人像留出整段时间。", "风大改短镜头，云遮山就拍草甸和人物细节。", "p13"),
    "danba": ("丹巴", "塔公草原远看雅拉雪山，再经八美往丹巴。", "远山入云就改拍草甸，时间紧直接去丹巴。", "p13"),
    "village": ("四姑娘山镇", "先看甲居藏寨，再经小金到四姑娘山镇。", "进寨时间不够就取消，留足抵达住宿点的时间。", "p21"),
    "valley": ("四姑娘山镇", "双桥沟按观光车开放站点选一段步道，先问清返程末班。", "雪山不露面就拍林线和水边倒影，风起改拍树干纹理。", "p23"),
    "trail": ("四姑娘山镇", "长坪沟从喇嘛寺保护站方向分段走，按实际耗时原路折返。", "体力或返程余量不足就停在前段，不安排穿越。", "p24"),
    "home": ("成都", "留出完整的返程时间，回成都。", "遇到管制先调整返程和住宿，取消补拍。", ""),
    "li": ("理县", "经汶川往理县，先确认后续国道路况。", "到得晚就留在县城，不临时入沟。", ""),
    "bi": ("理县", "在毕棚沟按当日开放线路和接驳选一段。", "上海子未开放就保留前段或回城。", "p40"),
    "ma": ("马尔康", "向西转场，先落实住宿，留意下一段通行信息。", "路上耽搁就取消沿途停留。", ""),
    "guan": ("观音桥镇", "沿北线到观音桥镇，抵达后只做短距离散步。", "视天气缩短停留，提前核对下一晚住宿。", ""),
    "lu": ("炉霍", "继续沿北线往炉霍，给途中管制留余量。", "不为加景点临时绕行。", ""),
    "gan": ("甘孜县城", "路上时间宽裕再考虑卡萨湖观景台。", "光线不好就直接进城休息。", "p52"),
    "xin": ("新龙", "向南转场，新龙住宿与后续路况一起确认。", "到达时间不确定就不约傍晚拍摄。", ""),
    "dao": ("稻城县城", "经理塘往稻城，当天以转场为主。", "预计到达过晚就就近调整住宿，后续顺延。", ""),
    "ya": ("雅江", "经新都桥往雅江，只在合规停靠点短休。", "取消中途取景，留出进城时间。", ""),
    "town": ("香格里拉镇", "到稻城县香格里拉镇，核对亚丁预约、接驳和末班。", "晚到不临时入园。", ""),
    "park": ("香格里拉镇", "从亚丁冲古寺一带开始，按开放情况选珍珠海或洛绒牛场一个方向。", "步行时间不够就缩到冲古寺一带，优先返程。", "p33"),
    "rest": ("香格里拉镇", "留作天气缓冲日。再次入园先确认票务和接驳。", "未能再次入园就休整，不额外增加徒步。", ""),
    "return": ("稻城县城", "从香格里拉镇回稻城县城，整理行李和素材。", "视路况调整次日出发时间。", ""),
    "back": ("雅江", "经理塘返回雅江，白天通过山路。", "取消途中绕行，复核后续交通。", ""),
    "east": ("新都桥", "回到新都桥，只留一组河谷取景。", "到得晚就放弃光线窗口。", "xinduqiao"),
    "last": ("康定", "回到康定，预留调整与休息时间。", "以抵达住宿点为先，不临时加山口。", ""),
    # A stop's forecast is for the named photo location. Its overnight town
    # can be different, particularly when travelling the other way around.
    "to_danba": ("丹巴", "经小金往丹巴，时间够再到甲居藏寨看碉楼。", "到得晚就直接入住，不临时进寨。", "p21"),
    "to_bridge": ("新都桥", "经八美去新都桥，在塔公草原找雅拉雪山和草甸同框的角度。", "沿途耽搁就跳过拍摄，优先抵达新都桥。", "p13"),
    "to_kang": ("康定", "早上在新都桥拍河谷，随后经折多山方向回康定。", "天气不好就取消拍摄，先核实山口通行情况。", "xinduqiao"),
    "fast_bridge": ("新都桥", "经康定往新都桥。先核对山口路况，早到再拍河谷里的溪流和树影。", "赶不及就留在康定，次日重排，别连夜赶路。", "xinduqiao"),
    "fast_danba": ("丹巴", "经四姑娘山镇、小金往丹巴。若能合法停靠且时间够，可在猫鼻梁远看幺妹峰。", "在四姑娘山镇就近住下，次日缩短行程。", "p22"),
    "via_wolong": ("成都", "经小金、四姑娘山镇和卧龙返回成都。若能合法停靠，可在猫鼻梁短暂停留看幺妹峰。", "取消取景，返程时间不够就近留宿。", "p22"),
    "via_kang": ("成都", "新都桥的河谷晨光适合拍树影和村落，按返程时间决定是否停留，再经康定回成都。", "取消补拍，必要时留宿康定，次日再走。", "xinduqiao"),
    "to_ya": ("雅江", "由新都桥前往雅江，先确认下一段交通。", "不临时绕路拍山口。", ""),
    "to_xin": ("新龙", "从稻城经理塘往新龙，留出途中休息时间。", "途中耽搁就调整落脚点，不赶夜路。", ""),
    "to_gan": ("甘孜县城", "从新龙往甘孜县城，核对北线住宿与路况。", "到得晚直接休息。", ""),
    "to_lu": ("炉霍", "向炉霍方向走，时间够再去卡萨湖观景台。", "湖面风大就放弃等倒影。", "p52"),
    "to_guan": ("观音桥镇", "沿北线向东到观音桥镇。", "转场为主，不临时绕去色达。", ""),
    "to_ma": ("马尔康", "往马尔康，抵达后在城区休整。", "取消额外停留，给返程留时间。", ""),
    "to_li": ("理县", "经北线返回理县，核对下一段路况。", "当天不临时进沟。", ""),
}
ROUTES = {
    "valleys": ("四姑娘山分沟游", "wolong valley trail home", 3),
    "easy": ("康定慢游", "kang lake home", 2),
    "photo": ("新都桥与塔公旅拍", "kang bridge grass last home", 4),
    "small": ("川西小环线", "kang lake bridge danba village valley home", 5),
    "south": ("稻城亚丁南线往返", "kang lake ya dao town park return back last home", 6),
    "big": ("川西大环线", "li ma guan lu gan xin dao town park return back east last home", 9),
}
STYLES = {
    "travel": ("轻松看风景", "同行人走得慢时，先删当天的第二个停留点。"),
    "photo": ("风光摄影", "先看前面的山会不会挡住山顶，再看阳光能不能照到朝你这面的山坡。云遮住山顶就改拍近景。"),
    "hike": ("轻徒步", "只走已开放的步道。把返程接驳、步行和缓冲时间扣掉，再定最晚折返点。"),
    "cos": ("Cos 外拍", "先带便装试构图。确认更衣处、道具和拍摄许可，再从开拍时刻倒扣试拍、步行、妆造、停车和缓冲。"),
}

DIRECTIONS = {
    "small": {"forward": "顺时针 · 康定进，四姑娘山出", "reverse": "逆时针 · 四姑娘山进，康定出"},
    "big": {"forward": "逆时针 · 马尔康进，康定出", "reverse": "顺时针 · 康定进，马尔康出"},
}


# Short loop variants share the same roads in opposite directions. Each key
# is the day's forecast station. Optional detours stay out of the mapped path.
# See references/places.md and references/western-loops.md for the viewpoints.
_SHORT_LEGS = {
    "xinduqiao": (
        ("成都", "p01", "p05", "xinduqiao"),
        "折多山口看云翻过山脊，新都桥拍白杨和藏房。想拍斯丁措湖面倒影要另绕，风大或赶时间就跳过。",
    ),
    "p13": (
        ("xinduqiao", "p13", "八美", "丹巴"),
        "塔公草原适合用草甸衬人像。八美的墨石公园有灰黑石林，想入园要另留时间。",
    ),
    "p21": (
        ("丹巴", "p21", "小金", "四姑娘山镇"),
        "从甲居藏寨三号观景台俯看散落在田间的白色藏房。进寨要绕行，时间紧就跳过。",
    ),
    "p22": (
        ("四姑娘山镇", "p22", "成都"),
        "猫鼻梁适合远眺四姑娘山的轮廓。想拍双桥沟的林间水景，要另留入沟时间。",
    ),
}
_SHORT_NAMES = {"p01":"康定情歌广场", "p05":"折多山口", "xinduqiao":"新都桥",
                "p13":"塔公草原", "p21":"甲居藏寨三号观景台", "p22":"猫鼻梁",
                "p02":"中谷村", "honghaizi":"红海子", "p06":"斯丁措", "p03":"康定机场观景台",
                "p19":"磨西古镇", "p40":"毕棚沟游客中心", "p62":"毕棚沟游客中心",
                "p63":"凉台沟口", "p68":"理小路红石滩段", "p69":"大二普", "p73":"结斯沟口理小路驿站"}


# Explicit roadbooks, never matched against visitor text. A weather point
# inside a park is distinct from the town, rail transfer or drive endpoint.
def _day(stay, site, path, task, alt, sight="", *, transfer="", entrance=""):
    row=dict(stay=stay,site=site,task=task,alt=alt)
    if path:row["stops"]=path.split()
    if sight:row["sight"]=sight
    if transfer:row.update(car_free=True,road_note=transfer)
    if entrance:row.update(access_only=True,road_anchor=entrance)
    return row


_SHORT_DAYS = {
    "pass": _day("新都桥","p05","成都 p01 p05 xinduqiao",
        "两天往返车程长，只有早出发才留拍摄时间。康定吃午饭，确认 G318 放行后翻折多山，住新都桥。",
        "若山口起雾、排队或身体不适，取消上山，留在康定。",
        "只在开放停车区看山脊，风大就去新都桥拍村落。"),
    "lakes": _day("新都桥","honghaizi","成都 p01 p02 honghaizi p06 p03 xinduqiao",
        "早出发，在康定吃午饭。走 S434 经中谷村，红海子留一到两小时，斯丁措和机场观景台择一短停。",
        "先查康定北门至三道桥放行时间。耽搁就减掉后段，必要时改住康定。",
        "先从高处看湖面，有倒影再决定是否付费下湖。机场周边遵守现场停车和拍摄要求。"),
    "tagong": _day("新都桥","p13","xinduqiao p13 xinduqiao",
        "从新都桥往返塔公，选允许进入的草地拍雅拉，下午留时间拍河谷光影。",
        "山顶不露面就拍近处草甸和村落。鱼子西另算支线时间，不强凑日落。"),
    "back_pass": _day("成都","p05","xinduqiao p05 康定 成都",
        "趁早拍一组新都桥晨光，确认折多山路况后经康定回成都。",
        "遇到临时管制就取消拍摄，先确认返程路线。"),
    "back_lakes": _day("成都","honghaizi","xinduqiao p03 p06 honghaizi p02 康定 成都",
        "早出发，经机场路回康定。斯丁措和红海子挑一处停留，给返程留足白天。",
        "S434 管制或天气差，取消湖边停留，换路前先查放行情况。"),
    "cat": _day("四姑娘山镇","p22","成都 p22 四姑娘山镇",
        "经卧龙方向到四姑娘山镇。允许停车时在猫鼻梁短看幺妹峰，晚上核对双桥沟预约和首末班车。",
        "云厚或找不到合法车位就直接入住。"),
    "double": _day("四姑娘山镇","p23","",
        "双桥沟留一整天，按观光车开放站点挑两段栈道，分站往回走。",
        "红杉林未开放就缩到开放区，不临时改走长线。",
        transfer="住宿到沟口、景区车和步行另计。"),
    "double_home": _day("成都","p23","四姑娘山镇 成都",
        "有早场票再进双桥沟，半天只挑一两站。按回成都的车程倒推离沟时间。",
        "没有早场票或排队太久，就留在镇边看山，提早返程。",
        "预报取双桥沟红杉林。车程只算镇上回成都，往返沟口和景区车另计。",entrance="四姑娘山镇"),
    "home_cat": _day("成都","p22","四姑娘山镇 p22 成都",
        "若山顶露出且允许停靠，在猫鼻梁看四姑娘山，再经卧龙回成都。",
        "能见度差就不等山，直接返程。"),
    "li": _day("理县","","成都 汶川 理县",
        "沿汶川方向到理县，先安顿，再看河谷和县城街巷。",
        "到得晚就休整，别把次日的进沟时间挤到傍晚。"),
    "bipeng": _day("理县","p40","理县 p40 理县",
        "在毕棚沟游客中心换景区车，给上海子和开放湖区留半天到一天，晚上回理县。",
        "遇到封闭就只玩开放前段，提前核实下山末班车。",
        "公路只到游客中心，天气取景区内的上海子。高处步行和电瓶车另排。",entrance="毕棚沟游客中心"),
    "bipeng_home": _day("成都","p40","理县 p40 成都",
        "早到毕棚沟游客中心，换景区车后挑一段湖边慢走，午后出沟回成都。",
        "排队过久就缩短游览，别把返程押在末班车上。",
        "公路只到游客中心，上海子是沟内天气点。",entrance="毕棚沟游客中心"),
    "home_li": _day("成都","","理县 汶川 成都",
        "从理县经汶川回成都，留出途中休息时间。",
        "雨雪或拥堵就取消顺路停留。"),
    "upper_valley": _day("成都","p63","理县 p62 p63 理县 汶川 成都",
        "核实放行后从理县到毕棚沟口、凉台沟口，挑一处允许停车的河谷拍照，原路折返理县再回成都。",
        "未确认开放就在理县附近活动，不尝试穿过隧道。",
        "路过毕棚沟游客中心不含进景区。"),
    "cross_valley": _day("四姑娘山镇","p69","理县 p62 p63 p68 p69 p73 四姑娘山镇",
        "两端确认理小路全线放行才穿越。经凉台沟口、红石滩段、理小隧道、大二普和结斯，沿 G350 往四姑娘山镇。",
        "未放行就留在理县，改玩毕棚沟，第三天按理县原路回成都，重新核算车程。",
        "红石溪流和大二普草甸选一处短停，不进入未开放的沟谷。"),
    "rail": _day("九寨沟沟口","","",
        "从成都乘动车到黄龙九寨站，换乘接驳车到九寨沟沟口，住在便于次日进沟的地方。",
        "先确认接驳车能衔接到站时间，衔接不上就换车次或改期。",
        transfer="动车和接驳按当日班次核实，车站并非景区门口。"),
    "jiuzhai": _day("九寨沟沟口","p36","",
        "留一整天进九寨沟，按观光车调度去五花海。若时间充裕再换乘看另一条沟的长海。",
        "长海未开放或转车太久，就留在开放的湖群栈道。",
        transfer="五花海和长海分属不同山沟，景区观光车与步行另留时间。"),
    "home_rail": _day("成都","","",
        "从沟口接驳回黄龙九寨站，预留进站时间后乘动车回成都。",
        "班次接不上就调整返程票，不临时增加黄龙。",transfer="先落实沟口回车站的班车和动车票。"),
    "quick_rail": _day("成都","p36","",
        "只有早入园、晚班动车和回站接驳都落实才排半日游。按接驳时间倒推离沟，优先看五花海所在的日则沟。",
        "接驳时间不够就改三天，不把两条沟和黄龙塞进半天。",
        transfer="景区车、沟口回站和动车分别核对，不保证能赶上。"),
    "moxi": _day("磨西古镇","p19","成都 p19",
        "先到磨西古镇入住，走石板老街、看教堂外观。镇上约 1,588 米，住宿和进海螺沟分开选。",
        "到得晚就先吃饭休息，不追景区末班车。"),
    "moxi_day": _day("磨西古镇","p19","",
        "留一天在镇上慢游。若想看冰川，先核对海螺沟开放、门票和观光车，去四号营地还要查索道。",
        "不想额外花钱或索道停运，就在镇上散步。古镇天气不能代替营地预报。",
        transfer="海螺沟是可选付费项目，若进沟另查营地天气和往返接驳。"),
    "home_moxi": _day("成都","p19","p19 成都",
        "晨间逛老街，从磨西古镇回成都。住宿不含进海螺沟游览。",
        "返程时间紧就省掉散步，不临时进沟。"),
}

# Each length has its own set of visits, rather than dropping the return
# segment or silently substituting a different destination for a short stay.
_ESCAPES = {
    "kangding": ("康定与新都桥", "pass back_lakes", "lakes tagong back_pass",
                 "折多山看山脊，S434 看湖面。","这一带车程长，适合能早出发、接受短停的人。出发前分别查 G318 和 S434 路况。"),
    "siguniang": ("四姑娘山与双桥沟", "cat double_home", "cat double home_cat",
                  "猫鼻梁远望雪山，双桥沟看林间水景。","景区门票、观光车和镇上往返沟口的交通分开核对。"),
    "bipeng": ("理县与毕棚沟", "li bipeng_home", "li bipeng home_li",
               "住理县，从毕棚沟口换车看高山湖泊。","游客中心和上海子海拔不同，出发前查沟内开放范围。"),
    "lixiao": ("理小路", "li upper_valley", "li cross_valley home_cat",
               "两天只游理县一侧，三天可在放行后连到四姑娘山镇。",
               "出发前查理县、小金两端交警公告。地图能算路程，不能证明道路开放。"),
    "jiuzhai": ("九寨沟动车与接驳", "rail quick_rail", "rail jiuzhai home_rail",
                "动车到黄龙九寨站后还有一段公路，三天能留完整一天看湖群。","列车、接驳和入园名额都要核对。车票与接驳另计。"),
    "moxi": ("磨西古镇慢游", "moxi home_moxi", "moxi moxi_day home_moxi",
             "住海拔较低的磨西古镇，进海螺沟看冰川另选。","古镇和海螺沟四号营地是两个地点，住宿和景区花销分别算。"),
}
ROUTES.update({key:(name,three,2) for key,(name,_,three,*rest) in _ESCAPES.items()})


def _escape(route, days, style, start):
    if days not in (2,3):
        raise ValueError("这份短途路书只提供 2 天或 3 天。")
    name,two,three,highlights,note=_ESCAPES[route]
    rows=[]
    prev="成都"
    for i,key in enumerate((two if days==2 else three).split()):
        row=_SHORT_DAYS[key].copy()
        if row.get("stops"):row["stops"]=row["stops"].copy()
        stay=row["stay"]
        row.update(n=i+1,day=(start+timedelta(days=i)).isoformat() if start else None,
                   leg=stay if stay==prev else prev+" → "+stay)
        rows.append(row)
        prev=stay
    plan=dict(title=f"{name} · {days} 天",style=style,route=route,note=note,rows=rows,
              direction="forward",highlights=highlights)
    if route=="jiuzhai":plan["transport"]="transit"
    return plan


def _short_leg(site, days, direction):
    path, sight = _SHORT_LEGS[site]
    if days == 3 and site == "p22":
        # Skip the excursion into Jiaju, not the overnight stop at Danba.
        path = ("丹巴", "小金") + path
    return dict(stops=list(reversed(path) if direction=="reverse" else path), sight=sight)


def _loop_stops(route, n, style, reverse):
    if route == "big":
        if reverse:
            return "kang bridge to_ya dao town park return to_xin to_gan to_lu to_guan to_ma to_li home".split()
        return ROUTES["big"][1].split()
    if n == 3:
        return ("fast_danba to_bridge via_kang" if reverse else "fast_bridge danba via_wolong").split()
    if n == 4:
        return ("wolong to_danba to_bridge via_kang" if reverse else "fast_bridge danba village via_wolong").split()
    stops = (["wolong", "to_danba", "to_bridge", "to_kang", "home"] if reverse else
             ["kang", "bridge", "danba", "village", "home"])
    if n >= 6:
        stops.insert(1 if reverse else -1, "valley")
    if n >= 8 or (n == 7 and style in ("cos", "photo")):
        stops.insert(stops.index("to_kang" if reverse else "danba"), "grass")
    if n >= 8 or (n == 7 and style not in ("cos", "photo")):
        stops.insert(-1 if reverse else 1, "lake")
    if n >= 9:
        stops.insert(stops.index("valley")+1, "trail")
    return stops


def _highlights(route, stops, style):
    if route == "small":
        if "valley" not in stops:
            return {
                "cos": "塔公只留便装踩点，先看雪山背景和步行距离。想换装拍摄或进沟，建议增加天数。",
                "photo": "塔公看雅拉，新都桥拍河谷光影。沿途留意云隙，不另排进沟徒步。",
                "hike": "只在开放观景点短走。想进双桥沟或长坪沟徒步，建议至少留出一个完整游览日。",
                "travel": "塔公远看雅拉，四姑娘山镇沿途看山。这版没留整天进沟的时间，别把双桥沟列为必去。",
            }[style]
        if style == "cos":
            return "塔公看雅拉雪山背景，双桥沟找林间近景。先便装踩点，核对换装地点和道具许可。"
        if style == "photo":
            return "塔公远看雅拉，新都桥等河谷侧光，双桥沟用树林和水面衬雪山。"
        if style == "hike":
            return "留一天在双桥沟选一段开放栈道慢走，按返程车时间折返。"
        return "塔公看草原，丹巴看藏寨，给双桥沟留一整天，少一次边赶车边拍照。"
    if route in ("big", "south"):
        first = "把北线的卡萨湖和稻城亚丁串在一起。" if route == "big" else "沿南线往返，省下绕北线的时间。"
        return first + {
            "photo": "亚丁单留一天拍雪山，山顶入云就改拍溪谷。",
            "cos": "先穿便装踩点，核实许可和接驳，再决定是否带服装道具进亚丁。",
            "hike": "在亚丁按体力选一段开放步道，先算好回程时间。",
            "travel": "到香格里拉镇连住，给亚丁留一整天。",
        }[style]
    if route == "valleys":
        return "长坪沟分段走，按体力折返。" if "valley" not in stops else "把双桥沟游览和往返车程分开，拍照不用赶着出沟。"
    if route == "photo":
        return "住在新都桥，给塔公留一天便装踩点和试光。" if style == "cos" else "连住新都桥，给塔公草原和雅拉雪山留出单独一天。"
    return "住在康定，按天气再决定要不要去木格措。" if "lake" in stops else "只去康定城里散步，第二天留给返程。"


def build(route, days=None, style="travel", start=None, *, direction="forward", full=False):
    if direction not in ("forward", "reverse"):
        raise ValueError("方向请选择 forward 或 reverse。")
    if direction == "reverse" and route not in DIRECTIONS:
        raise ValueError("只有川西小环线和大环线可以反向安排。")
    name, chain, _ = ROUTES[route]
    stops=chain.split()
    n=len(stops) if days is None else days
    if route in _ESCAPES:
        return _escape(route,n,style,start)
    if n<2 or n>18:
        raise ValueError("请选 2 到 18 天，或先单独安排其中一段。")
    note=""
    compact_loop = route == "small" and full and n in (3, 4)
    if route=="big" and n<14:
        note="北线和亚丁都想去，这版建议留 14 天。时间紧，先缩小范围。"
        route="south" if n>=10 else "small"
    if route=="south" and n<10:
        note="南线往返亚丁按 10 天安排，当前天数改为靠近成都的路线。"
        route="small"
    if route=="valleys" and n<3:
        raise ValueError("请至少给四姑娘山留一个完整的入沟日和两个转场日。")
    if compact_loop:
        note=f"{n} 天走完整圈很赶，沿途只能短停。想进沟游玩，建议留 5–7 天。未核验车程和通行情况。"
    elif route=="small" and n<5:
        note+="时间紧，建议缩成往返，不把丹巴和四姑娘山硬塞进同一天。"
        route="photo" if n==4 else "easy"
    if route=="photo" and n<4:
        note="这版把活动范围缩到康定周边，保留完整返程日。"
        route="easy"
    name,chain,_=ROUTES[route]
    if route not in DIRECTIONS:
        direction="forward"
    stops=_loop_stops(route,n,style,direction=="reverse") if route in DIRECTIONS else chain.split()
    if route=="valleys" and n==3:
        stops.remove("valley" if style=="hike" else "trail")
    if route=="photo" and n==4:
        stops.remove("last")
    if route=="easy" and n==2:stops.remove("lake")
    for anchor,extra in {"valleys":[], "small":[],
                         "big":[("park","rest"),("to_li" if direction=="reverse" else "li","bi")],"south":[("park","rest")],
                         "photo":[("kang","lake")],"easy":[]}[route]:
        if n>len(stops) and anchor in stops:stops.insert(stops.index(anchor)+1,extra)
    if n>len(stops)+2:
        raise ValueError("剩余天数较多。想多留给四姑娘山、塔公还是亚丁？")
    while len(stops)<n:
        anchor=next(key for key in ("valley","park","grass","lake","kang","trail") if key in stops)
        stops.insert(stops.index(anchor)+1,"free-"+anchor)
    rows=[]
    prev="成都"
    for i,key in enumerate(stops):
        dest,task,alt,sid=STOPS[key.removeprefix("free-")]
        if key.startswith("free-"):
            task,alt,sid="原地留一天机动，补拍前一天错过的画面。","天气没有改善就休整。",""
        if key=="danba" and "grass" in stops:
            task,sid="经八美转到丹巴，时间够再去墨石公园。","p07"
        if key=="to_bridge" and "grass" in stops:
            task,sid="经八美往新都桥，时间够再到墨石公园短停。塔公留到次日。","p07"
        if key=="wolong" and "valley" not in stops and "trail" not in stops:
            task="经卧龙方向到四姑娘山镇，猫鼻梁只在确认开放和能停靠时短停。"
        if key=="via_wolong" and prev=="四姑娘山镇":
            task="经卧龙方向回成都，时间紧就跳过猫鼻梁。"
        if key=="valley" and style=="cos":
            task="在双桥沟按开放线路轻装踩点。先核实拍摄规定与返程车，未确认许可就只观景。"
        if key=="lake" and style=="cos":
            task="核实木格措的拍摄许可和末班接驳，便装先走一段，再决定是否换装。"
        if key=="park" and style=="hike":
            task="先到冲古寺核对开放范围。珍珠海与洛绒牛场选一边，按往返接驳倒推折返时间。"
        if key=="grass" and style=="cos":
            task="塔公草原便装试机位，先拍人物和雪山全身，再拍服装细节。先核实场地许可。"
        if key=="valley" and style=="hike":
            task="双桥沟坐车到开放站点，选一段栈道慢走，先问返程车。长坪沟另留完整一天。"
        if key=="bridge" and style=="photo":
            task="先看山前和太阳方向有没有云，来得及再拍新都桥河谷的侧光。"
        if compact_loop and sid=="p13":
            task=("塔公只留便装踩点，先看草甸和雪山能否同框，换装拍摄另留时间。" if style=="cos"
                  else "把短停时间留给塔公草原，天色不好就拍草地和人物近景。")
        if compact_loop and sid=="p22":
            task=("从成都经卧龙方向上山，确认能停靠再到猫鼻梁短看。" if direction=="reverse"
                  else "猫鼻梁只在能停靠时短看，给经卧龙回成都的路段留足时间。")
        rows.append(dict(n=i+1,day=(start+timedelta(days=i)).isoformat() if start else None,
                         leg=dest if dest==prev else prev+" → "+dest,stay=dest,task=task,alt=alt,site=sid))
        if compact_loop:
            rows[-1].update(_short_leg(sid,n,direction))
        prev=dest
    title=f"{name} · {n} 天"
    return dict(title=title,style=style,route=route,note=note,rows=rows,
                direction=direction,highlights=_highlights(route,stops,style))


def markdown(plan):
    label,tip=STYLES[plan["style"]]
    lines=["# "+plan["title"],"",f"成都往返 · {label}",""]
    if plan["route"] in DIRECTIONS:
        lines += ["**本次走法** "+DIRECTIONS[plan["route"]][plan["direction"]]+"。环线有多种走法，这里按途经地说明方向。",""]
    lines += ["**行程亮点** "+plan["highlights"],""]
    if plan["note"]:lines += [plan["note"],""]
    for r in plan["rows"]:
        mark=" · "+r["day"][5:].replace("-","/") if r["day"] else ""
        lines += [f"## 第 {r['n']} 天 · {r['leg']}{mark}",""]
        if r.get("stops"):
            lines.append("- **沿途** "+" → ".join(_SHORT_NAMES.get(stop,stop) for stop in r["stops"]))
        lines.append("- **亮点** "+r["task"])
        if r.get("sight"):lines.append("- **取景** "+r["sight"])
        lines.append("- **备选** "+r["alt"])
        if r.get("forecast"):lines.append("- **机位预报** "+r["forecast"])
        lines.append("- **落脚** "+r["stay"] if r["stay"]!="成都" else "- **返程** 成都")
        lines.append("")
    lines+=["## 出发前再核对","", "- "+tip, "- 确认道路、入园、接驳与住宿。出发前按实际导航复核转场，晚到先删景点。"]
    if plan["style"]=="cos":
        lines+=["- 收队以闭园、末班车、司机返程三者中最早的限制倒推。风大先收长披风，临时加人要重新核对载物空间。"]
    if plan.get("source"):lines+=["- "+plan["source"]]
    else:lines+=["- 这是行程草案，尚未核对逐日天气。"]
    return "\n".join(lines)+"\n"


def main():
    ap=argparse.ArgumentParser(description="生成一份成都往返的川西 Markdown 行程草案，无需联网。")
    ap.add_argument("--route",required=True,choices=ROUTES)
    ap.add_argument("--days",type=int)
    ap.add_argument("--style",choices=STYLES,default="travel")
    ap.add_argument("--direction",choices=("forward","reverse"),default="forward",
                    help="小环线默认康定进，大环线默认马尔康进。reverse 调换方向")
    ap.add_argument("--full",action="store_true",help="小环线 3–4 天也保留整圈，仅供比较方向，车程未核实")
    ap.add_argument("--start",type=date.fromisoformat)
    ap.add_argument("--out",type=Path)
    args=ap.parse_args()
    try:
        output=markdown(build(args.route,args.days,args.style,args.start,direction=args.direction,full=args.full))
        if args.out:
            with args.out.open("x",encoding="utf-8") as stream:stream.write(output)
        else:sys.stdout.buffer.write(output.encode("utf-8"))
    except (OSError, ValueError, OverflowError) as exc:ap.error(str(exc))


if __name__=="__main__":main()
