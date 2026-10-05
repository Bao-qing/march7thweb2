import os
import json
import yaml
from typing import Dict, Any, Tuple, List
from .config import get_assistant_dir, RESOURCES_DIR

def get_config_path() -> str:
    return os.path.join(get_assistant_dir(), "config.yaml")

def get_example_config_path() -> str:
    return os.path.join(RESOURCES_DIR, "config", "config.example.yaml")

def load_march7th_config() -> Dict[str, Any]:
    config_path = get_config_path()
    if os.path.isfile(config_path):
        try:
            with open(config_path, "r", encoding="utf-8-sig") as f:
                content = yaml.safe_load(f)
                if isinstance(content, dict):
                    return content
        except Exception as e:
            print(f"[YamlConfig] 读取 {config_path} 出错: {e}")

    example_path = get_example_config_path()
    if os.path.isfile(example_path):
        try:
            with open(example_path, "r", encoding="utf-8-sig") as f:
                content = yaml.safe_load(f)
                if isinstance(content, dict):
                    return content
        except Exception as e:
            print(f"[YamlConfig] 读取示例配置 {example_path} 出错: {e}")

    return {}

def save_march7th_config(updates: Dict[str, Any]) -> Tuple[bool, str]:
    config_path = get_config_path()
    current = load_march7th_config()
    current.update(updates)

    target_dir = os.path.dirname(config_path)
    if not os.path.exists(target_dir):
        try:
            os.makedirs(target_dir, exist_ok=True)
        except Exception as e:
            return False, f"无法创建配置目录: {e}"

    tmp_path = config_path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            yaml.dump(current, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
        if os.path.exists(config_path):
            os.replace(tmp_path, config_path)
        else:
            os.rename(tmp_path, config_path)
        return True, "配置保存成功"
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return False, f"写入配置文件失败: {e}"

def parse_typed_value(raw_val: Any, val_type: str) -> Any:
    if val_type == "bool":
        if isinstance(raw_val, str):
            return raw_val.strip().lower() in ("true", "1", "yes", "on")
        return bool(raw_val)
    elif val_type in ("int", "number"):
        try:
            val_str = str(raw_val).strip()
            return int(float(val_str))
        except (ValueError, TypeError):
            return 0
    elif val_type == "float":
        try:
            return float(raw_val)
        except (ValueError, TypeError):
            return 0.0
    elif val_type in ("list", "dict", "json"):
        if isinstance(raw_val, str):
            try:
                return json.loads(raw_val)
            except Exception:
                return raw_val
        return raw_val
    else:
        return str(raw_val) if raw_val is not None else ""

def save_single_config(key: str, value: Any, val_type: str = "str") -> Tuple[bool, str]:
    if not key or not str(key).strip():
        return False, "配置键名不能为空"
    key = str(key).strip()
    parsed_val = parse_typed_value(value, val_type)
    return save_march7th_config({key: parsed_val})

def load_instance_names() -> Dict[str, Any]:
    cand1 = os.path.join(get_assistant_dir(), "assets", "config", "instance_names.json")
    if os.path.isfile(cand1):
        try:
            with open(cand1, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass

    cand2 = os.path.join(RESOURCES_DIR, "config", "instance_names.json")
    if os.path.isfile(cand2):
        try:
            with open(cand2, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

SETTING_CATEGORIES: List[Dict[str, Any]] = [
    {
        "id": "power",
        "name": "体力",
        "desc": "清体力总开关、副本刷取目标、体力计划、副本名称与支援角色配置",
        "fields": [
            {"key": "power_enable", "name": "启用清体力", "desc": "总开关。关闭后完整运行跳过清体力与历战余响", "type": "bool", "default": True},
            {"key": "instance_type", "name": "默认副本类型", "desc": "清体力目标副本类别", "type": "select", "options": ["拟造花萼（金）", "拟造花萼（赤）", "凝滞虚影", "侵蚀隧洞", "饰品提取"], "default": "拟造花萼（金）"},
            {"key": "instance_team_enable", "name": "自动切换队伍", "desc": "打副本时是否自动换到专属刷本配队", "type": "bool", "default": False},
            {"key": "instance_team_number", "name": "出战队伍序号", "desc": "副本专属队伍编号 (1-9)", "type": "select", "options": ["1", "2", "3", "4", "5", "6", "7", "8", "9"], "default": "6"},
            {"key": "borrow_enable", "name": "启用使用支援角色", "desc": "是否在刷副本时借用好友的支援角色", "type": "bool", "default": True},
            {"key": "borrow_character_enable", "name": "强制使用支援角色", "desc": "即使每日活跃任务已完成也坚持借用支援", "type": "bool", "default": False},
            {"key": "borrow_scroll_times", "name": "支援查找滚动次数", "desc": "在支援列表中向下滚动的查找深度 (1-10)", "type": "number", "default": 5},
            {"key": "build_target_enable", "name": "启用培养目标", "desc": "根据角色培养目标自动选择对应行迹与遗器素材副本", "type": "bool", "default": False},
            {"key": "build_target_scheme", "name": "培养目标识别方案", "desc": "instance(通过副本名称识别) 或 drop(通过掉落物匹配)", "type": "select", "options": ["instance", "drop"], "default": "instance"},
            {"key": "build_target_ornament_weekly_count", "name": "每周饰品提取次数", "desc": "目标有足够资源后，执行饰品提取的次数 (0-7)", "type": "number", "default": 1},
            {"key": "build_target_use_user_instance_when_only_erosion_and_ornament", "name": "仅遗器时用自定义副本", "desc": "培养目标仅包含侵蚀隧洞和饰品提取时，改用手动配置的副本", "type": "bool", "default": False},
            {"key": "break_down_level_four_relicset", "name": "自动分解四星遗器", "desc": "副本与宇宙完成后自动分解四星及以下遗器", "type": "bool", "default": False},
            {"key": "merge_immersifier", "name": "体力优先合成沉浸器", "desc": "达到指定上限后停止合成（建议直接饰品提取）", "type": "bool", "default": False},
            {"key": "merge_immersifier_limit", "name": "沉浸器合成上限", "desc": "合成沉浸器的目标最大数量 (1-12)", "type": "number", "default": 12},
            {"key": "echo_of_war_enable", "name": "启用历战余响", "desc": "每周体力优先刷取 3 次历战余响（周本）", "type": "bool", "default": False},
            {"key": "echo_of_war_start_day_of_week", "name": "历战余响开始星期", "desc": "从周几开始执行历战余响 (1-7)", "type": "number", "default": 1},
            {"key": "use_reserved_trailblaze_power", "name": "使用后备开拓力", "desc": "当开拓力不足时自动消耗后备开拓力", "type": "bool", "default": False},
            {"key": "use_fuel", "name": "使用燃料", "desc": "当开拓力不足时自动使用燃料道具补充", "type": "bool", "default": False},
            {"key": "tp_before_instance", "name": "副本前传送锚点", "desc": "进入副本前先传送到任意传送锚点以重置坐标状态", "type": "bool", "default": False}
        ]
    },
    {
        "id": "daily",
        "name": "日常",
        "desc": "每日实训、活跃度领奖、委托、签到与无名勋礼等日常任务自动化",
        "fields": [
            {"key": "daily_enable", "name": "启用日常任务", "desc": "每日实训全自动完成开关", "type": "bool", "default": True},
            {"key": "daily_material_enable", "name": "通过合成材料完成实训", "desc": "合成一次消耗品或材料以满足每日活跃", "type": "bool", "default": True},
            {"key": "daily_himeko_try_enable", "name": "通过姬子试用完成实训", "desc": "进入角色试用关卡以满足战斗实训", "type": "bool", "default": False},
            {"key": "daily_memory_one_enable", "name": "通过回忆一完成实训", "desc": "打一次混沌回忆第1层完成战斗实训", "type": "bool", "default": False},
            {"key": "reward_enable", "name": "启用领取奖励功能", "desc": "自动领取各项游戏内日常奖励", "type": "bool", "default": True},
            {"key": "reward_dispatch_enable", "name": "领取委托奖励", "desc": "自动收获并重新派遣委托", "type": "bool", "default": True},
            {"key": "reward_mail_enable", "name": "领取邮件奖励", "desc": "自动一键领取系统邮件附带物品", "type": "bool", "default": True},
            {"key": "reward_assist_enable", "name": "领取支援奖励", "desc": "领取好友使用自己角色带来的信用点收益", "type": "bool", "default": True},
            {"key": "reward_quest_enable", "name": "领取每日实训奖励", "desc": "领取 500 点日常活跃度奖励及星琼", "type": "bool", "default": True},
            {"key": "reward_srpass_enable", "name": "领取无名勋礼奖励", "desc": "自动领取大月卡/通行证等级奖励", "type": "bool", "default": True},
            {"key": "reward_redemption_code_enable", "name": "自动领取兑换码", "desc": "程序定期拉取最新官方兑换码并尝试激活", "type": "bool", "default": True},
            {"key": "activity_enable", "name": "启用活动功能", "desc": "活动模块总开关", "type": "bool", "default": True},
            {"key": "activity_dailycheckin_enable", "name": "自动签到活动", "desc": "自动点击米游社或游戏内签到面板", "type": "bool", "default": True}
        ]
    },
    {
        "id": "currencywars",
        "name": "货币战争",
        "desc": "全新货币战争玩法自动化策略与积分获取",
        "fields": [
            {"key": "currencywars_enable", "name": "启用货币战争", "desc": "是否自动执行货币战争周常积分获取", "type": "bool", "default": False},
            {"key": "currencywars_type", "name": "博弈模式", "desc": "博弈模式选择", "type": "select", "options": ["normal", "overclock"], "default": "overclock"},
            {"key": "currencywars_rank_difficulty", "name": "职级难度", "desc": "难度档位选择", "type": "select", "options": ["lowest", "current", "highest"], "default": "lowest"},
            {"key": "currencywars_bonus_enable", "name": "自动提取位面饰品", "desc": "领取积分后自动提取饰品消耗沉浸器", "type": "bool", "default": False},
            {"key": "currencywars_fast_mode", "name": "速通模式", "desc": "仅在首领节点装备武器以加快通关效率", "type": "bool", "default": True},
            {"key": "currencywars_strategy", "name": "战术策略", "desc": "阵容与构筑策略模板", "type": "select", "options": ["default", "aglaea"], "default": "default"}
        ]
    },
    {
        "id": "universe",
        "name": "差分宇宙",
        "desc": "差分宇宙及传统模拟宇宙全自动通关与沉浸奖励提取",
        "fields": [
            {"key": "weekly_divergent_enable", "name": "启用差分宇宙", "desc": "每周自动刷满差分宇宙积分", "type": "bool", "default": False},
            {"key": "weekly_divergent_type", "name": "演算模式", "desc": "常规演算 (normal) 或 周期演算 (cycle)", "type": "select", "options": ["cycle", "normal"], "default": "cycle"},
            {"key": "weekly_divergent_level", "name": "难度等级", "desc": "挑战星级难度 (1-6)", "type": "number", "default": 5},
            {"key": "weekly_divergent_bonus_enable", "name": "自动提取沉浸奖励", "desc": "通关后自动提取饰品", "type": "bool", "default": False},
            {"key": "weekly_divergent_stable_mode", "name": "低性能兼容模式", "desc": "提升低配置或云游戏环境下的按键与交互成功率", "type": "bool", "default": False},
            {"key": "universe_enable", "name": "启用传统模拟宇宙", "desc": "使用 Auto_Simulated_Universe 自动化核心通关", "type": "bool", "default": False},
            {"key": "universe_operation_mode", "name": "模拟宇宙运行模式", "desc": "exe 集成运行或源码运行", "type": "select", "options": ["exe", "source"], "default": "exe"},
            {"key": "divergent_station_priority_enable", "name": "启用自定义站点优先级", "desc": "自定义战斗、事件、奖励等区域的选择倾向", "type": "bool", "default": False}
        ]
    },
    {
        "id": "fight",
        "name": "锄大地",
        "desc": "星穹铁道全地图跑图、打怪、掉落物收集自动化",
        "fields": [
            {"key": "fight_enable", "name": "启用锄大地", "desc": "开启大地图自动清怪跑图", "type": "bool", "default": False},
            {"key": "fight_operation_mode", "name": "锄大地运行模式", "desc": "集成模式 (exe) 或源码模式 (source)", "type": "select", "options": ["exe", "source"], "default": "exe"},
            {"key": "fight_team_enable", "name": "自动切换队伍", "desc": "跑图时自动换到专属大世界跑图配队", "type": "bool", "default": False},
            {"key": "fight_team_number", "name": "出战队伍序号", "desc": "队伍预设编号 (1-9)", "type": "text", "default": "7"},
            {"key": "fight_map_version", "name": "地图版本", "desc": "跑图路线版本（常规或黄泉专用路线）", "type": "select", "options": ["不配置", "default", "HuangQuan"], "default": "不配置"},
            {"key": "fight_main_map", "name": "优先星球", "desc": "空间站(1), 雅利洛(2), 罗浮(3), 匹诺康尼(4), 翁法罗斯(5)", "type": "select", "options": ["0", "1", "2", "3", "4", "5"], "default": "0"},
            {"key": "fight_allow_snack_buy", "name": "自动购买秘技零食", "desc": "消耗信用点购买点心并随时补充秘技点", "type": "select", "options": ["不配置", "true", "false"], "default": "不配置"}
        ]
    },
    {
        "id": "immortal",
        "name": "逐光捡金",
        "desc": "高难挑战常驻玩法：混沌回忆、虚构叙事、末日幻影全自动通关与领奖",
        "fields": [
            {"key": "forgottenhall_enable", "name": "启用混沌回忆", "desc": "自动挑战深渊混沌回忆", "type": "bool", "default": False},
            {"key": "purefiction_enable", "name": "启用虚构叙事", "desc": "自动挑战虚构叙事群怪关卡", "type": "bool", "default": False},
            {"key": "apocalyptic_enable", "name": "启用末日幻影", "desc": "自动挑战末日幻影强敌首领", "type": "bool", "default": False}
        ]
    },
    {
        "id": "program",
        "name": "程序",
        "desc": "运行环境、游戏路径、启动器集成、任务完成后行为及窗口设置",
        "fields": [
            {"key": "log_level", "name": "日志输出等级", "desc": "INFO 记录关键流程，DEBUG 打印详细底层日志", "type": "select", "options": ["INFO", "DEBUG"], "default": "INFO"},
            {"key": "game_path", "name": "游戏本体路径", "desc": "本地 StarRail.exe 的完整安装绝对路径", "type": "text", "default": "C:\\Program Files\\Star Rail\\Game\\StarRail.exe"},
            {"key": "update_via_launcher", "name": "通过启动器更新", "desc": "游戏版本更新时自动拉起米哈游启动器并更新客户端", "type": "bool", "default": False},
            {"key": "start_game_timeout", "name": "启动游戏超时时间 (分)", "desc": "从拉起游戏到进入界面的最长等待分钟数", "type": "number", "default": 10},
            {"key": "pause_after_success", "name": "任务成功后暂停", "desc": "单次任务正常完成后在终端暂停以供查看结果", "type": "bool", "default": True},
            {"key": "exit_after_failure", "name": "任务失败后直接退出", "desc": "执行出错时不暂停控制台直接退出", "type": "bool", "default": False},
            {"key": "after_finish", "name": "全部任务完成后操作", "desc": "退出、循环执行、电脑关机、睡眠等", "type": "select", "options": ["None", "Exit", "Loop", "Shutdown", "Sleep", "Hibernate"], "default": "None"},
            {"key": "play_audio", "name": "任务完成提示音", "desc": "任务完成时播放提示音（pa.mp3）", "type": "bool", "default": False},
            {"key": "close_window_action", "name": "窗口关闭行为", "desc": "点击窗口叉号时的行为：ask(询问), minimize(最小化), close(直接退出)", "type": "select", "options": ["ask", "minimize", "close"], "default": "ask"}
        ]
    },
    {
        "id": "cloud",
        "name": "云游戏",
        "desc": "云·星穹铁道专用选项：内置浏览器、全屏、无窗口模式及超时管理",
        "fields": [
            {"key": "cloud_game_enable", "name": "启用云·星穹铁道", "desc": "开启后无论本地是否安装游戏均优先运行云游戏", "type": "bool", "default": True},
            {"key": "browser_type", "name": "浏览器类型", "desc": "集成专用版(integrated)、本地Chrome或Edge", "type": "select", "options": ["integrated", "chrome", "edge"], "default": "integrated"},
            {"key": "cloud_game_fullscreen_enable", "name": "云游戏全屏运行", "desc": "有窗口启动时自动最大化全屏", "type": "bool", "default": True},
            {"key": "cloud_game_use_paid_time", "name": "允许消耗付费时长", "desc": "免费时长用尽时是否允许扣除米云币/畅玩卡时长", "type": "bool", "default": False},
            {"key": "browser_headless_enable", "name": "无窗口后台运行 (Headless)", "desc": "不弹出浏览器窗口，在后台静默运行与抓帧", "type": "bool", "default": False},
            {"key": "browser_headless_restart_on_not_logged_in", "name": "未登录时弹出窗口", "desc": "无窗口模式下检测到登录失效自动弹出窗口供扫码", "type": "bool", "default": True},
            {"key": "cloud_game_max_queue_time", "name": "最大排队等待时间 (分)", "desc": "云游戏高峰期排队的最长容忍时间", "type": "number", "default": 60},
            {"key": "cloud_game_login_timeout", "name": "登录超时时间 (分)", "desc": "等待用户完成扫码登录的最长超时", "type": "number", "default": 20},
            {"key": "browser_scale_factor", "name": "渲染缩放比例", "desc": "画面比例缩放系数，默认 1.0", "type": "number", "default": 1.0}
        ]
    },
    {
        "id": "notify",
        "name": "推送",
        "desc": "任务完成状态与体力信息的消息推送渠道配置",
        "fields": [
            {"key": "notification_enable", "name": "启用消息推送", "desc": "总开关。关闭后所有消息推送将被禁用", "type": "bool", "default": True},
            {"key": "notify_level", "name": "通知级别", "desc": "推送所有通知 (all) 或仅推送错误通知 (error)", "type": "select", "options": ["all", "error"], "default": "all"},
            {"key": "notify_merge", "name": "合并推送消息", "desc": "开启后完整运行结束时将所有通知合并为一条发送", "type": "bool", "default": False},
            {"key": "notify_send_images", "name": "推送图片", "desc": "关闭后推送消息时不再发送截图", "type": "bool", "default": True},
            {"key": "notify_winotify_enable", "name": "启用 Windows 原生通知", "desc": "系统桌面弹窗通知（winotify）", "type": "bool", "default": True},
            {"key": "notify_telegram_enable", "name": "启用 Telegram 通知", "desc": "Telegram Bot 消息推送", "type": "bool", "default": False},
            {"key": "notify_telegram_token", "name": "Telegram 机器人令牌", "desc": "Telegram Bot Token", "type": "text", "default": ""},
            {"key": "notify_telegram_userid", "name": "Telegram 用户/群组 ID", "desc": "接收通知的用户 ID 或群组 ID", "type": "text", "default": ""},
            {"key": "notify_serverchanturbo_enable", "name": "启用 Server酱·Turbo 通知", "desc": "微信推送，适合小白", "type": "bool", "default": False},
            {"key": "notify_serverchanturbo_sctkey", "name": "Server酱·Turbo SendKey", "desc": "在 https://sct.ftqq.com/ 获取的 SendKey", "type": "text", "default": ""},
            {"key": "notify_bark_enable", "name": "启用 Bark 通知", "desc": "iOS Bark APP 推送", "type": "bool", "default": False},
            {"key": "notify_bark_key", "name": "Bark 推送密钥", "desc": "在 Bark APP 中获取的唯一标识符", "type": "text", "default": ""}
        ]
    },
    {
        "id": "misc",
        "name": "杂项",
        "desc": "剧情跳过、自动战斗检测、OCR 加速模式与显示设置",
        "fields": [
            {"key": "autoplot_skip_enable", "name": "剧情自动跳过", "desc": "对话出现跳过按钮时自动点击", "type": "bool", "default": True},
            {"key": "autoplot_click_enable", "name": "对话自动选择", "desc": "出现分支剧情选项时自动选择进行", "type": "bool", "default": True},
            {"key": "auto_battle_detect_enable", "name": "自动战斗检测", "desc": "检测到未开启自动战斗时自动按 V 开启", "type": "bool", "default": True},
            {"key": "ocr_gpu_acceleration", "name": "OCR 加速模式", "desc": "自动选择 (auto), DirectML, CPU 等", "type": "select", "options": ["auto", "onnx_dml", "cpu", "openvino_cpu"], "default": "auto"},
            {"key": "auto_set_resolution_enable", "name": "自动调整分辨率", "desc": "自动将游戏分辨率设为 1920x1080 保证图像匹配精度", "type": "bool", "default": True},
            {"key": "use_background_screenshot", "name": "优先后台截图", "desc": "Windows 下即使窗口被遮挡也可完成自动化识别", "type": "bool", "default": True},
            {"key": "debug_mode_enable", "name": "启用调试模式", "desc": "在屏幕上绘制绿色半透明识别检测框", "type": "bool", "default": False}
        ]
    },
    {
        "id": "account",
        "name": "账号",
        "desc": "游戏账号管理与切换配置",
        "fields": [
            {"key": "locales", "name": "游戏语言/服务器", "desc": "游戏所选语言区域与服区", "type": "select", "options": ["zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR"], "default": "zh_CN"}
        ]
    }
]

def get_config_summary() -> Dict[str, Any]:
    """生成给前端使用的完整配置、分类清单与未知配置项"""
    values = load_march7th_config()
    all_cat_keys = set()
    for cat in SETTING_CATEGORIES:
        for f in cat["fields"]:
            all_cat_keys.add(f["key"])

    special_keys = {"instance_names", "power_plan", "power_plan_keep"}
    unknown_items = []
    for k in sorted(values.keys()):
        if k not in all_cat_keys and k not in special_keys:
            unknown_items.append(k)

    return {
        "values": values,
        "categories": SETTING_CATEGORIES,
        "unknown_items": unknown_items,
        "total_keys": len(values)
    }
