"""会话消息管理:内存为主,JSONL 留档 + 恢复。"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from minicode.llm import AssistantTurn
from minicode.paths import SESSIONS_DIR


# F4(v0.9.100):留档格式版本。当前格式 = 3(消息带 ts;cleared/compacted/
# regenerated 标记可带当时有效上下文 body);2 = 只有消息 ts 与标记计数;
# 1 = v0.9.66 之前(无 ts / 无 schema)。加载侧按这个数**迁移**而不是各处猜形状
# —— 留档格式再变时,新增一个迁移函数、把版本号 +1,消费方只认迁移后的形状。
LOG_SCHEMA_VERSION = 3

# W7:思考摘要进留档的截断上限。全文不落(思考动辄几十 KB,留档会撑爆),
# 截断存 + 真总字数单独带 —— 时间线那句「思考 N 字」说的是真数,不是截后的残数。
REASONING_CLIP = 2000


@dataclass
class SessionSummary:
    path: Path
    time: str
    n_messages: int
    last_user_text: str
    workspace: str = ""      # 留档里记的工作区(老留档没这个字段,给空串)
    first_user_text: str = ""  # 第一条用户消息(v0.9.98):自动标题的原料
    title: str = ""            # 用户手改的标题(v0.9.126):空 = 没改过,照自动派生
    archived: bool = False     # 归档标记:沉底、不删除、也不改任何人的序号来源
    origin: str = ""           # 来源标记(v0.9.160):"sidechat" = 侧聊线程,侧栏不列


def derive_title(text: str, limit: int = 24) -> str:
    """从第一条用户消息派生**会话标题**(纯函数,不调模型、零成本)。

    为什么用第一条而不是侧栏原来展示的"最后一条提问":最后一句会漂
    (会话越长越认不出这段对话本来是干嘛的),第一条是这段会话的"题目"。
    规矩:取第一行;附件标记行([附件] …)不算题目,跳过取下一行;
    折叠空白与 Markdown 修饰符;超长截断并带 …;没有可读内容回空串
    (调用方退回旧文案,不编标题)。
    """
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("[附件]"):
            continue
        clean = re.sub(r"[#*`>_\[\]]+", "", line).strip()
        clean = " ".join(clean.split())
        if not clean:
            continue
        return clean[:limit] + ("…" if len(clean) > limit else "")
    return ""


TITLE_MAX_CHARS = 60         # 手改标题的封顶(列表一行放得下,也够说清一件事)


def normalize_title(raw: str) -> str:
    """手改标题的清洗:换行压成空格、掐长度。存进去什么样,列出来就什么样。"""
    return " ".join(str(raw or "").split())[:TITLE_MAX_CHARS]


def display_title(s: SessionSummary, limit: int = 24) -> str:
    """一条会话顶在列表上的名字 —— **只此一份**。

    以前各处现场 `derive_title(s.first_user_text)`:加"手改标题"这件事若不改这一处,
    表现就是侧栏显示手改名、CLI 的 `/resume` 列表还是第一句问话 —— 同一条会话两个名字。
    """
    return s.title or derive_title(s.first_user_text, limit)


def patch_start_meta(path: Path, **fields) -> str:
    """改这份留档 `session_start` 那一行的元字段(原子替换,绝不留半截文件)。

    老留档可能根本没有 `session_start` 行(v0.9.66 之前没写),那就**补一行**在开头 ——
    把手改的名字丢进虚无比多写一行元数据糟得多。
    """
    p = Path(path)
    if not p.is_file():
        return "这条会话还没有留档(先说一句话再改名)"
    lines = p.read_text(encoding="utf-8").splitlines()
    hit = -1
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "session_start":
            obj.update(fields)
            lines[i] = json.dumps(obj, ensure_ascii=False)
            hit = i
            break
    if hit < 0:
        meta = {"type": "session_start",
                "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))}
        meta.update(fields)
        lines.insert(0, json.dumps(meta, ensure_ascii=False))
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(p)                  # 原子:半截文件会被读成"没有这行"
    return ""


def _start_meta(path: Path) -> dict:
    """留档开头那行 `session_start` 的元数据;没有就回空 dict(老留档确实没有)。"""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return {}
        if isinstance(obj, dict) and obj.get("type") == "session_start":
            return obj
        return {}          # 元数据只可能在最前面:第一句不是它,就是没有
    return {}


def current_title(path: Path, limit: int = 24) -> str:
    """这份留档现在顶着的名字:手改优先,没改过就按第一句问话派生。"""
    p = Path(path)
    if not p.is_file():
        return ""
    meta, first = _start_meta(p), ""
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("role") == "user" \
                and isinstance(obj.get("content"), str):
            first = obj["content"]
            break
    return str(meta.get("title") or "") or derive_title(first, limit)


def set_title(path: Path, title: str) -> str:
    clean = normalize_title(title)
    if not clean:
        return "标题是空的 —— 什么都没改(要说清想改成什么)"
    err = patch_start_meta(path, title=clean)
    return err or f"已改名为「{clean}」"


def set_archived(path: Path, flag: bool) -> str:
    err = patch_start_meta(path, archived=bool(flag))
    if err:
        return err
    return ("已归档(沉到列表末尾,没有删除):/unarchive 可取消"
            if flag else "已取消归档,回到原来的位置")


def _snapshot_body(marker: dict) -> list[dict] | None:
    """读标记里的有效上下文快照；没有/形状坏 = None(走旧日志兼容路径)。"""
    raw = marker.get("body")
    if not isinstance(raw, list):
        return None
    out = []
    for msg in raw:
        if isinstance(msg, dict) and msg.get("role") in ("user", "assistant", "tool"):
            out.append(msg)
    return out


def _drop_after_last_user(messages: list[dict]) -> list[dict]:
    """旧 regenerated 标记的兼容重放：保留最后一句用户消息及其之前的内容。"""
    last_user = max((i for i, m in enumerate(messages)
                     if m.get("role") == "user"), default=-1)
    return list(messages) if last_user < 0 else list(messages[:last_user + 1])


def replay_log(path: Path) -> tuple[list[dict], int]:
    """把 JSONL 重放成有效消息;只做读与解析,便于 GUI 在导航锁外预热。

    返回 (消息列表, 修复的工具配对数);写 resumed/repaired 留档仍由 load_from
    负责,因此预先读一遍不会产生任何磁盘副作用。
    """
    loaded: list[dict] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("role") in ("user", "assistant", "tool"):
            loaded.append(obj)
            continue
        kind = str(obj.get("type") or "")
        body = _snapshot_body(obj)
        if kind == "cleared":
            loaded = body if body is not None else []
        elif kind == "compacted":
            # 旧标记没有 body:当时确实压过,但没有可重放的快照,只能保留旧行为。
            if body is not None:
                loaded = body
        elif kind == "regenerated":
            loaded = body if body is not None else _drop_after_last_user(loaded)
        elif kind == "resumed" and body is not None:
            loaded = body
    return repair_tool_pairs(loaded)


class Session:
    def __init__(self, system_prompt: str, log_dir: Path | None = None,
                 workspace: Path | None = None, origin: str = ""):
        self.messages: list[dict] = [{"role": "system", "content": system_prompt}]
        self._log_dir = Path(log_dir) if log_dir is not None else None
        self._log_path: Path | None = None   # 懒创建:发出第一条消息时才落盘
        # 会话属于哪个工作区:留档里记一份,切换会话时界面能标出"这条不是当前
        # 工作区的记录"。以前这里记的是 Path.cwd(),那是进程启动目录,不是工作区。
        self.workspace = Path(workspace) if workspace is not None else None
        # 来源标记(v0.9.160):建文件那刻写进 session_start("sidechat" = 侧聊
        # 线程)。落盘是懒的,标记必须住在会话本体上等 _ensure_log 一起落,
        # 事后补写要追"文件什么时候出现",追不上。
        self._origin = str(origin or "")

    @property
    def origin(self) -> str:
        return self._origin

    @property
    def log_path(self) -> Path | None:
        return self._log_path

    def _ensure_log(self) -> None:
        if self._log_path is not None or self._log_dir is None:
            return
        self._log_dir.mkdir(parents=True, exist_ok=True)
        base = time.strftime("%Y%m%d_%H%M%S")
        self._log_path = self._log_dir / f"session_{base}.jsonl"
        suffix = 1
        while self._log_path.exists():  # 同秒内可能开多个会话
            suffix += 1
            self._log_path = self._log_dir / f"session_{base}_{suffix}.jsonl"
        entry = {
            "type": "session_start",
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "workspace": str(self.workspace) if self.workspace else "",
            "schema": LOG_SCHEMA_VERSION,   # F4(v0.9.100):留档版本记账
        }
        if self._origin:
            entry["origin"] = self._origin
        self._log_only(entry)

    def fresh_start(self) -> None:
        """完全重置为全新会话(旧留档文件保留在磁盘上,由调用方处置)。"""
        system = [m for m in self.messages if m.get("role") == "system"][:1]
        self.messages = list(system)
        self._log_path = None   # 下一条消息会创建新的留档文件

    def add_user(self, text: str, content=None) -> None:
        """content 可选:多模态消息体(list[dict]);不传则用纯文本 text。"""
        self._append({"role": "user",
                      "content": content if content is not None else text})

    def add_assistant(self, turn: AssistantTurn) -> None:
        msg: dict = {"role": "assistant", "content": turn.text if turn.text else None}
        if turn.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments},
                }
                for tc in turn.tool_calls
            ]
        # W7:思考摘要随留档走 —— 截断存、真字数另记;没有思考就不带键。
        # 老留档没有这两键,消费方一律按"没有"处理(与 ts 同一条规矩),
        # 重启/恢复后时间线的思考段照样能画,不再只剩聊天里那一屏活的。
        reasoning = (turn.reasoning or "").strip()
        if reasoning:
            msg["reasoning"] = _clip(reasoning, REASONING_CLIP)
            msg["reasoning_chars"] = len(reasoning)
        self._append(msg)

    def add_tool_result(self, call_id: str, name: str, content: str,
                        elapsed_ms: int | None = None,
                        hook_ms: int | None = None) -> None:
        msg: dict = {"role": "tool", "tool_call_id": call_id, "content": content}
        # W10:这一步的实测毫秒(handler 全程)随留档走 —— 重启后时间线的
        # 耗时不再靠 ts 秒级差还原(0.2s 的调用会漂成 0s/1s/2s)。没有实测
        # (早退路径/老调用方)就不带键 —— 与 reasoning 同一条规矩。
        if (isinstance(elapsed_ms, int) and not isinstance(elapsed_ms, bool)
                and elapsed_ms >= 0):
            msg["elapsed_ms"] = elapsed_ms
        # H2(v0.9.115):钩子的实测毫秒**单列一个键**,不并进 elapsed_ms。
        # 那个的口径是"handler 全程"(确认框等待都不算在内),把钩子耗时折进去
        # 等于当场改掉那把尺的定义 —— 时间线上"这一步跑了多久"就不是它自己了。
        if (isinstance(hook_ms, int) and not isinstance(hook_ms, bool)
                and hook_ms > 0):
            msg["hook_ms"] = hook_ms
        self._append(msg)

    def clear(self) -> None:
        """清空对话上下文,保留 system prompt。"""
        self._replace_messages([], log_marker="cleared", snapshot=True)

    def load_from(self, path: Path, prepared=None) -> int:
        """按追加日志重放有效上下文,返回恢复的消息条数。

        新日志里的 cleared/compacted/regenerated 标记带 `body` 快照,恢复时以它
        为准;旧日志没有快照时保持兼容:compacted 只能读回旧历史,cleared 清空,
        regenerated 按"最后一条用户消息之后全丢"重放。完整审计行始终留在盘上。
        GUI 可传入 replay_log 在锁外得到的 prepared,避免同一文件解析两遍。
        """
        loaded, fixed = replay_log(path) if prepared is None else prepared
        self._log_path = path  # 后续对话继续写入该文件(标记也得落进这同一份留档)
        self._replace_messages(loaded, log_marker="resumed")
        if fixed:
            self._log_only({"type": "repaired",
                            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "changed": fixed})
        return len(loaded)

    def refresh_system_prompt(self, text: str) -> bool:
        """换掉开头那条 system 提示(跨天时重建日期与课表段)。

        只动内存:留档 JSONL 记的是 user/assistant/tool 三种 role,从来不含
        system 行,所以重建它不影响 `load_from` 恢复旧会话。
        返回是否真的换了 —— 调用方据此决定要不要告诉用户一声。
        """
        if not self.messages or self.messages[0].get("role") != "system":
            return False
        self.messages[0] = {"role": "system", "content": text}
        return True

    def replace_messages(self, msgs: list[dict]) -> None:
        """整体替换上下文(压缩后调用);system 之外的记录留档。"""
        self._replace_messages(
            [m for m in msgs if m.get("role") != "system"],
            log_marker="compacted",
            snapshot=True,
        )

    def drop_last_answer(self) -> int:
        """丢掉最近一次回答(最后那句 user 之后的一切),返回丢掉的条数。

        「重新生成」是**换个答法**,不是撤回提问 —— 用户那句留着。丢掉的行不从留档里
        抹掉,只补一行 `regenerated` 标记(与 cleared/compacted/resumed 同一套追加式
        口径):复盘时看得见这里重答过;代价是恢复整份留档时会把旧答案一起带回来,
        与 `compacted` 现有的行为一致。
        """
        msgs = self.messages
        last_user = max((i for i, m in enumerate(msgs) if m.get("role") == "user"),
                        default=-1)
        if last_user < 0 or last_user == len(msgs) - 1:
            return 0                    # 没提问过,或提问后一个字都还没答
        dropped = len(msgs) - last_user - 1
        self._replace_messages(msgs[:last_user + 1], log_marker="regenerated",
                               snapshot=True)
        return dropped

    def last_user_message(self) -> dict | None:
        """上下文里最后那句用户消息(「重新生成」要照它重跑一遍)。"""
        for m in reversed(self.messages):
            if m.get("role") == "user":
                return m
        return None

    # ------------------------------------------------------------------

    def _replace_messages(self, body: list[dict], log_marker: str,
                          snapshot: bool = False) -> None:
        system = [m for m in self.messages if m.get("role") == "system"][:1]
        self.messages = system + list(body)
        entry = {"type": log_marker,
                 "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "messages": len(self.messages)}
        if snapshot:
            entry["body"] = list(body)
        self._log_only(entry)

    def _append(self, msg: dict) -> None:
        self._ensure_log()   # 只有真实消息才创建留档文件;标记类写入不创建
        # v0.9.66:消息级时间戳。留档与内存同形;**发往模型端点前会被剥掉**
        # (agent._messages_for_request),严格端点不认多余字段。恢复旧留档时
        # 没有这个键 —— 所有消费方都必须把"没有 ts"当正常形状。
        msg = {**msg, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.messages.append(msg)
        self._log_only(msg)

    def _log_only(self, obj: dict) -> None:
        if self._log_path is None:
            return
        with self._log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


INTERRUPTED_TOOL_RESULT = ("程序中断:这一步当时没有跑完,也没有留下结果"
                           "(这条是恢复历史时补记的,不是工具的真实输出)。")


# ------------------------------------------------ 运行轨迹导出(v0.9.98,§6 #22 剩项)

TRACE_CONTENT_LIMIT = 8000   # 单条消息正文进轨迹的上限(工具输出可能非常长)
TRACE_ARGS_LIMIT = 2000      # 单条工具调用的 arguments 上限
TRACE_FORMAT = "yinlu-trace"
TRACE_VERSION = 1


def user_message_at(messages: list[dict], ordinal) -> "tuple[int, dict | None]":
    """第 ordinal(1 起)条用户消息的 (原始下标, 那条消息);找不到回 (-1, None)。

    「第几问」这个坐标的算法**只有一份**:编辑重发、分叉、命令行 /rewind 都从这里数。
    各写一份的话,总有一天一处把工具回执里那句 user 也数进去、另一处不数 ——
    数错一格的后果不是错一句话,是退错文件(R3 那道纪元闸就是为这个装的)。
    编号合法性也在这里统一管:非整数 / <1 / bool 一律算找不到。
    """
    if isinstance(ordinal, bool) or not str(ordinal or "").strip().lstrip("-").isdigit():
        return -1, None
    want = int(str(ordinal).strip())
    if want < 1:
        return -1, None
    count = 0
    for i, m in enumerate(messages or []):
        if m.get("role") == "user":
            count += 1
            if count == want:
                return i, m
    return -1, None


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"…(截断,原 {len(text)} 字)"


def export_trace(messages: list, dest: Path, app_version: str = "") -> dict:
    """把会话消息导成一份**可回放**的运行轨迹 JSON(§6 #22 ZCode 调研剩项)。

    读者是谁(先答这个问题再动手,不然就是下一份"只写不读"的日志):
    **用户报 bug 时交给维护者复现的那份文件** —— 里面有完整的 tool-call 流水
    (谁、什么参数、回了什么、几点),维护者照着能重放出当时的每一步。

    数据从**内存里的 session.messages** 取(它就是留档的同一份事实,连 ts 都带,
    v0.9.66 起)。长正文与长参数按上限截断并**在文件里写明截了几字** ——
    绝不静默给一份看起来完整、其实被剪过的轨迹。任何解析意外都按原样字符串放进
    arguments,绝不为了好看重排一条 tool call。
    """
    payload, out, tool_calls = trace_payload(messages, app_version=app_version)
    try:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    except OSError as e:
        return {"ok": False, "msg": f"轨迹写不进去:{type(e).__name__}: {e}"}
    return {"ok": True, "count": len(out), "tool_calls": tool_calls,
            "path": str(dest), "bytes": dest.stat().st_size}


def trace_payload(messages: list, app_version: str = "") -> "tuple[dict, list, int]":
    """轨迹的**数据构造**(与写盘分离,v0.9.99):export_trace 落文件用,
    feedback_report(R2)把同一份结构内嵌进反馈包用 —— 一份事实两处消费,
    不是两份实现。返回 (payload, 消息行, 工具调用数)。
    """
    out: list[dict] = []
    tool_calls = 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        row = {"role": str(m.get("role") or "")}
        if m.get("ts"):
            row["ts"] = str(m["ts"])
        content = m.get("content")
        if isinstance(content, str) and content:
            row["content"] = _clip(content, TRACE_CONTENT_LIMIT)
        calls = m.get("tool_calls") or []
        if calls:
            seen_calls = []
            for c in calls:
                fn = (c.get("function") or {}) if isinstance(c, dict) else {}
                args = fn.get("arguments")
                if isinstance(args, str):
                    args_text = _clip(args, TRACE_ARGS_LIMIT)
                else:
                    try:
                        args_text = _clip(json.dumps(args, ensure_ascii=False),
                                          TRACE_ARGS_LIMIT)
                    except (TypeError, ValueError):
                        args_text = _clip(str(args), TRACE_ARGS_LIMIT)
                seen_calls.append({"id": str(c.get("id") or ""),
                                   "name": str(fn.get("name") or ""),
                                   "arguments": args_text})
            row["tool_calls"] = seen_calls
            tool_calls += len(seen_calls)
        if m.get("tool_call_id"):
            row["tool_call_id"] = str(m["tool_call_id"])
        if m.get("name"):
            row["name"] = str(m["name"])
        out.append(row)
    payload = {
        "format": TRACE_FORMAT,
        "version": TRACE_VERSION,
        "app_version": app_version,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": ("这份文件是会话留档的导出:含对话原文与工具输出(可能带个人数据),"
                 "分享给别人前请自己过一眼;长内容按上限截断,截过的地方有标记。"),
        "count": len(out),
        "tool_calls": tool_calls,
        "messages": out,
    }
    return payload, out, tool_calls


def repair_tool_pairs(msgs: list[dict]) -> tuple[list[dict], int]:
    """把"assistant 喊了工具却没留下结果"的非法序列补齐,返回 (修好的列表, 改动条数)。

    为什么要修:`add_assistant`(带 tool_calls)与逐条 `add_tool_result` 不是一个事务,
    JSONL 又是逐条追加的 —— 在这两步之间断电、被强关、被 Windows 更新杀掉,留档里就留下
    悬空的 call。恢复出来原样发给任何 OpenAI 兼容端点都会 400,而且**每一轮都 400**(坏
    对儿一直躺在上下文里),用户唯一的自救是 `/clear` 把整个会话清空。压缩(`replace_messages`
    保头+尾)同样可能把一对 call/result 从中间切断,所以这不只是崩溃才有的问题。

    两个方向都管:
    - 悬空 call → 补一条**事实性**的 tool 结果,而不是把那条 call 删掉 —— 删等于抹掉
      "这里断过"这件事,模型会以为工具真跑完了,接着往下编。
    - 孤儿 tool 结果(前面找不到对应的 call)→ 只能丢掉:协议里没有"无主的工具结果"。
      这条改动会算进返回的条数里,不静默。
    """
    pending: dict[str, None] = {}     # 有序集合:当前这批还没闭合的 tool_call id
    out: list[dict] = []
    fixed = 0

    def close_pending() -> None:
        nonlocal fixed
        for cid in pending:
            out.append({"role": "tool", "tool_call_id": cid,
                        "content": INTERRUPTED_TOOL_RESULT})
            fixed += 1
        pending.clear()

    for m in msgs:
        role = m.get("role")
        if role == "tool":
            cid = m.get("tool_call_id")
            if cid in pending:
                del pending[cid]
                out.append(m)
            else:
                fixed += 1        # 无主/重复的工具结果:协议里没有这种位置,只能丢
            continue
        if pending:
            close_pending()       # 下一句话开口前,上一批工具必须先闭合
        out.append(m)
        if role == "assistant":
            pending = dict.fromkeys(
                c.get("id") for c in (m.get("tool_calls") or [])
                if isinstance(c, dict) and c.get("id"))
    if pending:
        close_pending()
    # 一条都没动就交回**原来那个列表对象**:调用方(_messages_for_request)有一针钉
    # "关掉回灌开关时发出去的就是 session.messages 本身,连复制都不做",每一步请求
    # 都白复制一份长列表也是真开销。
    return (msgs, fixed) if not fixed else (out, fixed)


def _content_text(content) -> str:
    """把一条消息的 content 摊平成纯文本(多模态消息只取文字部分)。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and item.get("text"):
                parts.append(str(item["text"]))
            elif item.get("type") == "image_url":
                parts.append("[图片]")
        return "\n".join(parts)
    return ""


# 留档有、协议没有的本地键:发往端点前逐个剥掉 —— 严格端点对未知字段报 400,
# 而且一次没剥干净,表现是"下一轮"莫名 400,回溯不到这一轮。新增留档键时
# 必须来这里登记(与 _messages_for_request 那道出口闸同一处)。
LOCAL_KEYS = ("ts", "reasoning", "reasoning_chars", "elapsed_ms", "hook_ms")


def outbound(messages: list[dict]) -> list[dict]:
    """发往模型端点的消息:剥掉 `ts`/思考摘要这类**本地记账字段**。

    留档里的键比协议多(时间戳是给监控栏/导出用的,思考摘要 W7 起也是),
    而严格端点会对未知字段报 400 —— 所以出口必须净。拷贝剥离,不动
    session.messages 本体。
    """
    return [{k: v for k, v in m.items() if k not in LOCAL_KEYS}
            for m in messages]


def to_markdown(sess: "Session", title: str = "") -> str:
    """把会话导出成 Markdown:只留用户与助手的正文。

    工具调用与工具结果**不进文件** —— 那是过程噪音,分享给同学时只会淹没重点
    (一次搜索就几屏 JSON)。要复盘过程的话,留档 JSONL 本来就在。
    """
    lines = [f"# {title or '引路学长 · 会话记录'}", ""]
    if sess.workspace:
        lines += [f"**工作区**:{sess.workspace}", ""]
    if sess.log_path:
        lines += [f"**留档**:{sess.log_path.name}", ""]
    for msg in sess.messages:
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue                      # 系统提示词与工具往返都跳过
        body = _content_text(msg.get("content")).strip()
        if not body:
            continue
        head = "## 我" if role == "user" else "## 引路学长"
        ts = str(msg.get("ts") or "")[:16]
        if ts:
            head += f"({ts})"          # v0.9.66:旧留档没有 ts 就照旧不带时刻
        lines += [head, "", body, ""]
    return "\n".join(lines).strip() + "\n"


def export_filename(sess: "Session", prefix: str = "引路学长会话") -> str:
    """导出文件名。借用留档名里的时间戳,让导出件与留档一一对得上。"""
    stamp = time.strftime("%Y%m%d-%H%M")
    if sess.log_path is not None:
        m = re.match(r"session_(\d{8})_(\d{4})", sess.log_path.stem)
        if m:
            stamp = f"{m.group(1)}-{m.group(2)}"
    return f"{prefix}-{stamp}.md"


def prune_sessions(log_dir: Path, keep_last: int,
                   protect: "set[Path] | None" = None) -> "list[str]":
    """按保留策略删旧会话留档;keep_last<=0 = 不清理(默认),返回删掉的文件名。

    口径:**只认 keep_last,不玩年龄/体积的花样** —— 一个数讲得清,用户在
    config.json 里写 30 就是"留最近 30 个"。当前会话的留档(protect)永不删,
    哪怕它不在最新 N 个里(理论上是最新,但时钟被手改时宁可不删)。
    """
    keep_last = max(0, int(keep_last or 0))
    if keep_last <= 0 or not log_dir.exists():
        return []
    files = sorted(log_dir.glob("session_*.jsonl"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    protected = {Path(x).resolve() for x in (protect or ()) if x}
    removed: list[str] = []
    for path in files[keep_last:]:
        try:
            if path.resolve() in protected:
                continue
            path.unlink()
        except OSError:
            continue                  # 删不掉(正被占用)留着就好,不碍事
        removed.append(path.name)
    return removed


def search_logs(log_dir: Path, query: str, limit: int = 50,
                snippet_chars: int = 80) -> list[dict]:
    """在所有会话留档里搜关键词,返回 [{"path", "hits", "snippet"}]。

    大小写不敏感的子串匹配 —— 留档以中文为主,上分词器纯属负担,而且会让
    "搜不到"变得无法解释。每条命中给一段上下文片段:界面上要能看见
    "为什么这条算命中",否则用户只能挨个点开试。

    `snippet_chars` 只改片段窗口,默认 80 = 侧栏搜索框现在的样子;模型侧要用
    这段片段直接回答"上次怎么解决的",80 字不够,所以 `search_history` 传更大的数。
    """
    query = (query or "").strip()
    if not query or not log_dir.exists():
        return []
    needle = query.lower()
    lead = min(24, snippet_chars)
    trail = max(snippet_chars - lead, 0)
    out: list[dict] = []
    files = sorted(log_dir.glob("session_*.jsonl"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        hits, snippet = 0, ""
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict) or obj.get("role") not in ("user", "assistant"):
                continue
            content = _content_text(obj.get("content"))
            low = content.lower()
            at = low.find(needle)
            if at < 0:
                continue
            hits += low.count(needle)
            if not snippet:
                start = max(0, at - lead)
                snippet = ("…" if start else "") + \
                    content[start:at + len(query) + trail].replace("\n", " ")
        if hits:
            out.append({"path": path, "hits": hits, "snippet": snippet.strip()})
    out.sort(key=lambda h: h["hits"], reverse=True)
    return out


# ------------------------------------------------------------------ 跨会话记忆

HISTORY_SCAN_FILES = 60      # 一次翻最近多少个留档
HISTORY_TOP_LIMIT = 5        # 最多回几条
HISTORY_SNIPPET_CHARS = 420  # 每条命中的上下文窗口:要够接住"上次那个报错怎么解决的"
HISTORY_TOTAL_CHARS = 2600   # 输出总长上限:几段片段不该把整轮回话挤掉


def history_hits(query: str, top: int = 3, log_dir: Path | None = None,
                 snippet_chars: int = HISTORY_SNIPPET_CHARS,
                 scan_files: int = HISTORY_SCAN_FILES) -> list[dict]:
    """按关键词翻本机历史会话留档,返回
    [{"when", "workspace", "opening", "hits", "snippet"}](按命中次数排序)。

    留档在 `APP_DIR/sessions`,工作区围栏之外 —— `read_file`/`glob`/`grep` 都到不了,
    这是刻意的(里面全是用户自己的话)。这里是一份**受控**出口:只取 role 为
    user/assistant 的正文(工具往返不进结果),对外只给会话时间、工作区目录名与首问,
    绝对路径一个字都不下发。工具侧 `search_history` 与 CLI 的 `/find` 都渲染这份
    结果,同一份算法两处消费。
    """
    q = (query or "").strip()
    if not q:
        return []
    log_dir = Path(log_dir) if log_dir is not None else SESSIONS_DIR
    hits = search_logs(log_dir, q, limit=scan_files, snippet_chars=snippet_chars)
    labels = {s.path: s for s in list_sessions(log_dir, limit=scan_files)}
    out: list[dict] = []
    for hit in hits[:max(top, 1)]:
        s = labels.get(hit["path"])
        out.append({
            "when": (s.time[:16] if s else hit["path"].stem),
            "workspace": (Path(s.workspace).name if s and s.workspace else ""),
            "opening": (s.last_user_text if s else ""),
            "hits": hit["hits"],
            "snippet": hit["snippet"],
        })
    return out


def search_history(ctx, query: str, limit: int = 3) -> str:
    """跨会话检索历史留档(只读工具):学长记起"我们上次聊过什么"的唯一入口。"""
    q = (query or "").strip()
    if not q:
        return "要给一个关键词才能搜历史会话,如 query=\"报错\" / query=\"蓝桥杯\"。"
    try:
        top = max(1, min(int(limit or 3), HISTORY_TOP_LIMIT))
    except (TypeError, ValueError):
        top = 3
    found = history_hits(q, top=top)
    if not found:
        return (f"最近 {HISTORY_SCAN_FILES} 个会话留档里没有提到「{q}」的内容。"
                "没查到就是没查到 —— 别编「我们上次说过」,如实告诉用户并换个关键词再试。")
    lines = [f"在历史会话里找到提到「{q}」的 {len(found)} 段对话"
             f"(翻了最近 {HISTORY_SCAN_FILES} 个留档,按命中次数排序):"]
    used = 0
    for i, h in enumerate(found, start=1):
        head = h["when"]
        if h["workspace"]:
            head += f" · 工作区 {h['workspace']}"
        if h["opening"]:
            head += f" · 那轮开头问的是「{h['opening'][:40]}」"
        block = f"[{i}] {head}(命中 {h['hits']} 次)\n    {h['snippet']}"
        if used + len(block) > HISTORY_TOTAL_CHARS:
            lines.append("（剩下的片段太长没贴出来,可在侧栏搜索框打开对应会话看全文）")
            break
        lines.append(block)
        used += len(block)
    lines.append("口径:只搜你本机留档里的用户与助手正文(不含工具往返);要接着那次往下聊,"
                 "让用户在侧栏搜索框点开该会话,或 CLI 用 /resume。")
    return "\n".join(lines)


@lru_cache(maxsize=128)
def _read_session_summary(path: Path, mtime_ns: int, ctime_ns: int,
                          size: int, inode: int) -> SessionSummary:
    n_messages = 0
    last_user_text = ""
    first_user_text = ""
    workspace = ""
    title = ""
    archived = False
    origin = ""
    started = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime_ns / 1_000_000_000))
    with path.open("r", encoding="utf-8", errors="replace") as lines:
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("type") == "session_start":
                if obj.get("time"):
                    started = obj["time"]
                workspace = str(obj.get("workspace") or "")
                title = str(obj.get("title") or "")
                archived = bool(obj.get("archived"))
                origin = str(obj.get("origin") or "")
            if obj.get("role") in ("user", "assistant", "tool"):
                n_messages += 1
            if obj.get("role") == "user" and isinstance(obj.get("content"), str):
                if not first_user_text:
                    first_user_text = obj["content"]   # 只有第一条入账(标题用)
                last_user_text = obj["content"]
    return SessionSummary(
        path=path, time=started, n_messages=n_messages,
        last_user_text=last_user_text.replace("\n", " ")[:60],
        workspace=workspace, first_user_text=first_user_text,
        title=title, archived=archived, origin=origin,
    )


def list_sessions(log_dir: Path, limit: int = 10) -> list[SessionSummary]:
    """扫描 sessions 目录,按修改时间倒序返回最近的历史会话摘要。"""
    if not log_dir.exists():
        return []
    summaries: list[SessionSummary] = []
    files = []
    for path in log_dir.glob("session_*.jsonl"):
        try:
            files.append((path, path.stat()))
        except OSError:
            continue
    files.sort(key=lambda item: item[1].st_mtime, reverse=True)
    for path, stat in files[:limit]:
        try:
            summary = _read_session_summary(
                path.absolute(), stat.st_mtime_ns, stat.st_ctime_ns,
                stat.st_size, stat.st_ino,
            )
        except OSError:
            continue
        summaries.append(replace(summary, path=path))
    # 归档的沉到末尾,但**不从这里消失**:侧栏 /resume / 分支 / 搜索用的是同一份序号,
    # 一隐藏就把别人的坐标弄破(要"删除"得是另一件明说过的动作,这里不代做)。
    summaries.sort(key=lambda s: s.archived)   # 稳定排序:未归档的相对次序不变
    return summaries


def fork_log_file(source: Path, upto: int, log_dir: Path,
                  workspace=None) -> "tuple[Path, int] | None":
    """从源留档**复制前 upto 条消息**成一份新留档(C4,v0.9.100 会话分支)。

    行级复制而不是经 Session 重放:原消息的 ts(v0.9.66)原样保留 —— 分叉的
    意义就是"从这一刻换个思路再走一遍",时间线被改写等于伪造历史。新文件
    的 session_start 带forked_from(回溯有据);upto<=0 或源文件不存在返回 None。
    """
    try:
        lines = Path(source).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    msgs = [l for l in lines
            if l.strip() and _is_message_line(l)]
    if upto < 1 or upto > len(msgs):
        return None
    keep = msgs[:upto]
    base = time.strftime("%Y%m%d_%H%M%S")
    dest = Path(log_dir) / f"session_{base}_fork.jsonl"
    suffix = 1
    while dest.exists():
        suffix += 1
        dest = Path(log_dir) / f"session_{base}_{suffix}_fork.jsonl"
    head = {"type": "session_start",
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "workspace": str(workspace) if workspace else "",
            "schema": LOG_SCHEMA_VERSION,
            "forked_from": Path(source).name, "fork_upto": upto}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join([json.dumps(head, ensure_ascii=False)]
                               + keep) + "\n", encoding="utf-8")
    return dest, upto


def _is_message_line(line: str) -> bool:
    """这一行是不是消息(而不是 session_start/cleared 等标记)。"""
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return False
    return obj.get("role") in ("user", "assistant", "tool")


def export_trace_tool(ctx, reason: str = "") -> str:
    """export_trace 工具处理器:把**当前会话**导成轨迹文件(工作区根目录)。

    轨迹从 `ctx.session.messages` 现取 —— 那是留档的同一份事实(v0.9.66 起每条
    带 ts),不翻留档文件、不解析 JSONL。没挂 session 的形态(网页版白名单也没
    这只工具)照实说做不到。写在工作区根目录:与「引路学长日历.ics」同一落点
    口径,不新开一个看不见的目录。
    """
    from minicode import __version__
    sess = getattr(ctx, "session", None)
    if sess is None or not getattr(sess, "messages", None):
        return "错误: 现在没有可导出的会话内容(还没说过第一句话)。"
    dest = Path(ctx.workspace) / \
        f"运行轨迹-{time.strftime('%Y%m%d-%H%M%S')}.json"
    r = export_trace(sess.messages, dest, app_version=__version__)
    if not r.get("ok"):
        return f"错误: {r.get('msg') or '导出失败'}"
    return (f"已导出 {r['count']} 条消息(其中工具调用 {r['tool_calls']} 次,"
            f"{r['bytes'] // 1024} KB)→ {dest.name}。"
            "**这份文件是对话原文与工具输出,交给别人前请用户自己过一眼**;"
            "复现问题只需要它,不必再截图。")
