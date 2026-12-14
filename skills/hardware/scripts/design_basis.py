"""Route the task to known mechanisms. Source roles are scoped, not substitutes for limits."""
import re

# function, trigger vocabulary, role, source id, 1-based PDF page, physical question.
ROUTES=[
 ("truth",("真值表","组合逻辑","与非门"),"theory","LIBEF20A8142AFDE953",92,
  "《电子学的艺术》下册图 10.8。按物理脚位独立枚举门输入输出，不直接沿用求解真值。"),
 ("truth",("真值表","逻辑函数"),"design","LIB8E2BB60DAFF22FB5",58,
  "按数字电子技术基础的逻辑函数转换方法核各输入组合，区分缺行和明确的无关项。"),
 ("port_equations",("标定表","多路加权","加法器","线性组合"),"theory","LIBA56469486BFACE53",30,
  "图 3-4 及式 3-9。先由测点推导贡献与极性，检查求和点、电阻比例及各源负载。"),
 ("port_equations",("差分放大器","差动放大器","差分测量"),"theory","LIBA56469486BFACE53",31,
  "图 3-5。分别计算两个输入的传递贡献，不能用理想共模抵消代替比值容差分析。"),
 ("port_equations",("复杂反馈网络","反馈电阻"),"practice","LIBA56469486BFACE53",32,
  "图 3-6。识别共模到差模的泄漏，结合真实反馈导线确认取样点。"),
 ("port_equations",("容性负载","驱动容性负载"),"practice","LIBD3F1DB5447640381",222,
  "图 4.78。核隔离电阻在反馈环路内外的差异，单独评估 DC 压降、瞬态和稳定性。"),
 ("port_equations",("差分放大器","减法器"),"design","DOC022",23,
  "TI ZHCA759A。核源阻、共模、线性输出和负载。电阻比直接影响共模误差。"),
 ("port_equations",("差分放大器","传递函数"),"design","DOC022",24,
  "按各支路导纳建立传递函数，逐一核对正负端和基准贡献。"),
 ("active_chain",("有源滤波","抗混叠","二阶低通","Sallen-Key","赛伦"),"design","LIBA56469486BFACE53",280,
  "图 20-16。核回授电容、真实源阻与两节负载，低 Q 前置，复验有限带宽及高频阻带。"),
 ("logic_driver",("施密特","风扇","阈值","反相驱动"),"theory","LIBD3F1DB5447640381",198,
  "上升和下降开关点分开核。接收低平台还须叠加串阻压降，复位高阻时按漏电计算。"),
 ("biased_input",("测速","开集电极","开漏","集电极开路"),"design","LIBEF20A8142AFDE953",168,
  "先分清开集电极与推挽方向。前者按上拉电源、最大灌流和总电容定窗口。"),
 ("pwm_voltage",("PWM 转","PWM转","直流控制电压","脉宽调制"),"practice","LIBD3F1DB5447640381",221,
  "无源输出受负载分压，缓冲又引入容性负载和环路风险。对照纹波、负载与占空跳变。"),
 ("current_voltage",("分流采样","电流输入","电流检测","分流电阻"),"design","LIBFA8DF7756C430490",665,
  "低侧压降进入公共地，检查测量回路、顺从电压和接地。并联要核均流，另测过量程。"),
 ("attenuate",("分压","衰减器"),"theory","LIBD3F1DB5447640381",["分压器","负载"],
  "用接收端输入阻抗与下臂的并联等效重算，加入满量程与故障输入。"),
 ("gain",("运放","缓冲器","同相放大"),"practice","LIBA56469486BFACE53",87,
  "跟随器连接不能证明负载稳定性。先查数据手册曲线，实测负载电容与小信号阶跃。"),
 ("lowpass",("低通","无源滤波"),"theory","LIB2A486D60A994E6C5",510,
  "独立核源阻和接收端负载，区分滤波通带与电平保持。"),
 ("response_mask",("频响","通阻带","带通","频率模板"),"design","LIB2A486D60A994E6C5",518,
  "先确定上下截止区间与负载，再组合串联和并联支路。离散点通过后另扫带内峰值。"),
 ("pins",("双T","双 T","Twin T","陷波"),"design","LIB7F362E68DD8DA506",66,
  "核实图中两个 T 形分支、器件比值和参考点。比较无源与带反馈实现，分开检查阻带与端点损耗。"),
 ("indicator",("发光二极管","指示灯驱动"),"design","LIBD3F1DB5447640381",["发光二极管","电流"],
  "电阻下限由最大电流决定，上限还要保证低供电时的亮度。"),
]
FIRST={"port_equations":"analog","active_chain":"filters","logic_driver":"si","biased_input":"open-drain","pwm_voltage":"analog","current_voltage":"analog",
       "gain":"analog","attenuate":"analog","lowpass":"filters","response_mask":"filters","indicator":"mcu"}


