# -*- coding: utf-8 -*-
"""
种星时间 —— 星布谷地（PetitPlanet）游玩时长统计工具（本地后端）
- 纯 Python 标准库，零第三方依赖，完全离线运行（HTTP 仅监听 127.0.0.1）
- 历史回溯：解析游戏本地日志 NativeSDK.log（进程真实启动 InitGlobalEnv）
  与 output_log.txt（内嵌页启动 zfb_init / 退出 zfb_shutdown），精确还原每次游玩区间
- 实时监测：每 3 秒通过 Windows Toolhelp 快照检测 PetitPlanet.exe 进程，
  即使异常退出/闪退未写 shutdown 日志，也能用进程起止时间兜底
- 跨零点处理：按自然日切分时长（同时提供“整段算给启动日”的参考口径）
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
import winreg
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

IS_FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

SETTINGS_FILE = DATA_DIR / "settings.json"
LIVE_STATE_FILE = DATA_DIR / "live_state.json"
LIVE_SESSIONS_FILE = DATA_DIR / "live_sessions.json"

DEFAULT_PORT = 18765
PORT_RANGE = range(18765, 18786)
RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "XingBuGuDiTimeTracker"

LOCAL_LOW_ROOT = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "AppData" / "LocalLow"
DEFAULT_GAME_DIR = LOCAL_LOW_ROOT / "miHoYo" / "星布谷地"

CONFIG = {
    "gameExeName": "PetitPlanet.exe",
    "localLowDir": str(DEFAULT_GAME_DIR),
}


def _has_game_logs(p: Path) -> bool:
    try:
        return (p / "logs" / "NativeSDK.log").is_file() or (p / "output_log.txt").is_file()
    except Exception:
        return False


def find_game_dir(local_low: Path, explicit_dir: str = "") -> Path:
    """自动定位当前 Windows 用户的星布谷地日志目录（纯函数，可独立单测）。"""
    default_dir = local_low / "miHoYo" / "星布谷地"
    if explicit_dir:
        ep = Path(explicit_dir)
        if _has_game_logs(ep) or ep.is_dir():
            return ep
    if _has_game_logs(default_dir) or default_dir.is_dir():
        return default_dir

    # 默认目录不存在时，自动在 LocalLow 下常见位置查找含 NativeSDK/output_log 的目录
    mihoyo_subs = set()
    try:
        mdir = local_low / "miHoYo"
        if mdir.is_dir():
            mihoyo_subs = {p for p in mdir.iterdir() if p.is_dir()}
    except Exception:
        pass
    candidates = list(mihoyo_subs)
    try:
        candidates.extend(
            p for p in local_low.iterdir()
            if p.is_dir() and ("星布谷地" in p.name or "PetitPlanet" in p.name)
        )
    except Exception:
        pass
    for p in candidates:
        if _has_game_logs(p):
            return p
    for p in candidates:
        if p in mihoyo_subs and (p / "logs").is_dir():
            return p
    if explicit_dir:
        return Path(explicit_dir)
    return default_dir


cfg_path = BASE_DIR / "config.json"
_cfg_override_dir = ""
if cfg_path.exists():
    try:
        _loaded_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        CONFIG.update(_loaded_cfg)
        _cfg_override_dir = str(_loaded_cfg.get("localLowDir", "") or "")
    except Exception:
        pass

GAME_DIR = find_game_dir(LOCAL_LOW_ROOT, _cfg_override_dir)
CONFIG["localLowDir"] = str(GAME_DIR)
SDK_LOG = GAME_DIR / "logs" / "NativeSDK.log"
OUT_LOG = GAME_DIR / "output_log.txt"

DEFAULT_SETTINGS = {
    "dailyGoalMinutes": 120,
    "mergeGapSeconds": 0,  # 0 = 严格按进程起止计算；>0 时合并间隔不超过该秒数的相邻会话
}

_lock = threading.RLock()
_cache = {"ts": 0.0, "stats": None, "live": None}
_live_cache = {"running": False, "openStart": None, "ts": 0.0}
_last_client_poll = time.time()


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def load_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def save_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    s.update(load_json(SETTINGS_FILE, {}))
    return s


def fmt_hms(seconds: float, short: bool = False) -> str:
    s = max(0, int(round(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if short:
        if h > 0:
            return f"{h}小时{m}分"
        if m > 0:
            return f"{m}分{sec}秒"
        return f"{sec}秒"
    return f"{h:02d}:{m:02d}:{sec:02d}"


def parse_mmdd_hms(mmdd: str, hms: str, ref_year: int) -> dt.datetime:
    month, day = int(mmdd[:2]), int(mmdd[2:])
    sec_f = float(hms)
    hh, mi = int(sec_f // 10000), int((sec_f % 10000) // 100)
    ss = sec_f % 100
    whole = int(ss)
    micro = int(round((ss - whole) * 1_000_000))
    year = ref_year
    # 跨年边界保护：例如次年 1 月读取上一年 12 月日志
    try:
        cand = dt.datetime(year, month, day, hh, mi, min(whole, 59), min(micro, 999999))
        now = dt.datetime.now()
        if cand.year == now.year and (cand - now).days > 200:
            cand = cand.replace(year=year - 1)
        return cand
    except ValueError:
        return dt.datetime(ref_year, 1, 1)


SDK_LINE_RE = re.compile(r"^\[MiHoYoSDK:(\d{4})/(\d{6}\.\d+):")
OUT_LINE_RE = re.compile(r"^\[(\d{4})/(\d{6}\.\d+):[^\]]+\]\s*(.*)$")


# ---------------------------------------------------------------------------
# 进程检测（Toolhelp32Snapshot，无需拉起 tasklist 子进程）
# ---------------------------------------------------------------------------
def is_game_running() -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE or snapshot is None:
        # 兜底方案：tasklist
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", f"IMAGENAME eq {CONFIG['gameExeName']}", "/NH"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).decode("gbk", errors="replace")
            return CONFIG["gameExeName"].lower() in out.lower()
        except Exception:
            return False

    found = False
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(pe))
        target = CONFIG["gameExeName"].lower()
        while ok:
            if pe.szExeFile.lower() == target:
                found = True
                break
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


# ---------------------------------------------------------------------------
# 历史日志解析
# ---------------------------------------------------------------------------
def parse_log_sessions() -> tuple[list[dict], list[dt.datetime]]:
    """返回 (会话列表, SDK 启动时间列表)。会话 dict 含 start/end/open/estimated/source。"""
    sdk_starts: list[dt.datetime] = []
    if SDK_LOG.exists():
        try:
            year = dt.datetime.fromtimestamp(SDK_LOG.stat().st_mtime).year
            raw = SDK_LOG.read_bytes().decode("utf-8", errors="replace")
            for line in raw.splitlines():
                m = SDK_LINE_RE.match(line)
                if m and "InitGlobalEnv" in line:
                    sdk_starts.append(parse_mmdd_hms(m.group(1), m.group(2), year))
        except Exception:
            pass

    sessions: list[dict] = []
    last_activity_by_idx: dict[int, dt.datetime] = {}
    cur: dict | None = None

    if OUT_LOG.exists():
        try:
            year = dt.datetime.fromtimestamp(OUT_LOG.stat().st_mtime).year
            raw = OUT_LOG.read_bytes().decode("utf-8", errors="replace")
            for line in raw.splitlines():
                m = OUT_LINE_RE.match(line)
                if not m:
                    continue
                ts = parse_mmdd_hms(m.group(1), m.group(2), year)
                msg = m.group(3)
                if "zfb_init" in msg and "Started browser" in msg:
                    if cur is not None:
                        # 上一次会话未收到 shutdown（异常退出），以当前已知的最后活动时间兜底
                        # 注意：cur["start"] 要到后面匹配 SDK 启动时间时才赋值，这里可能为 None
                        prev_start = cur["start"] or cur["zfb_start"]
                        prev_last = last_activity_by_idx.get(cur["_i"], prev_start)
                        cur["end"] = max(prev_last, prev_start)
                        cur["open"] = False
                        cur["estimated"] = True
                        sessions.append(cur)
                    cur = {"start": None, "zfb_start": ts, "_i": len(sessions), "open": True, "estimated": False}
                    last_activity_by_idx[cur["_i"]] = ts
                elif "zfb_shutdown" in msg:
                    if cur is not None:
                        cur["end"] = ts
                        cur["open"] = False
                        cur["estimated"] = False
                        sessions.append(cur)
                        cur = None
                else:
                    if cur is not None and ts >= cur["zfb_start"]:
                        last_activity_by_idx[cur["_i"]] = ts
        except Exception:
            pass

    # 处理末尾仍未关闭的会话（游戏正在运行 or 上次异常退出）
    open_log_session = None
    if cur is not None:
        proc = is_game_running()
        if proc:
            cur["end"] = None  # 正在运行
            cur["open"] = True
            open_log_session = cur
        else:
            # cur["start"] 此时尚未赋值（后面才用 SDK 时间回填），兜底改用 zfb_init 时间
            cur_start = cur["start"] or cur["zfb_start"]
            last_t = last_activity_by_idx.get(cur["_i"], cur_start)
            cur["end"] = max(last_t, cur_start)
            cur["open"] = False
            cur["estimated"] = True
        sessions.append(cur)
    else:
        # 游戏已启动但 zfb_init 尚未出现（前几十秒加载阶段）：用进程监控的 live_open_start 兜底
        pass

    # 将 zfb_init 匹配到最近的、尚未使用的 NativeSDK InitGlobalEnv（进程真正启动时刻，提前 1~30 秒）
    used_sdk = set()
    for s in sorted(sessions, key=lambda x: x["zfb_start"]):
        z = s["zfb_start"]
        best_idx, best_s = None, None
        for i, t in enumerate(sdk_starts):
            if i in used_sdk:
                continue
            diff = (z - t).total_seconds()
            if 0 <= diff <= 120 and (best_s is None or t > best_s):
                best_idx, best_s = i, t
        if best_idx is not None:
            s["start"] = best_s
            used_sdk.add(best_idx)
        else:
            s["start"] = z
        s.pop("zfb_start", None)
        s.pop("_i", None)
        s["source"] = "log"

    return [s for s in sessions if s.get("start") is not None], sdk_starts


# ---------------------------------------------------------------------------
# 实时状态合并
# ---------------------------------------------------------------------------
def update_live_state() -> dict:
    """每 3 秒更新一次进程状态，返回实时运行信息。"""
    now = time.time()
    with _lock:
        if now - _live_cache["ts"] < 2.5:
            cached = dict(_live_cache)
            return cached

        proc_running = is_game_running()
        live_closed = load_json(LIVE_SESSIONS_FILE, [])
        # openStart 仅保存在本进程内存：关窗停止服务后不会留下过期 openStart 导致下次误算时长
        open_start = _live_cache.get("openStart")
        if proc_running:
            if open_start is None:
                open_start = now
        else:
            if open_start is not None and now - open_start >= 2:
                live_closed.append({"start": open_start, "end": now})
                # 只保留最近 500 条实时兜底记录
                save_json(LIVE_SESSIONS_FILE, live_closed[-500:])
            open_start = None

        _live_cache.update(running=proc_running, openStart=open_start, ts=now)
        return dict(_live_cache)


def build_all_sessions(refresh_logs: bool = False) -> list[dict]:
    now_dt = dt.datetime.now()
    now_ts = now_dt.timestamp()
    with _lock:
        need_parse = refresh_logs or _cache.get("logSessions") is None or (now_ts - _cache.get("logTs", 0) > 10)
        if need_parse:
            log_sessions, _ = parse_log_sessions()
            _cache["logSessions"] = log_sessions
            _cache["logTs"] = now_ts

    log_sessions = _cache["logSessions"]
    live_st = update_live_state()
    live_closed = load_json(LIVE_SESSIONS_FILE, [])
    live_open_start = live_st["openStart"] if live_st["running"] else None

    # 合并实时兜底会话：与日志会话起点相差 120 秒以内或高度重叠的视为同一次
    merged: list[dict] = []
    for s in log_sessions:
        e = s["end"].timestamp() if s["end"] else now_ts
        st = s["start"].timestamp()
        merged.append({
            "start": st, "end": e, "open": s["open"],
            "estimated": s["estimated"], "source": s["source"],
        })

    for lc in live_closed:
        ls, le = float(lc["start"]), float(lc["end"])
        dup = False
        for ms in merged:
            overlap = min(le, ms["end"]) - max(ls, ms["start"])
            min_len = max(1.0, min(le - ls, ms["end"] - ms["start"]))
            if abs(ls - ms["start"]) < 120 or overlap / min_len > 0.6 or (ls >= ms["start"] - 30 and le <= ms["end"] + 180):
                dup = True
                break
        if not dup and le > ls:
            merged.append({"start": ls, "end": le, "open": False, "estimated": True, "source": "live"})

    # 处理当前正在运行的会话（可能还没写出 zfb_init，或日志会话未关闭）
    has_open_log = any(m["open"] for m in merged)
    if live_st["running"]:
        if has_open_log:
            for m in merged:
                if m["open"] and live_open_start:
                    # SDK InitGlobalEnv 已匹配时以日志 start 为准；否则取更早的 live_open_start
                    m["start"] = min(m["start"], live_open_start)
                    m["end"] = now_ts
        elif live_open_start is not None:
            merged.append({
                "start": live_open_start, "end": now_ts,
                "open": True, "estimated": False, "source": "live",
            })
    else:
        # 进程已退出但日志里还挂着 open（极短窗口期），将其闭合到最近时间
        for m in merged:
            if m["open"]:
                m["open"] = False
                m["end"] = now_ts
                m["estimated"] = True

    merged = [m for m in merged if m["end"] - m["start"] >= 1]
    merged.sort(key=lambda x: x["start"])
    return merged


def merge_intervals(sessions: list[dict], gap_seconds: float) -> list[tuple[float, float, bool]]:
    if not sessions:
        return []
    items = sorted([(s["start"], s["end"], s.get("estimated", False)) for s in sessions], key=lambda x: x[0])
    out = [[items[0][0], items[0][1], items[0][2]]]
    for st, en, est in items[1:]:
        last = out[-1]
        if st <= last[1] + gap_seconds:
            last[1] = max(last[1], en)
            last[2] = last[2] and est
        else:
            out.append([st, en, est])
    return [(a, b, c) for a, b, c in out]


# ---------------------------------------------------------------------------
# 统计计算
# ---------------------------------------------------------------------------
def compute_stats() -> dict:
    settings = get_settings()
    merge_gap = float(settings.get("mergeGapSeconds", 0))
    sessions = build_all_sessions()
    intervals = merge_intervals(sessions, merge_gap)

    today = dt.date.today()
    daily_map: dict[str, dict] = {}

    def ensure_day(d: dt.date) -> dict:
        key = d.isoformat()
        if key not in daily_map:
            daily_map[key] = {
                "date": key, "seconds": 0.0, "segments": [],
                "firstStart": None, "lastEnd": None,
            }
        return daily_map[key]

    for st, en, est in intervals:
        # 遍历该区间跨过的每个自然日
        cur_day = dt.datetime.fromtimestamp(st).date()
        last_day = dt.datetime.fromtimestamp(max(st, en - 0.001)).date()
        while cur_day <= last_day:
            d0 = dt.datetime.combine(cur_day, dt.time(0, 0)).timestamp()
            d1 = d0 + 86400.0
            a, b = max(st, d0), min(en, d1)
            if b > a:
                entry = ensure_day(cur_day)
                entry["seconds"] += b - a
                seg = {
                    "start": a, "end": b, "duration": b - a,
                    "fromPrevDay": st < d0, "toNextDay": en > d1,
                    "estimated": est,
                }
                entry["segments"].append(seg)
                if entry["firstStart"] is None or a < entry["firstStart"]:
                    entry["firstStart"] = a
                if entry["lastEnd"] is None or b > entry["lastEnd"]:
                    entry["lastEnd"] = b
            cur_day += dt.timedelta(days=1)

    # 整段算给启动日的口径（用于解释跨零点差异）
    by_start_day: dict[str, float] = {}
    for st, en, _ in intervals:
        d = dt.datetime.fromtimestamp(st).date().isoformat()
        by_start_day[d] = by_start_day.get(d, 0.0) + (en - st)

    def day_payload(d: dt.date) -> dict:
        key = d.isoformat()
        e = daily_map.get(key, {"seconds": 0.0, "segments": [], "firstStart": None, "lastEnd": None})
        segs = sorted(e["segments"], key=lambda x: x["start"])
        d1_ts = dt.datetime.combine(d, dt.time(0, 0)).timestamp() + 86400.0
        last_end_str = None
        if e["lastEnd"]:
            last_end_str = dt.datetime.fromtimestamp(e["lastEnd"]).strftime("%H:%M")
        # 若最后一局跨过 0 点未闭合在 d1，展示真实的次日结束时刻
        real_ends = []
        for st, en, _ in intervals:
            d0_ts = d1_ts - 86400.0
            if st < d1_ts and en > d0_ts:
                real_ends.append(en)
        if real_ends:
            re_max = max(real_ends)
            re_dt = dt.datetime.fromtimestamp(re_max)
            if re_max > d1_ts + 1:
                last_end_str = "次日" + re_dt.strftime("%H:%M")
            else:
                last_end_str = re_dt.strftime("%H:%M")
        return {
            "date": key,
            "seconds": int(round(e["seconds"])),
            "pretty": fmt_hms(e["seconds"]),
            "short": fmt_hms(e["seconds"], short=True),
            "hours": round(e["seconds"] / 3600.0, 2),
            "sessionCount": len(segs),
            "firstStart": dt.datetime.fromtimestamp(e["firstStart"]).strftime("%H:%M") if e["firstStart"] else None,
            "lastEnd": last_end_str,
            "bySessionStartSeconds": int(round(by_start_day.get(key, 0.0))),
            "segments": [
                {
                    **s,
                    "startText": dt.datetime.fromtimestamp(s["start"]).strftime("%H:%M:%S"),
                    "endText": dt.datetime.fromtimestamp(s["end"]).strftime("%H:%M:%S"),
                    "short": fmt_hms(s["duration"], short=True),
                }
                for s in segs
            ],
        }

    today_info = day_payload(today)
    yest_info = day_payload(today - dt.timedelta(days=1))
    before_info = day_payload(today - dt.timedelta(days=2))

    # 近 30 天柱状图
    last30 = []
    for i in range(29, -1, -1):
        d = today - dt.timedelta(days=i)
        info = day_payload(d)
        label = "今天" if i == 0 else ("昨天" if i == 1 else f"{d.month}/{d.day}")
        last30.append({
            "date": info["date"], "label": label, "seconds": info["seconds"],
            "short": info["short"], "sessionCount": info["sessionCount"],
            "isToday": i == 0, "isYesterday": i == 1,
        })

    # 公测以来每日热力图数据
    all_dates = sorted(daily_map.keys())
    first_date = all_dates[0] if all_dates else today.isoformat()
    heatmap = []
    if all_dates:
        d = dt.date.fromisoformat(first_date)
        while d <= today:
            info = daily_map.get(d.isoformat())
            heatmap.append({"date": d.isoformat(), "seconds": int(round(info["seconds"])) if info else 0})
            d += dt.timedelta(days=1)

    total_seconds = sum(v["seconds"] for v in daily_map.values())
    active_days = sum(1 for v in daily_map.values() if v["seconds"] >= 60)
    longest_date, longest_sec = max(((k, v["seconds"]) for k, v in daily_map.items()), key=lambda x: x[1]) if daily_map else (today.isoformat(), 0)

    recent_sessions = sorted(sessions, key=lambda x: x["start"], reverse=True)[:100]
    sessions_out = []
    for s in recent_sessions:
        st_dt = dt.datetime.fromtimestamp(s["start"])
        en_dt = dt.datetime.fromtimestamp(s["end"])
        sessions_out.append({
            "start": st_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "end": "进行中" if s["open"] else en_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "date": st_dt.strftime("%Y-%m-%d"),
            "duration": max(0, int(round(s["end"] - s["start"]))),
            "short": fmt_hms(s["end"] - s["start"], short=True),
            "open": s["open"], "estimated": s["estimated"],
            "crossMidnight": st_dt.date() != en_dt.date(),
            "source": s["source"],
        })

    cur_open = next((s for s in sessions if s["open"]), None)
    live_cur_sec = max(0.0, time.time() - cur_open["start"]) if cur_open else 0.0

    return {
        "serverTime": time.time(),
        "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "gameRunning": cur_open is not None or is_game_running(),
        "currentSessionSeconds": int(round(live_cur_sec)),
        "today": today_info,
        "yesterday": yest_info,
        "dayBefore": before_info,
        "last30": last30,
        "heatmap": heatmap,
        "totals": {
            "allSeconds": int(round(total_seconds)),
            "allShort": fmt_hms(total_seconds, short=True),
            "sessionCount": len(sessions),
            "activeDays": active_days,
            "firstDate": first_date,
            "longestDate": longest_date,
            "longestSeconds": int(round(longest_sec)),
            "longestShort": fmt_hms(longest_sec, short=True),
            "avgActiveSeconds": int(round(total_seconds / max(1, active_days))),
            "avgActiveShort": fmt_hms(total_seconds / max(1, active_days), short=True),
        },
        "recentSessions": sessions_out,
        "settings": settings,
        "paths": {
            "gameDir": str(GAME_DIR),
            "sdkLogExists": SDK_LOG.exists(),
            "outLogExists": OUT_LOG.exists(),
        },
    }


# ---------------------------------------------------------------------------
# 开机自启（HKCU Run，普通用户权限即可，无需管理员）
# ---------------------------------------------------------------------------
def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, RUN_VALUE_NAME)
            return bool(val)
    except Exception:
        return False


def set_autostart(enable: bool) -> bool:
    if enable:
        if IS_FROZEN:
            cmd = f'"{sys.executable}" --quiet'
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else Path(sys.executable))
            cmd = f'"{exe}" "{BASE_DIR / "tracker.py"}" --quiet'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY) as k:
            winreg.SetValueEx(k, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_VALUE_NAME)
        except FileNotFoundError:
            pass
    return is_autostart_enabled()


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------
class TrackerHTTPServer(ThreadingHTTPServer):
    # Windows 下 SO_REUSEADDR 会允许多个进程重复绑定同一端口，必须关闭以保证单实例
    allow_reuse_address = False
    daemon_threads = True


MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".woff2": "font/woff2",
}


def find_edge() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
    ]
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
            val, _ = winreg.QueryValueEx(k, "")
            candidates.insert(0, val)
    except Exception:
        pass
    for p in candidates:
        if p and Path(p).is_file():
            return p
    return None


BROWSER_PROFILE_DIR = BASE_DIR / "BrowserProfile"


def _ensure_browser_profile() -> str:
    """初始化工具专属的 Edge 配置目录（禁用账号同步提示与首次运行向导）。"""
    prof = BROWSER_PROFILE_DIR
    default_dir = prof / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    if not prefs_path.is_file():
        prefs = {
            "signin": {"allowed": False, "autologin_enabled": False},
            "sync": {"disabled": True},
            "browser": {"has_seen_welcome_page": True, "check_default_browser": False},
        }
        try:
            prefs_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return str(prof)


def _is_edge_process_window(hwnd) -> bool:
    """确认窗口句柄属于 msedge.exe 进程，避免误碰其他软件窗口。"""
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        h_proc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h_proc:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                return buf.value.lower().endswith("\\msedge.exe") or buf.value.lower().endswith("/msedge.exe")
            return False
        finally:
            kernel32.CloseHandle(h_proc)
    except Exception:
        return False


def _find_existing_app_window():
    """查找当前已打开的 Edge 独立应用窗口句柄（严格限定 msedge.exe 且排除普通标签页）。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        hits = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(hwnd, _lparam):
            try:
                if user32.IsWindowVisible(hwnd):
                    n = user32.GetWindowTextLengthW(hwnd)
                    if n > 0:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(hwnd, buf, n + 1)
                        t = buf.value.replace("\u200b", "").replace("\u200e", "")
                        if t.startswith("种星时间") and "Microsoft Edge" not in t:
                            if _is_edge_process_window(hwnd):
                                hits.append(hwnd)
            except Exception:
                pass
            return True

        user32.EnumWindows(WNDENUMPROC(cb), 0)
        return hits[0] if hits else None
    except Exception:
        return None


