"""直接从三月七小助手目录读取官方元数据与静态配置（不维护本地副本）。

全部采用纯 AST / 文件解析，避免导入 March7thAssistant 模块时触发副作用或依赖 PySide6。
"""
import ast
import json
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple
from ruamel.yaml import YAML

from .config import require_assistant_dir

# exe 模式下按 (目录, mtime) 缓存 m7a.exe --list --json 的结果，避免频繁启动子进程
_exe_tasks_cache: Dict[Tuple[str, float], Dict[str, str]] = {}


def _resolve_base(assistant_dir: Optional[str] = None) -> str:
    if assistant_dir:
        base = os.path.abspath(assistant_dir)
        if not os.path.isdir(base):
            raise FileNotFoundError(f"指定的三月七小助手目录不存在：{base}")
        return base
    return require_assistant_dir()


def _extract_top_level_assign(file_path: str, var_name: str) -> ast.AST:
    """解析 Python 文件并提取指定顶层变量赋值的右侧 AST 节点。"""
    if not os.path.isfile(file_path):
        raise FileNotFoundError(f"未在三月七小助手目录中找到文件：{file_path}")
    try:
        with open(file_path, "r", encoding="utf-8-sig") as f:
            tree = ast.parse(f.read(), filename=file_path)
    except Exception as e:
        raise ValueError(f"解析文件失败 ({file_path}): {e}") from e

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == var_name:
                    return node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == var_name and node.value is not None:
                return node.value

    raise ValueError(f"文件 {file_path} 中未找到定义 {var_name}")


def _eval_call_args(
    call: ast.Call,
    positional_names: Tuple[str, ...],
) -> Dict[str, Any]:
    """将位置参数 + 关键字参数全为字面量的 dataclass 构造调用解析为 dict。"""
    result: Dict[str, Any] = {}
    for idx, arg in enumerate(call.args):
        if idx < len(positional_names):
            result[positional_names[idx]] = ast.literal_eval(arg)
    for kw in call.keywords:
        if kw.arg is not None:
            result[kw.arg] = ast.literal_eval(kw.value)
    return result


def load_channel_tutorials(assistant_dir: Optional[str] = None) -> Dict[str, str]:
    """从小助手目录的 module/channel_tutorials.py 读取全部推送渠道配置教程。"""
    base = _resolve_base(assistant_dir)
    path = os.path.join(base, "module", "channel_tutorials.py")
    value_node = _extract_top_level_assign(path, "TUTORIALS")
    try:
        data = ast.literal_eval(value_node)
    except Exception as e:
        raise ValueError(f"解析推送教程数据失败 ({path}): {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"推送教程数据格式无效 ({path})")
    return {str(k): str(v) for k, v in data.items()}


def _notifier_supports_image(base: str, channel_id: str) -> bool:
    """通过 AST 检测 module/notification/<channel_id>.py 是否覆写 _get_supports_image 返回 True。"""
    path = os.path.join(base, "module", "notification", f"{channel_id}.py")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            tree = ast.parse(f.read(), filename=path)
    except Exception:
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_get_supports_image":
            for stmt in node.body:
                if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Constant):
                    if stmt.value.value is True:
                        return True
    return False


def _load_providers_from_example_yaml(base: str) -> List[Dict[str, Any]]:
    """当打包版缺少 module/channel_catalog.py 时，直接从小助手目录的 config.example.yaml 推导推送渠道。"""
    example_path = os.path.join(base, "assets", "config", "config.example.yaml")
    if not os.path.isfile(example_path):
        raise FileNotFoundError(
            f"未在三月七小助手目录中找到推送渠道定义（module/channel_catalog.py 或 assets/config/config.example.yaml）：{base}"
        )
    try:
        y = YAML()
        with open(example_path, "r", encoding="utf-8-sig") as f:
            data = y.load(f)
    except Exception as e:
        raise ValueError(f"解析示例配置失败 ({example_path}): {e}") from e

    if not isinstance(data, dict):
        raise ValueError(f"示例配置格式无效：{example_path}")

    order: List[str] = []
    params_by_id: Dict[str, List[Dict[str, Any]]] = {}

    for key, val in data.items():
        if not isinstance(key, str) or not key.startswith("notify_"):
            continue
        if key in ("notify_template", "notify_level", "notify_merge", "notify_send_images"):
            continue
        if key.endswith("_enable"):
            pid = key[len("notify_"):-len("_enable")]
            if pid and pid not in params_by_id:
                order.append(pid)
                params_by_id[pid] = []

    for key, val in data.items():
        if not isinstance(key, str) or not key.startswith("notify_") or key.endswith("_enable"):
            continue
        for pid in order:
            prefix = f"notify_{pid}_"
            if key.startswith(prefix):
                pname = key[len(prefix):]
                comment = ""
                ca = getattr(data, "ca", None)
                if ca and key in ca.items:
                    item_comment = ca.items[key]
                    if len(item_comment) > 2 and item_comment[2] is not None:
                        comment = str(item_comment[2].value).lstrip("# ").strip()
                p_type = "bool" if isinstance(val, bool) else ("number" if isinstance(val, int) else "text")
                if any(s in pname.lower() for s in ("secret", "token", "password", "key")):
                    if p_type == "text":
                        p_type = "password"
                params_by_id[pid].append({
                    "name": pname,
                    "title": pname,
                    "description": comment,
                    "type": p_type,
                })
                break

    return [
        {
            "id": pid,
            "display_name": pid,
            "description": "",
            "support_image": False,
            "has_tutorial": False,
            "params": params_by_id[pid],
        }
        for pid in order
    ]