PRIMARY=[
    {"title":"TI TLV9002","match":["tlv9002"],"pages":[8,17,18,35,88],"action":"按完整订购号核轨内摆幅、负载能力、模型端口和独立焊盘尺寸。","file":"tlv9002.pdf","url":"https://www.ti.com/lit/ds/symlink/tlv9002.pdf","sha256":"75802f2461994638da4f24ab654c40a3de8f1b3709a603bbc58115829f5ee8f9"},
    {"title":"Noctua 四线风扇 PWM 规范","match":["四线风扇","noctua"],"pages":[3,4,6,8],"action":"端口方向、复位缺省、供电、转速脉冲常数与电压限值分开确认。","file":"noctua.pdf","url":"https://cdn.noctua.at/media/Noctua_PWM_specifications_white_paper.pdf","sha256":"a0817e99540ba4e9319381902ba16443847a08474b0fc5306b1543675abf34a7"},
    {"title":"TI SLAA497","match":["pwm_voltage","pwm转模拟","pwm 转模拟"],"pages":[3,9],"action":"按实际逻辑幅值计算平均值。分开核载波衰减和阶跃建立。","file":"slaa497.pdf","url":"https://www.ti.com/lit/an/slaa497/slaa497.pdf","sha256":"07dca24f4d9ec431a7d79a073ca24044d4d45e6fefd216364e74a4552478faac"},
    {"title":"TI SN74AHCT1G14","match":["sn74ahct1g14dbvr "],"pages":[3,5,6,23],"action":"只约束 TI 的准确器件。按工作温度、灌拉条件和接收阈值核接口，其他厂牌重新取证。","file":"ahct14.pdf","url":"https://www.ti.com/lit/ds/symlink/sn74ahct1g14.pdf","sha256":"5657941b4f3173e4d88e75b4cb427010cd636a241487cb8dfe46ccf6a5339505"}
]


def authoritative(brief,root):
    import design_graph
    keywords=" ".join([brief["intent"],*(b["function"] for b in brief.get("blocks",[])),
                       *(v.get("mpn","") for v in brief.get("devices",{}).values())]).casefold()+" "
    library=root/"assets"/"engineering-library"/"reference-projects"/"design-evidence"
    result=[]
    for row in PRIMARY:
        if not any(k in keywords for k in row["match"]):
            continue
        path=library/row["file"]
        inside=path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()
        state=("official_link_only" if not inside or not path.is_file() else "local_file_verified"
               if design_graph.digest(path)==row["sha256"] else "source_changed")
        result.append({k:v for k,v in row.items() if k not in ("match","file")}|{"status":state})
    return result


def relevant(goal,functions=()):
    included=set(functions)
    for tag,words,role,doc,page,question in ROUTES:
        if tag in included or any(k.casefold() in goal.casefold() for k in words):
            yield tag,words,role,doc,page,question