def _get_pwa_app_id() -> str:
    try:
        id_file = DATA_DIR / "pwa_app_id.txt"
        if id_file.is_file():
            v = id_file.read_text(encoding="utf-8").strip()
            if v:
                return v
    except Exception:
        pass
    return "mdjbodlgealdbiggeehcemhakapikekc"


def _is_pwa_installed_in_profile(prof: str, app_id: str) -> bool:
    """判断工具专属浏览器配置目录中是否已安装该 PWA（换电脑后默认未安装，回退普通独立窗口）。"""
    if not app_id:
        return False
    try:
        res_dir = Path(prof) / "Default" / "Web Applications" / "Manifest Resources" / app_id
        if res_dir.is_dir():
            return True
    except Exception:
        pass
    try:
        prefs = Path(prof) / "Default" / "Preferences"
        if prefs.is_file():
            s = prefs.read_text(encoding="utf-8", errors="ignore")
            if f"_crx__{app_id}" in s or f'"app_id":"{app_id}"' in s:
                return True
    except Exception:
        pass
    return False


def _build_app_launch_args(edge: str, prof: str, url: str, pwa_installed: bool) -> list[str]:
    """生成 Edge 窗口启动参数（纯函数）：已装 PWA 用 --app-id 开透明标题栏，否则回退 --app。"""
    base = [
        edge,
        f"--user-data-dir={prof}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-features=SyncPromo,SigninPromo,EdgeAutoSignin,AutoSignin,SignInAutoPrompt",
    ]
    if pwa_installed and url == f"http://127.0.0.1:{PORT_RANGE[0]}/":
        app_id = _get_pwa_app_id()
        if app_id:
            return base + ["--window-size=1080,740", f"--app-id={app_id}"]
    return base + [
        "--install-autogenerated-theme=246,204,82",
        "--window-size=1080,740",
        "--window-position=60,36",
        f"--app={url}",
    ]


