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
    "danba": ("丹巴", "经塔公、八美往丹巴，塔公草原和墨石公园只停一处。", "遇到排队就放弃停留，白天先抵达丹巴。", "p13"),
    "village": ("四姑娘山镇", "甲居和中路二选一，经小金到四姑娘山镇。", "进寨时间不够就取消，保留明天入沟的时间。", "p21"),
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


def build(route, days=None, style="travel", start=None):
    name, chain, _ = ROUTES[route]
    stops=chain.split()
    n=len(stops) if days is None else days
    if n<2 or n>18:
        raise ValueError("请选 2 到 18 天，或先单独安排其中一段。")
    note=""
    if route=="big" and n<14:
        note="按北线再接亚丁的走法，建议至少留 14 天。这次缩短范围，保留休息和返程时间。"
        route="south" if n>=10 else "small"
    if route=="south" and n<10:
        note="南线往返亚丁按 10 天安排，当前天数改为靠近成都的路线。"
        route="small"
    if route=="valleys" and n<3:
        raise ValueError("请至少给四姑娘山留一个完整的入沟日和两个转场日。")
    if route=="small" and n<5:
        note="时间紧，建议缩成往返，不把丹巴和四姑娘山硬塞进同一天。"
        route="photo" if n==4 else "easy"
    if route=="photo" and n<4:
        note="这版把活动范围缩到康定周边，保留完整返程日。"
        route="easy"
    name,chain,_=ROUTES[route]
    stops=chain.split()
    if route=="valleys" and n==3:
        stops.remove("valley" if style=="hike" else "trail")
    if route=="small" and n<=6:stops.remove("lake")
    if route=="small" and n==7 and style in ("cos","photo"):
        stops.remove("lake")
        stops.insert(stops.index("bridge")+1,"grass")
    if route=="small" and n==5:stops.remove("valley")
    if route=="photo" and n==4:
        stops.remove("last")
    if route=="easy" and n==2:stops.remove("lake")
    for anchor,extra in {"valleys":[], "small":[("bridge","grass"),("valley","trail")],
                         "big":[("park","rest"),("li","bi")],"south":[("park","rest")],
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
        rows.append(dict(n=i+1,day=(start+timedelta(days=i)).isoformat() if start else None,
                         leg=dest if dest==prev else prev+" → "+dest,stay=dest,task=task,alt=alt,site=sid))
        prev=dest
    title=f"{name} · {n} 天"
    return dict(title=title,style=style,route=route,note=note,rows=rows)


def markdown(plan):
    label,tip=STYLES[plan["style"]]
    lines=["# "+plan["title"],"",f"成都往返 · {label}",""]
    if plan["note"]:lines += [plan["note"],""]
    for r in plan["rows"]:
        mark=" · "+r["day"][5:].replace("-","/") if r["day"] else ""
        lines += [f"## 第 {r['n']} 天 · {r['leg']}{mark}","",
                  "- **重点** "+r["task"],"- **备选** "+r["alt"]]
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
    ap.add_argument("--start",type=date.fromisoformat)
    ap.add_argument("--out",type=Path)
    args=ap.parse_args()
    try:
        output=markdown(build(args.route,args.days,args.style,args.start))
        if args.out:
            with args.out.open("x",encoding="utf-8") as stream:stream.write(output)
        else:sys.stdout.buffer.write(output.encode("utf-8"))
    except (OSError, ValueError, OverflowError) as exc:ap.error(str(exc))


if __name__=="__main__":main()