def guide(goal,mode):
    if mode not in {"plan","design","eco","verify","bringup"}:
        return None
    modes=list(dict.fromkeys(row[0] for row in relevant(goal)))
    import task_sources
    text=task_sources.positive_intent(goal)
    if (mode in {'plan','design','eco','verify'} and
            re.search(r'多路|[二两三四五六2-6](?:路|个同步|只|通道)|同时|共同|共用|共享|多输出|双通道|双路|多端口|多通道|并接|shared|simultaneous|multi.?port',text,re.I)
            and re.search(r'标定|接收|负载|传感|电压|加权|频带|通带|带宽|增益|残差|calibrat|load|bandwidth|gain|voltage',text,re.I)
            and not re.search(r'逻辑门|门电路|阻抗匹配天线|射频功放|电机换相|功率换流|非线性负载',text)):
        return {"functions":["coupled",*modes],"entry":"references/coupled-design.md",
                "next":"先核线性、独立输入域和接收端负载。适用时按标定、同时加载的工况与误差给 compose，无需指定拓扑。超界或实物型号条件不符就分域验证。",
                "limits":"只适用于静态线性端口映射、给定的接收电阻电容和已核驱动器。非线性、功率开关和时序机按实际专项目标处理。"}
    return {"functions":modes or ["parts + tests"],
            "next":"按原厂物理脚号和实际负载形成最小输入，先比结构与条件，再执行 realize。无匹配功能可给任意连接和数值试验。",
            "entry":"references/design-realization.md"}


def obtain(brief,library,previous=None,*,board=False):
    import design_flow
    import engineering_work
    import design_graph
    goal=brief["intent"]
    functions=[b["function"] for b in brief.get("blocks",[])]
    if "behavior" in brief:
        functions.append("truth" if brief["behavior"].get("domain")=="logic" else "port_equations")
    # A band rejection requirement need not use the name of a particular topology.
    # Recognize a local upper bound between two pass points from the actual test mask.
    limits={}
    for test in brief.get("tests",[]):
        if test.get("mode")!="ac":
            continue
        for m in test.get("metrics",[]):
            if m.get("op")=="db" and isinstance(m.get("at"),(int,float)):
                limits.setdefault((m.get("net"),m.get("minus")),[]).append(m)
    if limits and "response_mask" not in functions:
        functions.append("response_mask")
    for rows in limits.values():
        if any("max" in mid and
               any(lo["at"]<mid["at"] and lo.get("min",-1e9)>mid["max"] for lo in rows)
               and any(hi["at"]>mid["at"] and hi.get("min",-1e9)>mid["max"] for hi in rows)
               for mid in rows) and "pins" not in functions:
            functions.append("pins")
    if previous is not None:
        if (previous.get("schema")!="hardware-work-v1" or previous.get("goal")!=goal
                or previous.get("mode") not in ("plan","design","eco","verify","bringup")):
            raise ValueError("工作单的任务或版本不对应，请用同一工程目标重建")
        work=previous
    else:
        flow=design_flow.start(library,"design",[],[],intent=goal,compact=True)
        focus=next((FIRST[x] for x in functions if x in FIRST),None)
        if "biased_input" in functions and focus=="si":
            focus="open-drain"
        work=engineering_work.evaluate(flow,goal,library,focus,detail=False)
    material=engineering_work.Library(library)
    sources=[]
    seen=set()
    for tag,terms,role,doc,page,question in relevant(goal,functions):
        if (doc,str(page)) in seen:
            continue
        seen.add((doc,str(page)))
        row=material.read(role,doc,page,question,terms)
        sources.append({"function":tag,**row})
    import knowledge_use
    use=knowledge_use.receipt(brief,work,material,engineering_work.playbook(),board=board)
    fresh={(r["id"],str(r["position"])) for r in [*sources,*use["page_checks"]] if r["status"]=="page_read"}
    # Select the page here, not the text supplied inside an arbitrary input document.
    main_refs=authoritative(brief,material.root)
    use["source_warnings"].extend(r["title"]for r in main_refs if r["status"]=="source_changed")
    return {"schema":"design-basis-v1","intent":goal,"brief_sha256":design_graph.fingerprint(brief),
            "work_sha256":design_graph.fingerprint(work),"work_mode":work["mode"],
            "routes":work["route"],"checks":work["checks"],"branches":work["branches"],
            "rules":work["rules"],"actions":work["actions"],"source_pages":sources,
            "reading":[{k:p[k] for k in ("id","title","position","status","look_for") if k in p} for p in work["reading"]],
            "references":[{k:v for k,v in p.items() if k in ("name","url","page","action","status","sha256")}
                          for p in work["projects"]],
            "conditions":brief.get("evidence",[]),"primary":[*main_refs,*use["primary"]],
            "use":use,"verified_pages":len(fresh),
            "scope":"本机原页作解释和反证。器件限值以当前订购号、版次及实际条件为准，用户输入的外部依据仍须自行核实。"}