def _ensure_desktop_shortcut() -> None:
    """首次运行时自动在桌面创建快捷方式（纯 ctypes COM，无第三方依赖，适配任意解压目录与桌面重定向）。"""
    if sys.platform != "win32":
        return
    try:
        # 若直接在压缩包预览里双击（未解压、运行在临时目录），不生成桌面快捷方式，避免临时清理后失效
        temp_root = str(Path(os.environ.get("TEMP", str(BASE_DIR))).resolve()).lower()
        if str(BASE_DIR.resolve()).lower().startswith(temp_root):
            return
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        def mk_guid(d1, d2, d3, d4hex):
            return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*bytes.fromhex(d4hex)))

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        buf = ctypes.create_unicode_buffer(260)
        desktop_dir = str(Path.home() / "Desktop")
        # CSIDL_DESKTOPDIRECTORY = 0x0010，兼容 OneDrive 重定向后的桌面路径
        if shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
            desktop_dir = buf.value
        lnk_path = Path(desktop_dir) / "种星时间.lnk"
        if lnk_path.exists():
            return

        exe = Path(sys.executable)
        if IS_FROZEN:
            target_exe = str(exe)
            link_args = "--open-app"
        else:
            pythonw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
            target_exe = str(pythonw if pythonw.exists() else exe)
            link_args = f'"{Path(__file__).resolve()}" --open-app'
        ico_path = str(WEB_DIR / "media" / "app-icon.ico")

        ole32.CoInitializeEx(None, 0x2)
        clsid = mk_guid(0x00021401, 0x0000, 0x0000, "C000000000000046")
        iid_sl = mk_guid(0x000214F9, 0x0000, 0x0000, "C000000000000046")
        iid_pf = mk_guid(0x0000010B, 0x0000, 0x0000, "C000000000000046")

        def vcall(obj_addr, idx, restype, *args, argtypes=None):
            vtbl = ctypes.cast(ctypes.c_void_p(obj_addr), ctypes.POINTER(ctypes.c_void_p)).contents.value
            addr = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[idx]
            ftype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *((argtypes or [])))
            return ftype(addr)(obj_addr, *args)

        p_sl = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid_sl), ctypes.byref(p_sl))
        if hr != 0 or not p_sl.value:
            return
        obj = p_sl.value
        HRESULT = ctypes.c_long
        W = wintypes.LPCWSTR
        try:
            vcall(obj, 20, HRESULT, target_exe, argtypes=[W])  # SetPath
            vcall(obj, 9, HRESULT, str(BASE_DIR), argtypes=[W])  # SetWorkingDirectory
            vcall(obj, 11, HRESULT, link_args, argtypes=[W])  # SetArguments
            if Path(ico_path).is_file():
                vcall(obj, 17, HRESULT, ico_path, 0, argtypes=[W, ctypes.c_int])  # SetIconLocation
            vcall(obj, 7, HRESULT, "种星时间", argtypes=[W])  # SetDescription
            p_pf = ctypes.c_void_p()
            hr_qi = vcall(obj, 0, HRESULT, ctypes.addressof(iid_pf), ctypes.addressof(p_pf),
                          argtypes=[ctypes.c_void_p, ctypes.c_void_p])
            if hr_qi == 0 and p_pf.value:
                vcall(p_pf.value, 6, HRESULT, str(lnk_path), True, argtypes=[W, wintypes.BOOL])  # Save
                vcall(p_pf.value, 2, ctypes.c_ulong)
            ctypes.windll.shell32.SHChangeNotify(0x00020000, 0x0005, str(lnk_path), None)
        finally:
            vcall(obj, 2, ctypes.c_ulong)
    except Exception:
        pass