def load_notify_providers(assistant_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """从小助手目录读取全部推送渠道元数据（优先 module/channel_catalog.py，exe 打包版回退到其 config.example.yaml）。"""
    base = _resolve_base(assistant_dir)
    catalog_path = os.path.join(base, "module", "channel_catalog.py")
    if not os.path.isfile(catalog_path):
        return _load_providers_from_example_yaml(base)

    channels_node = _extract_top_level_assign(catalog_path, "CHANNELS")
    if not isinstance(channels_node, (ast.Tuple, ast.List)):
        raise ValueError(f"推送渠道定义格式无效 ({catalog_path})")

    try:
        tutorials = load_channel_tutorials(base)
    except Exception:
        tutorials = {}

    providers: List[Dict[str, Any]] = []
    for ch_node in channels_node.elts:
        if not isinstance(ch_node, ast.Call):
            continue
        # Channel(id, name, icon, description, fields) —— 同时兼容位置参数与关键字参数
        ch_nodes: Dict[str, ast.AST] = {}
        for idx, arg in enumerate(ch_node.args):
            if idx < 5:
                ch_nodes[("id", "name", "icon", "description", "fields")[idx]] = arg
        for kw in ch_node.keywords:
            if kw.arg is not None:
                ch_nodes[kw.arg] = kw.value
        if "id" not in ch_nodes or "name" not in ch_nodes or "fields" not in ch_nodes:
            continue
        cid = str(ast.literal_eval(ch_nodes["id"]))
        display_name = str(ast.literal_eval(ch_nodes["name"]))
        description = str(ast.literal_eval(ch_nodes["description"])) if "description" in ch_nodes else ""
        fields_node = ch_nodes["fields"]
        if not isinstance(fields_node, (ast.Tuple, ast.List)):
            continue

        params: List[Dict[str, Any]] = []
        prefix = f"notify_{cid}_"
        for field_node in fields_node.elts:
            if not isinstance(field_node, ast.Call):
                continue
            f_info = _eval_call_args(
                field_node,
                ("key", "label", "kind", "description", "required", "secret", "choices", "placeholder"),
            )
            full_key = str(f_info.get("key") or "")
            if not full_key:
                continue
            pname = full_key[len(prefix):] if full_key.startswith(prefix) else full_key
            kind = str(f_info.get("kind") or "text")
            is_secret = bool(f_info.get("secret", False))
            choices = f_info.get("choices") or ()

            if kind == "switch":
                ui_type = "bool"
            elif kind == "choice" and choices:
                ui_type = "select"
            elif kind == "number":
                ui_type = "number"
            elif kind == "multiline":
                ui_type = "textarea"
            elif kind == "secret" or is_secret:
                ui_type = "password"
            else:
                ui_type = "text"

            param_entry: Dict[str, Any] = {
                "name": pname,
                "title": str(f_info.get("label") or pname),
                "description": str(f_info.get("description") or ""),
                "type": ui_type,
                "required": bool(f_info.get("required", False)),
            }
            if choices:
                param_entry["options"] = [str(c) for c in choices]
            if f_info.get("placeholder"):
                param_entry["placeholder"] = str(f_info["placeholder"])
            params.append(param_entry)

        providers.append({
            "id": cid,
            "display_name": display_name,
            "description": description,
            "support_image": _notifier_supports_image(base, cid),
            "has_tutorial": cid in tutorials,
            "params": params,
        })

    if not providers:
        raise ValueError(f"未能从 {catalog_path} 解析出任何推送渠道")
    return providers


def load_available_tasks(assistant_dir: Optional[str] = None) -> Dict[str, str]:
    """从小助手目录读取可用任务清单（优先 utils/tasks.py，打包版尝试调用 m7a.exe --list --json）。"""
    base = _resolve_base(assistant_dir)
    tasks_py = os.path.join(base, "utils", "tasks.py")
    if os.path.isfile(tasks_py):
        value_node = _extract_top_level_assign(tasks_py, "AVAILABLE_TASKS")
        try:
            data = ast.literal_eval(value_node)
        except Exception as e:
            raise ValueError(f"解析任务列表失败 ({tasks_py}): {e}") from e
        if not isinstance(data, dict) or not data:
            raise ValueError(f"任务列表格式无效或为空：{tasks_py}")
        return {str(k): str(v) for k, v in data.items()}

    m7a_exe = os.path.join(base, "m7a.exe")
    if os.path.isfile(m7a_exe):
        cache_key = (base, os.path.getmtime(m7a_exe))
        if cache_key in _exe_tasks_cache:
            return dict(_exe_tasks_cache[cache_key])
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["MARCH7TH_CONFIG_READONLY"] = "1"
            proc = subprocess.run(
                [m7a_exe, "--list", "--json"],
                cwd=base,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                items = json.loads(proc.stdout.strip())
                if isinstance(items, list) and items:
                    parsed = {str(it["id"]): str(it["name"]) for it in items if isinstance(it, dict) and "id" in it}
                    if parsed:
                        _exe_tasks_cache[cache_key] = parsed
                        return dict(parsed)
        except Exception as e:
            raise ValueError(f"通过 {m7a_exe} --list --json 读取任务清单失败: {e}") from e

    raise FileNotFoundError(
        f"未在三月七小助手目录中找到任务清单（utils/tasks.py 或 m7a.exe）：{base}"
    )