def open_app_window(url: str) -> None:
    """用专属 Edge 配置以 --app 打开独立应用窗口（布谷黄标题栏、专属小星球图标）。

    若窗口已经打开，则直接还原并置顶已有窗口，避免重复开多个窗口。
    """
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            existing_hwnd = _find_existing_app_window()
            if existing_hwnd:
                user32.ShowWindow(existing_hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(existing_hwnd)
                return
        except Exception:
            pass

    edge = find_edge()
    if edge:
        try:
            prof = _ensure_browser_profile()
            base_args = [
                edge,
                f"--user-data-dir={prof}",
                "--profile-directory=Default",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--disable-features=SyncPromo,SigninPromo,EdgeAutoSignin,AutoSignin,SignInAutoPrompt",
            ]
            # 优先使用已安装 PWA（window-controls-overlay 透明标题栏）；新电脑未安装 PWA 时自动回退 --app 独立窗口
            app_id = _get_pwa_app_id()
            args = _build_app_launch_args(
                edge, prof, url,
                pwa_installed=_is_pwa_installed_in_profile(prof, app_id),
            )
            subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        except Exception:
            pass
    webbrowser.open(url)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 静默日志

    def _send(self, code: int, body: bytes, content_type: str, extra_headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self):
        global _last_client_poll
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            self._send_json({"ok": True, "time": time.time(), "idleSeconds": round(time.time() - _last_client_poll, 1)})
            return
        if path == "/api/stats":
            _last_client_poll = time.time()
            try:
                if "refresh=1" in self.path:
                    with _lock:
                        _cache["logSessions"] = None
                        _cache["stats"] = None
                with _lock:
                    if _cache.get("stats") is None or time.time() - _cache.get("statsTs", 0) > 1.5:
                        _cache["stats"] = compute_stats()
                        _cache["statsTs"] = time.time()
                    payload = dict(_cache["stats"])
                    # 实时校正游戏运行状态与当前会话秒数（避免缓存的 1.5s 延迟）
                    _cache["statsTs"] = time.time()
                self._send_json(payload)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return
        if path == "/api/autostart":
            self._send_json({"enabled": is_autostart_enabled()})
            return
        if path == "/api/export.csv":
            sessions = build_all_sessions(refresh_logs=True)
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["序号", "开始时间", "结束时间", "时长(秒)", "时长", "是否跨零点", "备注"])
            for i, s in enumerate(sorted(sessions, key=lambda x: x["start"]), 1):
                st_dt = dt.datetime.fromtimestamp(s["start"])
                en_dt = dt.datetime.fromtimestamp(s["end"])
                note = "进行中" if s["open"] else ("异常退出估算" if s["estimated"] else "正常退出")
                w.writerow([
                    i, st_dt.strftime("%Y-%m-%d %H:%M:%S"),
                    en_dt.strftime("%Y-%m-%d %H:%M:%S"),
                    int(round(s["end"] - s["start"])),
                    fmt_hms(s["end"] - s["start"], short=True),
                    "是" if st_dt.date() != en_dt.date() else "否",
                    note,
                ])
            body = ("\ufeff" + buf.getvalue()).encode("utf-8")
            fname = f"xingbugudi-sessions-{dt.date.today().isoformat()}.csv"
            self._send(200, body, "text/csv; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="{fname}"'})
            return

        # 静态文件
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send(404, b"Not Found", "text/plain; charset=utf-8")
            return
        ctype = MIME_MAP.get(target.suffix.lower(), "application/octet-stream")
        self._send(200, target.read_bytes(), ctype)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            self._send_json({"error": "无效的 JSON"}, 400)
            return

        if path == "/api/settings":
            s = get_settings()
            if "dailyGoalMinutes" in data:
                try:
                    gm = max(10, min(1440, int(data["dailyGoalMinutes"])))
                    s["dailyGoalMinutes"] = gm
                except Exception:
                    pass
            if "mergeGapSeconds" in data:
                try:
                    mg = int(data["mergeGapSeconds"])
                    s["mergeGapSeconds"] = mg if mg in (0, 60, 180, 300, 600) else 0
                except Exception:
                    pass
            save_json(SETTINGS_FILE, s)
            with _lock:
                _cache["stats"] = None
            self._send_json({"ok": True, "settings": s})
            return

        if path == "/api/autostart":
            enabled = set_autostart(bool(data.get("enabled")))
            self._send_json({"ok": True, "enabled": enabled})
            return

        if path == "/api/shutdown":
            self._send_json({"ok": True, "message": "后台统计服务已停止"})
            # 延迟关闭，确保响应先送达客户端；daemon 线程会随主线程退出
            def _stop():
                time.sleep(0.4)
                self.server.shutdown()
            threading.Thread(target=_stop, daemon=True).start()
            return

        self._send_json({"error": "Not Found"}, 404)


def start_idle_auto_exit(server, idle_seconds: int = 25):
    """按需模式：页面每 5 秒拉取一次 /api/stats 作为心跳；窗口关闭超过 idle_seconds 后自动退出后台。"""
    def loop():
        while True:
            time.sleep(3)
            if time.time() - _last_client_poll > idle_seconds:
                threading.Thread(target=server.shutdown, daemon=True).start()
                break
    t = threading.Thread(target=loop, daemon=True)
    t.start()


def start_background_watcher():
    def loop():
        while True:
            try:
                update_live_state()
                # 游戏运行时更频繁刷新日志缓存
                if _live_cache["running"]:
                    with _lock:
                        _cache["stats"] = None
            except Exception:
                pass
            time.sleep(3)
    t = threading.Thread(target=loop, daemon=True)
    t.start()


def start_window_styler():
    """在 Windows 上持续为独立应用窗口设置统一标题栏配色与专属图标。

    仅作用于标题含“种星时间”且非普通 Edge 标签页（不含 Microsoft Edge）的窗口，
    避免影响用户其他浏览器窗口。纯 ctypes 调用，任何异常均静默忽略。
    """
    if sys.platform != "win32":
        return

    ico_path = str((WEB_DIR / "media" / "app-icon.ico").resolve())
    if not os.path.isfile(ico_path):
        return

    def loop():
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            dwmapi = ctypes.windll.dwmapi

            # COLORREF = 0x00BBGGRR
            caption_color = wintypes.DWORD(0x0052CCF6)   # #F6CC52 布谷黄
            text_color = wintypes.DWORD(0x0036414E)      # #4E4136 深棕墨色
            border_color = wintypes.DWORD(0x0052CCF6)    # 边框同色

            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x00000010
            WM_SETICON = 0x0080
            h_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 128, 128, LR_LOADFROMFILE)
            h_tiny = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)

            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

            def apply_style(hwnd):
                try:
                    # Windows 11 标题栏/文字/边框着色（Windows 10 不支持时返回非 0，静默忽略）
                    dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_color), 4)  # DWMWA_CAPTION_COLOR
                    dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_color), 4)      # DWMWA_TEXT_COLOR
                    dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_color), 4)    # DWMWA_BORDER_COLOR
                    if h_small:
                        user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)   # ICON_SMALL
                    if h_tiny:
                        user32.SendMessageW(hwnd, WM_SETICON, 4, h_tiny)    # ICON_SMALL2
                    if h_big:
                        user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)     # ICON_BIG
                except Exception:
                    pass

            while True:
                try:
                    def _cb(hwnd, _lparam):
                        try:
                            if user32.IsWindowVisible(hwnd):
                                n = user32.GetWindowTextLengthW(hwnd)
                                if n > 0:
                                    buf = ctypes.create_unicode_buffer(n + 1)
                                    user32.GetWindowTextW(hwnd, buf, n + 1)
                                    t = buf.value
                                    if t.startswith("种星时间") and "Microsoft Edge" not in t:
                                        if _is_edge_process_window(hwnd):
                                            apply_style(hwnd)
                        except Exception:
                            pass
                        return True

                    user32.EnumWindows(WNDENUMPROC(_cb), 0)
                except Exception:
                    pass
                time.sleep(2.0)
        except Exception:
            return

    threading.Thread(target=loop, daemon=True).start()


def find_running_server() -> int | None:
    for port in PORT_RANGE:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.4) as r:
                if r.status == 200:
                    return port
        except Exception:
            continue
    return None


def main():
    global _last_client_poll
    raw_args = list(sys.argv[1:])
    # 绿色版直接双击 exe 时无任何参数：默认等价于 --open-app（弹出窗口 + 关窗按需退出）
    if IS_FROZEN and not raw_args:
        raw_args = ["--open-app"]
    args = set(raw_args)
    if "--toggle-autostart" in args:
        cur = is_autostart_enabled()
        now = set_autostart(not cur)
        print("开机自启已" + ("开启" if now else "关闭"))
        return

    if "--backfill" in args or "--cli" in args:
        st = compute_stats()
        print(f"今天:     {st['today']['pretty']}  ({st['today']['sessionCount']} 段)")
        print(f"昨天:     {st['yesterday']['pretty']}  ({st['yesterday']['sessionCount']} 段)")
        print(f"前天:     {st['dayBefore']['pretty']}  ({st['dayBefore']['sessionCount']} 段)")
        print(f"累计时长: {st['totals']['allShort']}  活跃天数: {st['totals']['activeDays']}")
        if "--cli" in args:
            return

    open_browser = "--open" in args or "--open-app" in args
    if open_browser:
        _ensure_desktop_shortcut()
    existing = find_running_server()
    if existing is not None:
        if open_browser:
            open_app_window(f"http://127.0.0.1:{existing}/")
        return

    server = None
    chosen_port = None
    for port in PORT_RANGE:
        try:
            server = TrackerHTTPServer(("127.0.0.1", port), Handler)
            chosen_port = port
            break
        except OSError:
            continue
    if server is None:
        return

    url = f"http://127.0.0.1:{chosen_port}/"
    _last_client_poll = time.time()
    start_background_watcher()
    start_window_styler()
    # 双击图标打开的窗口属于“按需模式”：关窗后自动退出后台；仅 --quiet（开机常驻开关）持续后台运行
    if open_browser and "--quiet" not in args:
        start_idle_auto_exit(server, idle_seconds=25)
    # 后台预热统计，不阻塞端口监听
    threading.Thread(target=lambda: compute_stats(), daemon=True).start()
    if open_browser:
        threading.Timer(0.5, lambda: open_app_window(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        # 所有统计数据均已即时写入磁盘，直接结束进程，避免浏览器残留长连接线程阻塞进程退出
        os._exit(0)


if __name__ == "__main__":
    main()
