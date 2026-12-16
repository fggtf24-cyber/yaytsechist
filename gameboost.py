"""Яйцечист — оптимизация как в AntiLag (github.com/AmbitiousPilots/AntiLag),
очистка диска как в Razer Cortex System Booster, очистка памяти как в Mem Reduct.

    python gameboost.py             — окно программы (сама запросит права администратора)
    python gameboost.py --scan      — только посчитать мусор, ничего не удаляя
    python gameboost.py --selftest  — самопроверка
    python gameboost.py --update    — обновиться с GitHub без окна
    python gameboost.py --agent     — фоновый агент (таймер 0.5 мс + автоочистка RAM), запускается планировщиком
    python gameboost.py --uninstall ПУТЬ — открыть «Удаление программ» с программой этого ярлыка или exe (меню Проводника)

Перенос программ на другой диск — как FolderMove и Steam Mover: копия на новом диске, на старом месте junction.
"""
import _winapi, base64, codecs, csv, ctypes, fnmatch, glob, hashlib, heapq, io, json, os, re, shutil, stat, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, winreg
from array import array
from difflib import SequenceMatcher
from ctypes import byref, sizeof, wintypes
from pathlib import Path

STATE = Path(os.environ["LOCALAPPDATA"]) / "GameBoost" / "state.json"
SHOW_FLAG = STATE.with_name("show")  # просьба к агенту показать окно
AGENT_MUTEX = "GameBoostAgent"
AUTO_LOG = STATE.with_name("auto.json")  # когда агент чистил в последний раз; отдельно, чтобы не спорить с окном за state.json
FROZEN = getattr(sys, "frozen", False)  # запущено как Яйцечист.exe (PyInstaller)
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
EXE = sys.executable if FROZEN else sys.executable.replace("python.exe", "pythonw.exe")
SCRIPT = "" if FROZEN else f'"{os.path.abspath(__file__)}" '  # аргументы перед флагами
AGENT_ARGS = SCRIPT + "--agent"
GUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I)
HIVES = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}

# Всё ниже — ровно то, что делает 68WAntiLagApp.exe v0.0.3α (сверено по декомпилированному коду).
# План: копия активного плана, переименованная, с этими значениями от сети и от батареи.
POWER_TWEAKS = [
    ("SUB_PROCESSOR", "CPMINCORES", "100"),  # без парковки ядер
    ("SUB_PROCESSOR", "CPMINCORES1", "100"),  # то же для E-ядер
    ("2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226", "0"),  # USB не засыпает
    ("0d7dbae2-4294-402a-ba8e-26777e8488cd", "309dce9b-bef4-4119-9921-a851fb12f0f4", "1"),  # слайд-шоу обоев на паузе
    ("02f815b5-a5cf-4c84-bf20-649d1f75d3d8", "4c793e7d-a264-42e1-87d3-7a0d2f523ccd", "1"),  # таймер JavaScript: макс.
    ("SUB_SLEEP", "STANDBYIDLE", "0"),  # не уходить в сон
    ("19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a", "0"),  # Wi-Fi без экономии
    ("SUB_PROCESSOR", "PERFBOOSTMODE", "2"),  # турбобуст: агрессивный
    ("SUB_PROCESSOR", "PROCTHROTTLEMIN", "100"),  # процессор не сбрасывает частоту
    ("SUB_PROCESSOR", "PROCTHROTTLEMAX", "100"),
    ("SUB_PROCESSOR", "PROCTHROTTLEMIN1", "100"),  # то же для E-ядер
    ("SUB_PROCESSOR", "PROCTHROTTLEMAX1", "100"),
    ("SUB_PROCESSOR", "75b0ae3f-bce0-45a7-8c89-c9611c25e100", "0"),  # макс. частота: без ограничения
    ("SUB_PROCESSOR", "DISTRIBUTEUTIL", "0"),
    ("SUB_PCIEXPRESS", "ASPM", "0"),  # PCIe без энергосбережения
    ("SUB_DISK", "DISKIDLE", "0"),  # диск не отключается
    ("SUB_PROCESSOR", "SYSCOOLPOL", "1"),  # активное охлаждение
    ("SUB_NONE", "245d8541-3943-4422-b025-13a784f679b7", "1"),  # тип схемы: производительность
]
UNHIDE = ("CPMINCORES", "75b0ae3f-bce0-45a7-8c89-c9611c25e100", "PERFBOOSTMODE")  # показать в панели питания
REG_TWEAKS = [
    ("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", 42),
    ("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2),  # аппаратное планирование GPU
    ("HKCU", r"Software\Microsoft\GameBar", "AllowAutoGameMode", 0),  # игровой режим Windows — выкл.
    ("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 0),
    ("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 0),  # Game DVR — выкл.
    ("HKCU", r"System\GameConfigStore", "GameDVR_FSEBehaviorMode", 2),
    ("HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
    ("HKLM", r"SOFTWARE\Microsoft\PolicyManager\default\ApplicationManagement\AllowGameDVR", "value", 0),
    ("HKLM", r"SOFTWARE\Microsoft\PolicyManager\current\device\ApplicationManagement", "AllowGameDVR", 0),
    # Сверх AntiLag: с Win10 2004 таймер не глобальный — этим ключом Win11 снова применяет его ко всем процессам
    ("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel", "GlobalTimerResolutionRequests", 1),
]
BCD = {"useplatformtick": "yes", "disabledynamictick": "yes", "useplatformclock": None}  # None — удалить

ntdll, k32 = ctypes.WinDLL("ntdll"), ctypes.WinDLL("kernel32")
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
k32.FlushFileBuffers.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
k32.GetCurrentProcess.restype = wintypes.HANDLE
k32.SetProcessInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)


def run(*args):
    r = subprocess.run(args, capture_output=True, text=True, encoding="oem", errors="replace",
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode, r.stdout + r.stderr


def ps(cmd):
    return run("powershell", "-NoProfile", "-NonInteractive", "-Command", cmd)


def guid(*args):
    code, out = run(*args)
    m = GUID.search(out)
    return m.group(0) if code == 0 and m else None


def reg_get(hive, path, name):
    try:
        with winreg.OpenKey(HIVES[hive], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_set(hive, path, name, value):
    """value=None — удалить параметр; int — DWORD; str — строка."""
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    try:
        if value is None:
            with winreg.OpenKey(HIVES[hive], path, 0, access) as k:
                winreg.DeleteValue(k, name)
        else:
            kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
            with winreg.CreateKeyEx(HIVES[hive], path, 0, access) as k:
                winreg.SetValueEx(k, name, 0, kind, value)
    except FileNotFoundError:
        pass


def parse_bcd(text):
    """{параметр: 'yes'/'no'} из вывода `bcdedit /enum {current}` (только наши параметры)."""
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].lower() in BCD:
            found[parts[0].lower()] = "yes" if parts[1].lower() in ("yes", "да") else "no"
    return found


def bcd_apply(values):
    for name in BCD:
        if values.get(name):
            run("bcdedit", "/set", name, values[name])
        else:
            run("bcdedit", "/deletevalue", name)


# ---------- оптимизация (как AntiLag) ----------

class PowerThrottling(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


def set_timer(on):
    """NtSetTimerResolution: 5000 * 100 нс = 0.5 мс. Держится, пока жив процесс."""
    if on:
        # Win11 игнорирует таймер невидимых процессов (наш агент в трее как раз такой).
        # Отказ от этого по документации SetProcessInformation: IGNORE_TIMER_RESOLUTION (4) = выкл.
        pt = PowerThrottling(1, 4, 0)
        k32.SetProcessInformation(k32.GetCurrentProcess(), 4, byref(pt), sizeof(pt))  # ProcessPowerThrottling
    cur = wintypes.ULONG()
    ntdll.NtSetTimerResolution(5000, on, byref(cur))
    return cur.value / 10000


def query_timer():
    lo, hi, cur = wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
    ntdll.NtQueryTimerResolution(byref(lo), byref(hi), byref(cur))
    return cur.value / 10000


powrprof = ctypes.WinDLL("powrprof")
powrprof.PowerGetActiveScheme.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
powrprof.PowerReadFriendlyName.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))
k32.LocalFree.argtypes = (ctypes.c_void_p,)


def plan_name():
    """Через API, а не текст powercfg: тот идёт в кодировке консоли, и в нерусской Windows кириллица становится «???»."""
    g = ctypes.c_void_p()
    if powrprof.PowerGetActiveScheme(None, byref(g)):
        return "—"
    try:
        size = wintypes.DWORD()
        powrprof.PowerReadFriendlyName(None, g, None, None, None, byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if powrprof.PowerReadFriendlyName(None, g, None, None, buf, byref(size)):
            return "—"
        return ctypes.wstring_at(buf) or "—"
    finally:
        k32.LocalFree(g)


def enable():
    """Применяет всё, что делает AntiLag, и запоминает прежние значения для отката."""
    st = {}
    orig = guid("powercfg", "/getactivescheme")
    new = orig and guid("powercfg", "-duplicatescheme", orig)
    if new:
        run("powercfg", "-changename", new, "Яйцечист", "Копия плана AntiLag Supreme Performance")
        for s in UNHIDE:
            run("powercfg", "-attributes", "SUB_PROCESSOR", s, "-ATTRIB_HIDE")
        for sub, setting, value in POWER_TWEAKS:
            for mode in ("/setacvalueindex", "/setdcvalueindex"):
                run("powercfg", mode, new, sub, setting, value)
        run("powercfg", "/setactive", new)
        st["power"] = [orig, new]
    # AntiLag бэкапит часть этих значений не из того ключа реестра — у нас каждое берётся из своего
    st["reg"] = [[h, p, n, reg_get(h, p, n)] for h, p, n, _ in REG_TWEAKS]
    for h, p, n, v in REG_TWEAKS:
        reg_set(h, p, n, v)
    code, out = run("bcdedit", "/enum", "{current}")
    if code == 0:
        st["bcd"] = parse_bcd(out)
        bcd_apply(BCD)
    return st


def disable(st):
    if p := st.get("power"):
        run("powercfg", "/setactive", p[0])
        run("powercfg", "-delete", p[1])
        for s in UNHIDE:
            run("powercfg", "-attributes", "SUB_PROCESSOR", s, "+ATTRIB_HIDE")
    for h, p, n, prev in st.get("reg", []):
        reg_set(h, p, n, prev)
    if "bcd" in st:
        bcd_apply(st["bcd"])


def wanted(st):
    """Нужен ли фоновый агент. tray_on — держать его всегда, даже без оптимизации и автоочистки."""
    return bool(st["applied"] or st["auto_on"] or st["int_on"] or st["tray_on"])


def sync_agent(st):
    """Фоновый агент живёт в Планировщике: старт при входе, с правами админа, без лимита времени."""
    if wanted(st):
        a, exe = AGENT_ARGS.replace("'", "''"), EXE.replace("'", "''")
        ps(f"$t=Get-ScheduledTask GameBoost -EA 0; if(-not $t -or $t.Actions[0].Execute -ne '{exe}' -or $t.Actions[0].Arguments -ne '{a}'){{"
           "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0;"
           f"Register-ScheduledTask GameBoost -Action (New-ScheduledTaskAction -Execute '{exe}' -Argument '{a}') "
           "-Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) -Settings $s -RunLevel Highest -Force|Out-Null};"
           "Start-ScheduledTask GameBoost")
    else:
        ps("Unregister-ScheduledTask GameBoost -Confirm:$false -EA 0")  # сам агент завершится, увидев state.json


def agent_running():
    return ps("(Get-ScheduledTask GameBoost -EA 0).State")[1].strip() == "Running"


def open_gui():
    subprocess.Popen(f'"{EXE}" {SCRIPT}--window', env=fresh_env(), creationflags=subprocess.DETACHED_PROCESS)


def agent_alive():
    """Мьютекс создан с правами администратора, поэтому обычному процессу в него «отказано», и это тоже значит «есть»."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    return bool(k.OpenMutexW(0x100000, False, AGENT_MUTEX)) or ctypes.get_last_error() == 5  # SYNCHRONIZE, ACCESS_DENIED


def wake_agent():
    """Повторный запуск: окно открывает уже работающий агент, поэтому нет ни второй копии, ни запроса прав."""
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: иначе окно не сможет выйти на передний план
    SHOW_FLAG.touch()


def watch_show():
    while True:
        time.sleep(.3)
        if SHOW_FLAG.exists():
            SHOW_FLAG.unlink(missing_ok=True)
            open_gui()


def exit_label():
    """Таймер 0.5 мс живёт, пока жив агент: только при включённой оптимизации выход меняет отклик."""
    return tr("Выход (таймер 0.5 мс отключится)", "Exit (0.5 ms timer will stop)") if load()["applied"] else tr("Выход", "Exit")


def quit_agent(icon):
    """icon.stop() тут не годится: цикл агента идёт дальше, пока нужен фон, и процесс остаётся жить."""
    icon.visible = False
    os._exit(0)


def auto_clean(mask):
    AUTO_LOG.write_text(json.dumps({"time": time.time(), "freed": clean_ram(mask)}), "utf-8")


def kill_other_agents():
    """Exe из PyInstaller — это два процесса: оболочка и сама программа. Планировщик, останавливая задачу, завершает
    только оболочку, а программа живёт дальше со своим значком в трее. Поэтому новый агент сам убирает прежние."""
    if FROZEN:
        name = os.path.basename(sys.executable).replace("'", "''")
        ps(f"Get-CimInstance Win32_Process|?{{$_.Name -like '{name}*' -and $_.CommandLine -like '*--agent*' -and "
           f"$_.ProcessId -notin {os.getpid()},{os.getppid()}}}|%{{Stop-Process -Id $_.ProcessId -Force -EA 0}}")


def agent():
    """Фон: держит таймер, чистит RAM по условиям, показывает значок в трее (как AntiLag)."""
    import pystray
    from PIL import Image

    kill_other_agents()
    k32.CreateMutexW(None, False, AGENT_MUTEX)
    SHOW_FLAG.unlink(missing_ok=True)
    menu = pystray.Menu(
        pystray.MenuItem(lambda item: tr("Открыть Яйцечист", "Open Yaytsechist"), lambda: open_gui(), default=True),
        pystray.MenuItem(lambda item: tr("Очистить память", "Clean memory"), lambda: clean_ram(load()["ram_mask"])),
        pystray.MenuItem(lambda item: exit_label(), quit_agent))
    icon = pystray.Icon("GameBoost", Image.open(ASSETS / "icon.ico"), "Яйцечист", menu)

    def loop(icon):
        icon.visible = True
        threading.Thread(target=watch_show, daemon=True).start()
        st, timer, last, last_int = load(), False, 0.0, time.time()
        while wanted(st):
            if bool(st["applied"]) != timer:
                timer = bool(st["applied"])
                set_timer(timer)
                icon.update_menu()
            now, m = time.time(), mem()
            mask = st["ram_mask"] & ~FREEZES  # как Mem Reduct: авто — без «подвисающих» областей
            if st["auto_on"] and m["load"] >= st["auto_pct"] and now - last >= 30:
                auto_clean(mask)
                last = now
            if st["int_on"] and now - last_int >= st["int_min"] * 60:
                auto_clean(mask)
                last = last_int = now
            icon.title = tr(f"Яйцечист · таймер {query_timer():.2f} мс · RAM {m['load']}%", f"Yaytsechist · timer {query_timer():.2f} ms · RAM {m['load']}%")
            time.sleep(5)
            st = load(st)
        icon.stop()

    icon.run(setup=loop)  # loop стартует, когда значок готов, — иначе ранний stop() вешает run()


# ---------- очистка памяти (как Mem Reduct) ----------

# (флаг, название, пометка) — флаги и порядок как в Mem Reduct
RAM_AREAS = [
    (0x01, "Память запущенных программ", "рабочие наборы"),
    (0x02, "Файловый кэш системы", "безопасно"),
    (0x80, "Записать кэш файлов на диск", "безопасно"),
    (0x10, "Изменённые страницы", "может подвисать"),
    (0x08, "Резервная память (standby)", "может подвисать"),
    (0x04, "Резервная память, низкий приоритет", "безопасно"),
    (0x40, "Кэш реестра", "Windows 8.1+"),
    (0x20, "Объединение одинаковых страниц", "Windows 10+"),
]
RAM_DEFAULT, FREEZES = 0xE7, 0x18  # REDUCT_MASK_DEFAULT и REDUCT_MASK_FREEZES из Mem Reduct


class MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + \
               [(n, ctypes.c_ulonglong) for n in ("TotalPhys", "AvailPhys", "TotalPageFile", "AvailPageFile",
                                                  "TotalVirtual", "AvailVirtual", "AvailExtendedVirtual")]


class PerfInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal", "PhysicalAvailable", "SystemCache",
        "KernelTotal", "KernelPaged", "KernelNonpaged", "PageSize")] + \
        [(n, wintypes.DWORD) for n in ("HandleCount", "ProcessCount", "ThreadCount")]


class FileCacheInfo(ctypes.Structure):
    _fields_ = [("CurrentSize", ctypes.c_size_t), ("PeakSize", ctypes.c_size_t), ("PageFaultCount", ctypes.c_ulong),
                ("MinimumWorkingSet", ctypes.c_size_t), ("MaximumWorkingSet", ctypes.c_size_t),
                ("CurrentSizeIncludingTransitionInPages", ctypes.c_size_t),
                ("PeakSizeIncludingTransitionInPages", ctypes.c_size_t),
                ("TransitionRePurposeCount", ctypes.c_ulong), ("Flags", ctypes.c_ulong)]


class CombineInfo(ctypes.Structure):
    _fields_ = [("Handle", wintypes.HANDLE), ("PagesCombined", ctypes.c_size_t), ("Flags", ctypes.c_ulong)]


def mem():
    m, p = MemStatus(sizeof(MemStatus)), PerfInfo(sizeof(PerfInfo))
    k32.GlobalMemoryStatusEx(byref(m))
    k32.K32GetPerformanceInfo(byref(p), p.cb)
    return {"load": m.dwMemoryLoad, "used": m.TotalPhys - m.AvailPhys, "total": m.TotalPhys,
            "virt": round(100 * p.CommitTotal / p.CommitLimit), "cache": p.SystemCache * p.PageSize}


def flush_volumes():
    drives = k32.GetLogicalDrives()
    for i in range(26):
        d = chr(65 + i)
        if drives >> i & 1 and k32.GetDriveTypeW(f"{d}:\\") == 3:  # DRIVE_FIXED
            h = k32.CreateFileW(f"\\\\.\\{d}:", 0xC0000000, 3, None, 3, 0, None)
            if h and h != ctypes.c_void_p(-1).value:
                k32.FlushFileBuffers(h)
                k32.CloseHandle(h)


# ход долгой работы для полоски в интерфейсе: шаг (название по-русски, интерфейс переводит), сколько из скольки, доля 0..1
PROG = {"step": "", "done": 0, "total": 0, "frac": 0.0}


def prog(step=None, done=0, total=0, frac=None):
    if step is not None:
        PROG["step"] = step
    PROG.update(done=done, total=total)
    if frac is not None:
        PROG["frac"] = max(PROG["frac"], min(1.0, frac)) if frac else 0.0  # назад полоска не едет


def clean_ram(mask):
    """Те же вызовы NtSetSystemInformation, что в Mem Reduct. Возвращает освобождённые байты."""
    before, was = mem()["used"], ctypes.c_bool()
    areas = [(f, n) for f, n, _ in RAM_AREAS if mask & f]
    step = lambda flag: prog(dict(areas).get(flag, ""), 0, 0, [f for f, _ in areas].index(flag) / max(1, len(areas))) if flag in dict(areas) else None
    for priv in (13, 5):  # SeProfileSingleProcess, SeIncreaseQuota
        ntdll.RtlAdjustPrivilege(priv, True, False, byref(was))

    def mem_list(cmd):  # SystemMemoryListInformation
        c = ctypes.c_int(cmd)
        ntdll.NtSetSystemInformation(80, byref(c), sizeof(c))

    if mask & 0x01:
        step(0x01)
        mem_list(2)  # MemoryEmptyWorkingSets
    if mask & 0x02:
        step(0x02)
        fc = FileCacheInfo()
        fc.MinimumWorkingSet = fc.MaximumWorkingSet = ctypes.c_size_t(-1).value
        ntdll.NtSetSystemInformation(81, byref(fc), sizeof(fc))  # SystemFileCacheInformationEx
    if mask & 0x80:
        step(0x80)
        flush_volumes()
    if mask & 0x10:
        step(0x10)
        mem_list(3)  # MemoryFlushModifiedList
    if mask & 0x08:
        step(0x08)
        mem_list(4)  # MemoryPurgeStandbyList
    if mask & 0x04:
        step(0x04)
        mem_list(5)  # MemoryPurgeLowPriorityStandbyList
    if mask & 0x40:
        step(0x40)
        ntdll.NtSetSystemInformation(155, None, 0)  # SystemRegistryReconciliationInformation
    if mask & 0x20:
        step(0x20)
        ci = CombineInfo()
        ntdll.NtSetSystemInformation(130, byref(ci), sizeof(ci))  # SystemCombinePhysicalMemoryInformation
    return max(0, before - mem()["used"])


# ---------- очистка диска (как Razer Cortex System Booster) ----------

L, R = os.environ["LOCALAPPDATA"], os.environ["APPDATA"]
W = os.environ.get("SystemRoot", r"C:\Windows")
DAY = 86400
BROWSERS = [L + r"\Google\Chrome\User Data", L + r"\Microsoft\Edge\User Data",
            L + r"\Yandex\YandexBrowser\User Data", L + r"\BraveSoftware\Brave-Browser\User Data"]
# (название, шаблоны папок, мин. возраст файла в сек., включено по умолчанию, пометка)
CATEGORIES = [
    ("Временные файлы", [os.environ["TEMP"]], DAY, True, "старше суток"),
    ("Temp Windows", [W + r"\Temp"], DAY, True, "старше суток"),
    ("Windows Update", [W + r"\SoftwareDistribution\Download"], 0, True, "кэш загрузок"),
    ("Отчёты об ошибках", [r"C:\ProgramData\Microsoft\Windows\WER\ReportArchive",
                           r"C:\ProgramData\Microsoft\Windows\WER\ReportQueue",
                           L + r"\CrashDumps", W + r"\Minidump", W + r"\LiveKernelReports"], 0, True, "и дампы"),
    ("Браузеры", [b + rf"\*\{c}" for b in BROWSERS for c in ("Cache", "Code Cache", "GPUCache")]
     + [L + r"\Mozilla\Firefox\Profiles\*\cache2", L + r"\Opera Software\Opera*\Cache"], 0, True, "закройте их"),
    ("Steam / Epic / Discord", [L + r"\Steam\htmlcache", L + r"\EpicGamesLauncher\Saved\webcache*",
                                R + r"\discord\Cache", R + r"\discord\Code Cache"], 0, True, "веб-кэш"),
    ("Кэш шейдеров", [L + r"\D3DSCache", L + r"\NVIDIA\DXCache", L + r"\NVIDIA\GLCache",
                      L + r"\AMD\DxCache", L + r"\AMD\DxcCache", L + r"\AMD\VkCache",
                      R + r"\NVIDIA\ComputeCache", r"C:\ProgramData\NVIDIA Corporation\NV_Cache"],
     0, False, "только если игры глючат"),
    ("Корзина", None, 0, False, "навсегда"),
]
# Что чистит сам AntiLag при включении (шаг «Clearing shader cache...»)
NV_CACHE = ("Кэш NVIDIA", [R + r"\NVIDIA\ComputeCache", r"C:\ProgramData\NVIDIA Corporation\NV_Cache"], 0)


# Что чистить внутри найденных мест. Только папки, которые создаёт сам Adobe: под кэш можно указать любую папку,
# например рабочую, поэтому остальное её содержимое не трогаем.
ADOBE_CACHES = ("Media Cache Files", "Media Cache", "Peak Files", "*Disk Cache*")


def ae_prefs_folders(text):
    """Папки кэша из настроек After Effects: "Folder 7" = "путь" в разделе Disk Cache Controls.
    Номер меняется от версии к версии. Длинные значения разбиты на куски с переносом строки, не-ASCII символы записаны байтами в hex."""
    found = []
    for section in re.findall(r'\["Disk Cache Controls"\](.*?)(?=^\s*\[|\Z)', text, re.M | re.S):
        for value in re.findall(r'"Folder \d+"\s*=\s*((?:"[^"]*"|[0-9A-Fa-f]{2,}|\\\s*)+)', section):
            raw = b"".join(lit.encode("utf-8") if lit else bytes.fromhex(hexa)
                           for lit, hexa in re.findall(r'"([^"]*)"|([0-9A-Fa-f]{2,})', value))
            found.append(raw.decode("utf-8", "replace"))
    return found


def cache_patterns(roots):
    found = {}
    for root in filter(None, roots):
        root = os.path.normpath(root)
        if any(fnmatch.fnmatch(os.path.basename(root).lower(), n.lower()) for n in ADOBE_CACHES):
            paths = [glob.escape(root)]  # указана сама папка кэша
        else:
            paths = [os.path.join(glob.escape(root), n) for n in ADOBE_CACHES]
        found.update((os.path.normcase(p), p) for p in paths)  # одна папка не должна посчитаться дважды
    return sorted(found.values())


def ae_cache():
    """Где медиакэш Adobe у этого пользователя (он общий у Premiere, After Effects, Media Encoder, Audition):
    настройки всех версий AE, реестр Adobe и стандартная папка Adobe\\Common. None — программ Adobe нет."""
    prefs = glob.glob(glob.escape(R) + r"\Adobe\After Effects\*\*Prefs.txt")
    if not prefs and not os.path.isdir(R + r"\Adobe\Common"):
        return None
    roots = [R + r"\Adobe\Common"]
    for f in prefs:
        try:
            roots += ae_prefs_folders(Path(f).read_text("utf-8", "replace"))
        except OSError:
            pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Adobe") as k:
            for name in (winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])):
                if name.startswith("Common"):
                    roots += [reg_get("HKCU", rf"Software\Adobe\{name}\Media Cache", v) for v in ("FolderPath", "DatabasePath")]
    except OSError:
        pass
    return cache_patterns(roots)


if ae := ae_cache():
    CATEGORIES.append(("Медиакэш Adobe", ae, 0, True, "закройте Premiere и After Effects"))

SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:") + "\\"


def clean_winold(cat):
    """Windows.old принадлежит системе: сначала права группе «Администраторы», потом удаление.
    icacls /setowner, а не takeown /D Y: у takeown ответ «Y» зависит от языка Windows."""
    before = scan(cat)
    for d in (p for p in cat[1] if os.path.isdir(p)):
        run("icacls", d, "/setowner", "*S-1-5-32-544", "/T", "/C", "/Q")
        run("icacls", d, "/grant", "*S-1-5-32-544:F", "/T", "/C", "/Q")
        run("cmd", "/c", "rd", "/s", "/q", d)  # rd не заходит в junction, удаляет только их самих
    return max(0, before - scan(cat))


def clean_winsxs(cat):
    """Старые версии компонентов в WinSxS. Вручную там удалять нельзя, только DISM; размер известен лишь после."""
    free = shutil.disk_usage(SYSTEM_DRIVE).free
    run("dism", "/Online", "/Cleanup-Image", "/StartComponentCleanup")
    return max(0, shutil.disk_usage(SYSTEM_DRIVE).free - free)


CATEGORIES += [
    ("Предыдущая версия Windows", [SYSTEM_DRIVE + n for n in ("Windows.old", "$Windows.~BT", "$Windows.~WS")], 0, False,
     "откат станет невозможен", clean_winold),
    ("Остатки обновлений Windows", "dism", 0, False, "долго, до 15 минут", clean_winsxs),
]


class RBInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def _is_link(p):
    return os.path.islink(p) or Path(p).is_junction()


def _walk(cat):
    """Обходит папки категории, НЕ заходя в симлинки/junction (чтобы не удалить чужое)."""
    for pat in cat[1]:
        for root in glob.glob(pat):
            for d, subdirs, names in os.walk(root):
                subdirs[:] = [s for s in subdirs if not _is_link(os.path.join(d, s))]
                yield root, d, names


def _old_files(cat):
    cutoff = time.time() - cat[2]
    for _, d, names in _walk(cat):
        for n in names:
            p = os.path.join(d, n)
            try:
                s = os.lstat(p)
                if s.st_mtime <= cutoff:
                    yield p, s.st_size
            except OSError:
                pass


def scan(cat):
    if isinstance(cat[1], str):
        return -1  # размер заранее не узнать
    if cat[1] is None:
        i = RBInfo(sizeof(RBInfo))
        ctypes.windll.shell32.SHQueryRecycleBinW(None, byref(i))
        return i.i64Size
    return sum(size for _, size in _old_files(cat))


def clean(cat, tick=None):
    """Удаляет файлы; занятые программами пропускает. Возвращает освобождённые байты. tick(сделано, всего) — для полоски."""
    if len(cat) > 5:
        return cat[5](cat)
    if cat[1] is None:
        size = scan(cat)
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)  # без подтверждения/звука
        return size
    freed, files = 0, list(_old_files(cat))
    for i, (p, size) in enumerate(files):
        if tick and i % 25 == 0:
            tick(i, len(files))
        try:
            os.chmod(p, stat.S_IWRITE)
            os.remove(p)
            freed += size
        except OSError:
            pass
    dirs = [d for root, d, _ in _walk(cat) if d != root]
    for d in reversed(dirs):
        try:
            os.rmdir(d)  # только пустые
        except OSError:
            pass
    return freed


def human(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit in ("Б", "КБ") else f"{n:.1f} {unit}"
        n /= 1024


# ---------- что занимает место (как WizTree / WinDirStat) ----------

# Типы для цветов схемы. Всё, чего нет в списке, — «Другое» (индекс len(KINDS))
KINDS = [("Видео", "mp4 mkv avi mov wmv webm m4v ts flv mpg mpeg"),
         ("Музыка", "mp3 flac wav ogg m4a aac opus wma"),
         ("Картинки", "jpg jpeg png gif webp bmp tif tiff heic psd raw svg ico"),
         ("Архивы и образы", "zip rar 7z tar gz xz iso img vhd vhdx wim cab pak"),
         ("Программы", "exe dll sys msi msp ocx drv"),
         ("Документы", "pdf doc docx xls xlsx ppt pptx txt md csv epub")]
KIND_OF = {e: i for i, (_, exts) in enumerate(KINDS) for e in exts.split()}
CLOUD = 0x1000 | 0x40000 | 0x400000  # OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS: файл в облаке, на диске не лежит
TOP_FILES, LIST_LIMIT = 500, 400
SAVE_LOCK = threading.Lock()
UPDATE = None  # что нашла последняя проверка обновлений
TREE = None  # последнее сканирование; не атрибут Api, иначе pywebview полезет обходить всё дерево


def ext_of(name):
    return name.rpartition(".")[2].lower() if "." in name else ""


def kind(name):
    return KIND_OF.get(ext_of(name), len(KINDS))


class Dir:
    """Папка. Файлы лежат не объектами, а одной строкой и массивами: иначе миллионы файлов съедят гигабайты памяти."""
    __slots__ = ("name", "parent", "dirs", "fnames", "fsizes", "ftimes", "size", "count", "mtime", "kinds")

    def __init__(self, name, parent, mtime=0):
        self.name, self.parent, self.dirs, self.mtime = name, parent, [], mtime
        self.fnames, self.fsizes, self.ftimes, self.size, self.count = "", array("Q"), array("I"), 0, 0
        self.kinds = array("Q", [0] * (len(KINDS) + 1))  # байт по типам: чем красить папку на схеме

    def files(self):
        return zip(self.fnames.split("\0"), self.fsizes, self.ftimes) if self.fsizes else ()

    def path(self):
        parts, d = [], self
        while d:
            parts.append(d.name)
            d = d.parent
        return os.path.join(*reversed(parts))


class Scan:
    def __init__(self, path):
        self.path, self.root, self.exts, self.top = path, None, {}, []
        self.running, self.cancel, self.files, self.bytes, self.denied, self.current = True, False, 0, 0, 0, path


def tree_walk(t):
    """Обходит папки, НЕ заходя в симлинки/junction: иначе одни и те же файлы посчитаются дважды."""
    try:
        root = Dir(t.path, None)
        order, stack = [root], [(root, t.path)]
        while stack and not t.cancel:
            d, path = stack.pop()
            t.current = path
            names = []
            try:
                with os.scandir(path) as it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False)
                            when = min(max(int(st.st_mtime), 0), 0xFFFFFFFF)
                            if e.is_symlink() or e.is_junction():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                c = Dir(e.name, d, when)
                                d.dirs.append(c)
                                order.append(c)
                                stack.append((c, e.path))
                                continue
                            size = 0 if st.st_file_attributes & CLOUD else st.st_size
                        except OSError:
                            t.denied += 1
                            continue
                        names.append(e.name)
                        d.fsizes.append(size)
                        d.ftimes.append(when)
                        d.size += size
                        t.files += 1
                        t.bytes += size
                        d.kinds[kind(e.name)] += size
                        x = t.exts.setdefault(ext_of(e.name), [0, 0])
                        x[0] += size
                        x[1] += 1
                        if len(t.top) < TOP_FILES:
                            heapq.heappush(t.top, (size, e.path, when))
                        elif size > t.top[0][0]:
                            heapq.heappushpop(t.top, (size, e.path, when))
            except OSError:
                t.denied += 1  # System Volume Information и подобное
            d.fnames, d.count = "\0".join(names), len(names)
        for d in reversed(order[1:]):  # дети всегда позже родителей, поэтому суммы поднимаются за один проход
            d.parent.size += d.size
            d.parent.count += d.count
            for i, v in enumerate(d.kinds):
                d.parent.kinds[i] += v
        if not t.cancel:
            t.root = root
    finally:
        t.running = False


def tree_node(t, path):
    d = t.root
    rel = os.path.relpath(path, t.path)
    for part in () if rel == "." else rel.split(os.sep):
        d = next((c for c in d.dirs if c.name == part), None)
        if d is None:
            return None
    return d


def tree_list(d):
    dirs = [{"name": c.name, "size": c.size, "count": c.count, "mtime": c.mtime, "dir": True} for c in d.dirs]
    files = [{"name": n, "size": s, "count": 1, "mtime": m, "dir": False} for n, s, m in d.files()]
    items = dirs + files
    return {"path": d.path(), "size": d.size, "count": d.count, "total": len(items),
            "items": heapq.nlargest(LIST_LIMIT, items, key=lambda i: i["size"])}


def tree_map(d, floor, depth):
    """Схема: [имя, размер, тип, дети]. Тип: 0.. — KINDS, -1 папка, -2-k — мелочь, в которой больше всего типа k."""
    kids, left = [], list(d.kinds)
    for c in d.dirs:
        if c.size >= floor:
            kids.append([c.name, c.size, -1, tree_map(c, floor if depth else float("inf"), depth - 1)])
            left = [a - b for a, b in zip(left, c.kinds)]
    for n, s, _ in d.files():
        if s >= floor:
            kids.append([n, s, kind(n), []])
            left[kind(n)] -= s
    rest = d.size - sum(k[1] for k in kids)
    if rest > 0:
        kids.append(["Мелкие файлы", rest, -2 - left.index(max(left)), []])
    return kids


def tree_search(t, query, limit=300):
    q, found, stack = query.casefold(), [], [t.root]
    while stack:
        d = stack.pop()
        stack += d.dirs
        hits = [(s, n, m) for n, s, m in d.files() if q in n.casefold()]
        if hits:
            base = d.path()
            found += [(s, os.path.join(base, n), m) for s, n, m in hits]
        if q in d.name.casefold() and d.parent:
            found.append((d.size, d.path(), d.mtime))
    return heapq.nlargest(limit, found)


def tree_forget(t, path):
    """Убирает удалённое из дерева, чтобы не сканировать диск заново."""
    parent = tree_node(t, os.path.dirname(path))
    name = os.path.basename(path)
    if parent is None:
        return 0
    gone = next((c for c in parent.dirs if c.name == name), None)
    if gone:
        parent.dirs.remove(gone)
        size, count, kinds, stack = gone.size, gone.count, gone.kinds, [gone]
        while stack:
            d = stack.pop()
            stack += d.dirs
            for n, s, _ in d.files():
                x = t.exts[ext_of(n)]
                x[0] -= s
                x[1] -= 1
    else:
        rows = list(parent.files())
        i = next((i for i, r in enumerate(rows) if r[0] == name), None)
        if i is None:
            return 0
        size, count = rows.pop(i)[1], 1
        kinds = [size if i == kind(name) else 0 for i in range(len(KINDS) + 1)]
        x = t.exts[ext_of(name)]
        x[0] -= size
        x[1] -= 1
        parent.fnames = "\0".join(r[0] for r in rows)
        parent.fsizes, parent.ftimes = array("Q", (r[1] for r in rows)), array("I", (r[2] for r in rows))
    d = parent
    while d:
        d.size -= size
        d.count -= count
        for i, v in enumerate(kinds):
            d.kinds[i] -= v
        d = d.parent
    t.top = [x for x in t.top if x[1] != path and not x[1].startswith(path + os.sep)]
    heapq.heapify(t.top)
    return size


def wipe(path):
    """Удаляет навсегда всё, что получится; занятое пропускает. Ссылки и junction убирает сами по себе,
    не заходя внутрь: иначе удалилось бы содержимое папки, на которую они указывают."""
    def rm(p):
        try:
            os.chmod(p, stat.S_IWRITE)
            os.remove(p)
        except OSError:
            pass

    if os.path.isdir(path) and not _is_link(path):
        for e in os.scandir(path):
            if _is_link(e.path):
                try:
                    os.rmdir(e.path) if e.is_dir() else os.remove(e.path)
                except OSError:
                    pass
            elif e.is_dir(follow_symlinks=False):
                wipe(e.path)
            else:
                rm(e.path)
        try:
            os.rmdir(path)
        except OSError:
            pass
    elif _is_link(path) and os.path.isdir(path):
        os.rmdir(path)
    else:
        rm(path)
    return not os.path.lexists(path)


def tree_refresh(t, path):
    """Пересканирует одну папку и встраивает её в дерево. Возвращает, на сколько она уменьшилась."""
    parent = tree_node(t, os.path.dirname(path))
    if parent is None or not any(c.name == os.path.basename(path) for c in parent.dirs):
        return 0
    was = tree_forget(t, path)
    s = Scan(path)
    tree_walk(s)
    d = s.root
    d.name, d.parent = os.path.basename(path), parent
    parent.dirs.append(d)
    for e, (size, count) in s.exts.items():
        x = t.exts.setdefault(e, [0, 0])
        x[0] += size
        x[1] += count
    t.top = heapq.nlargest(TOP_FILES, t.top + s.top)
    heapq.heapify(t.top)
    p = parent
    while p:
        p.size += d.size
        p.count += d.count
        for i, v in enumerate(d.kinds):
            p.kinds[i] += v
        p = p.parent
    return was - d.size


def protected(path):
    """Корень диска, Windows целиком и сами системные папки в корзину не отправляем."""
    p = os.path.normcase(os.path.abspath(path))
    if p == os.path.splitdrive(p)[0] + os.sep:
        return True
    win = os.path.normcase(W)
    if p == win or p.startswith(win + os.sep):
        return True
    keep = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE")]
    return any(k and (p == os.path.normcase(k) or os.path.normcase(k).startswith(p + os.sep)) for k in keep)


class ShFileOp(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]


def recycle(path, undo=True):
    """undo — в корзину; если у диска её нет (флешка), Windows сама предупредит, что файл удалится навсегда.
    Без undo — сразу навсегда. Занятые файлы Windows пропустит, тогда часть папки останется."""
    buf = ctypes.create_unicode_buffer(path + "\0")  # список путей заканчивается двумя нулями
    flags = (0x40 | 0x4000 if undo else 0) | 0x4 | 0x10 | 0x400  # ALLOWUNDO, WANTNUKEWARNING; SILENT, NOCONFIRMATION, NOERRORUI
    op = ShFileOp(None, 3, ctypes.addressof(buf), None, flags)  # FO_DELETE
    return ctypes.windll.shell32.SHFileOperationW(byref(op)) == 0 and not op.fAnyOperationsAborted and not os.path.lexists(path)


# ---------- удаление программ (как Revo Uninstaller) ----------

UNINSTALL = r"Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_VIEWS = [("HKLM", "SOFTWARE"), ("HKLM", r"SOFTWARE\WOW6432Node"), ("HKCU", "Software")]
SOFT = UNINSTALL_VIEWS  # где программы хранят настройки: Software\Программа или Software\Издатель\Программа
UNINSTALL_REQ = STATE.with_name("uninstall")  # путь, по которому нажали «Удалить через Яйцечист»
REG_BACKUP = STATE.with_name("reg-backup")
MENU_KEYS = [rf"Software\Classes\{c}\shell\YaytsechistUninstall" for c in ("lnkfile", "exefile")]
APPS, LEFT, PROC = {}, {}, None
VERSION_NOISE = re.compile(r"\(.*?\)|\b(?:v?\d+(?:\.\d+)+|x64|x86|64-bit|32-bit|amd64|win64|win32)\b", re.I)
CORP = re.compile(r"\b(?:corporation|corp|inc|ltd|llc|gmbh|limited|co|ag|sa)\b", re.I)
# такие имена слишком общие: папку с ними не считаем остатком, даже если совпало
BLOCK = {"microsoft", "windows", "classes", "policies", "wow6432node", "clients", "programs", "program", "common", "commonfiles",
         "temp", "packages", "bin", "app", "apps", "application", "current", "data", "files", "shared", "tools", "launcher",
         "client", "setup", "update", "updater", "cache", "user", "users", "local", "roaming", "default", "games", "game"}


def norm(s):
    return re.sub(r"[\W_]+", "", s.casefold())


def exe_of(cmd):
    m = re.match(r'\s*"([^"]+)"|\s*(.+?\.exe)\b', cmd, re.I)
    return (m.group(1) or m.group(2)) if m else ""


def reg_children(hive, path):
    try:
        with winreg.OpenKey(HIVES[hive], path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return []


def key_exists(path):
    hive, _, rest = path.partition("\\")
    try:
        winreg.OpenKey(HIVES[hive], rest, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY).Close()
        return True
    except OSError:
        return False


def installed():
    """Программы из тех же ключей реестра, что читают «Параметры». id — полный путь к ключу программы."""
    found = {}
    for hive, base in UNINSTALL_VIEWS:
        for sub in reg_children(hive, rf"{base}\{UNINSTALL}"):
            key = rf"{hive}\{base}\{UNINSTALL}\{sub}"
            v = {n: reg_get(hive, key.partition("\\")[2], n) for n in ("DisplayName", "UninstallString", "Publisher", "DisplayVersion",
                                                                     "EstimatedSize", "InstallLocation", "DisplayIcon", "SystemComponent",
                                                                     "ParentKeyName", HOOK_VALUE)}
            name, cmd = str(v["DisplayName"] or "").strip(), str(v["UninstallString"] or "").strip()
            if is_hook(cmd) and v[HOOK_VALUE]:
                cmd = v[HOOK_VALUE]  # кнопку «Удалить» перехватили мы — настоящая команда сохранена рядом
            if not name or not cmd or v["SystemComponent"] == 1 or v["ParentKeyName"]:
                continue  # системные компоненты и обновления к программам «Параметры» тоже прячут
            size = v["EstimatedSize"]
            found.setdefault((name, v["DisplayVersion"]), {
                "id": key, "name": name, "publisher": str(v["Publisher"] or "").strip(), "cmd": cmd, "version": str(v["DisplayVersion"] or ""),                "size": size * 1024 if isinstance(size, int) else 0,
                "location": os.path.expandvars(str(v["InstallLocation"] or "")).strip().strip('"').rstrip("\\"),
                "icon": os.path.expandvars(str(v["DisplayIcon"] or "")).split(",")[0].strip().strip('"')})
    APPS.clear()
    APPS.update((a["id"], a) for a in found.values())
    return sorted(APPS.values(), key=lambda a: a["name"].casefold())


# Кнопка «Удалить» в «Параметрах» запускает UninstallString из реестра. Подменяем её на Яйцечист, а настоящую храним рядом.
# MSI-программы с WindowsInstaller=1 «Параметры» удаляют сами, мимо этой строки, — флаг на время снимаем и храним рядом.
HOOK_VALUE, MSI_VALUE = "YaytsechistUninstallString", "YaytsechistWindowsInstaller"


def is_hook(cmd):
    return "--uninstall-key" in str(cmd or "")


def hook(a):
    hive, _, path = a["id"].partition("\\")
    raw = reg_get(hive, path, "UninstallString")
    want = f'"{EXE}" {SCRIPT}--uninstall-key "{a["id"]}"'
    if raw and raw != want:
        if not is_hook(raw):
            reg_set(hive, path, HOOK_VALUE, raw)  # первая подмена или программа обновилась и записала свою строку заново
        reg_set(hive, path, "UninstallString", want)
    if raw and reg_get(hive, path, "WindowsInstaller") == 1:
        reg_set(hive, path, MSI_VALUE, 1)
        reg_set(hive, path, "WindowsInstaller", 0)


def passthrough(key, extra):
    """Установщики при обновлении сами тихо запускают старый удалитель из UninstallString (NSIS: /S --updated _?=папка).
    Это не человек нажал «Удалить» — окно не открываем, отдаём настоящей команде те же аргументы и ждём её."""
    hive, _, path = key.partition("\\")
    real = reg_get(hive, path, HOOK_VALUE)
    if not real:
        return 1
    # " ".join, а не list2cmdline: NSIS не понимает кавычки в _?=, а путь с пробелами в argv пришёл кусками
    return subprocess.call(f'{uninstall_cmd(real)} {" ".join(extra)}')


def unhook(a):
    """Вернуть как было: настоящую строку на место, нашу копию убрать."""
    hive, _, path = a["id"].partition("\\")
    saved = reg_get(hive, path, HOOK_VALUE)
    if saved and is_hook(reg_get(hive, path, "UninstallString")):
        reg_set(hive, path, "UninstallString", saved)
    if saved:
        reg_set(hive, path, HOOK_VALUE, None)
    if reg_get(hive, path, MSI_VALUE) == 1:
        reg_set(hive, path, "WindowsInstaller", 1)
        reg_set(hive, path, MSI_VALUE, None)


def sync_hooks(on):
    for a in installed():
        try:
            hook(a) if on else unhook(a)
        except OSError:
            pass  # без прав администратора записи в HKLM не изменить — остальные всё равно приводим в порядок


def app_home(a):
    """Папка установки, если ей можно верить: её имя похоже на название или прямо в ней лежит удалитель.
    Бывает, что установщик пишет туда общую папку вроде D:\\Games — её трогать нельзя."""
    loc = a["location"]
    if not loc or protected(loc):
        return ""
    base, full = norm(os.path.basename(loc)), norm(VERSION_NOISE.sub(" ", a["name"]))
    if len(base) < 3 or base in BLOCK or base != full and (base in norm(a["publisher"]) or shared_name(base, a)):
        return ""  # Adobe пишет сюда C:\Program Files\Adobe — папку всех своих программ
    if base in full or full in base:
        return loc
    own = [os.path.dirname(x) for x in (a["icon"], exe_of(os.path.expandvars(a["cmd"]))) if x]
    return loc if any(os.path.normcase(d) == os.path.normcase(loc) for d in own) else ""


def shared_name(n, a):
    """Имя общее, если с него начинается название другой программы или оно входит в имя её издателя (Ample Sound, Arturia)."""
    return any(x["id"] != a["id"] and (norm(x["name"]).startswith(n) or n in norm(x["publisher"])) for x in APPS.values())


def app_names(a):
    """Под какими именами программа заводит свои папки и ключи реестра, и имя издателя."""
    full = norm(VERSION_NOISE.sub(" ", a["name"]))
    pub = norm(CORP.sub(" ", a["publisher"]))
    names = {full}
    if pub and full.startswith(pub):
        names.add(full[len(pub):])  # Google Chrome лежит в Google\Chrome
    base = norm(os.path.basename(app_home(a)))
    if base and (base in full or full in base):  # папку, принятую только из-за удалителя внутри, именем не считаем
        names.add(base)
    return {n for n in names if len(n) >= 3 and n not in BLOCK and (n == full or not shared_name(n, a))}, pub if len(pub) >= 3 and pub not in BLOCK - {"microsoft"} else ""


# ---------- когда программу запускали в последний раз ----------

USERASSIST = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
PREFETCH = os.path.join(W, "Prefetch")
KNOWN_FOLDERS = {"{6D809377-6AF0-444B-8957-A3773F02200E}": "ProgramW6432", "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}": "ProgramFiles(x86)",
                 "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}": "LOCALAPPDATA", "{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}": "APPDATA",
                 "{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}": "ProgramData", "{5E6C858F-0E22-4760-9AFE-EA3317B67173}": "USERPROFILE"}
NOT_MAIN = re.compile(r"(?i)^(?:unins|uninst|update|setup|crash|helper|install|maintenance|elevat|notification)")


def launches(prefetch=PREFETCH):
    """Журналы запусков Windows: UserAssist — полные пути exe и имена ярлыков, запущенных из «Пуска» и Проводника;
    Prefetch — имена exe, запущенных как угодно (папку видит только администратор). Время — в секундах Unix."""
    paths, lnks, exes = {}, {}, {}
    put = lambda d, k, t: d.__setitem__(k, max(d.get(k, 0), t))
    for g in reg_children("HKCU", USERASSIST):
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{USERASSIST}\{g}\Count")
        except OSError:
            continue
        with k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, data, _ = winreg.EnumValue(k, i)
                ft = int.from_bytes(data[60:68], "little") if isinstance(data, bytes) and len(data) >= 68 else 0
                if not ft:
                    continue
                t, name = ft / 1e7 - 11644473600, codecs.decode(name, "rot13")  # FILETIME → Unix; имена записаны ROT13
                for guid, env in KNOWN_FOLDERS.items():
                    if name.upper().startswith(guid):
                        name = os.environ.get(env, guid) + name[len(guid):]
                if name.lower().endswith(".lnk"):
                    put(lnks, norm(Path(name).stem), t)
                elif name.lower().endswith(".exe"):
                    put(paths, os.path.normcase(name), t)
    try:
        for e in os.scandir(prefetch):
            if e.name.lower().endswith(".pf"):  # ADOBE PREMIERE PRO.EXE-1A2B3C4D.pf
                put(exes, e.name.rsplit("-", 1)[0].lower(), e.stat().st_mtime)
    except OSError:
        pass
    return paths, lnks, exes


def app_exes(a):
    """Основные exe программы: из значка и из корня её папки, без удалителей и обновлялок."""
    found = {os.path.basename(a["icon"]).lower()} if a["icon"].lower().endswith(".exe") else set()
    if home := app_home(a):
        try:
            found.update(e.name.lower() for e in os.scandir(home) if e.name.lower().endswith(".exe"))
        except OSError:
            pass
    return {n for n in found if not NOT_MAIN.match(n)}


def last_used(apps, runs):
    """a["used"]: когда запускали в последний раз, 0 — Windows об этом не помнит."""
    paths, lnks, exes = runs
    names = {a["id"]: app_exes(a) for a in apps}
    seen = {}
    for s in names.values():
        for n in s:
            seen[n] = seen.get(n, 0) + 1
    for a in apps:
        homes = [os.path.normcase(h) + os.sep for h in (app_home(a), a["icon"] and os.path.dirname(a["icon"])) if h and not protected(h)]
        times = [t for p, t in paths.items() if any(p.startswith(h) for h in homes)]
        times += [lnks[n] for n in app_names(a)[0] if n in lnks]
        times += [exes[n[:29]] for n in names[a["id"]] if seen[n] == 1 and n[:29] in exes]  # Update.exe есть у многих — по нему не судим
        a["used"] = int(max(times, default=0))


def file_roots():
    e = lambda k: os.environ.get(k, "")
    menu = r"Microsoft\Windows\Start Menu\Programs"
    roots = [e("ProgramFiles"), e("ProgramFiles(x86)"), e("ProgramW6432"), e("ProgramData"), R, L, os.path.join(L, "Programs"),
             os.path.join(e("USERPROFILE"), "AppData", "LocalLow"), os.path.join(R, menu), os.path.join(e("ProgramData"), menu),
             os.path.join(e("USERPROFILE"), "Desktop"), os.path.join(e("PUBLIC"), "Desktop")]
    return list({os.path.normcase(r): r for r in roots if r and os.path.isdir(r)}.values())


def dir_size(p):
    total = 0
    for d, subs, names in os.walk(p):
        subs[:] = [s for s in subs if not _is_link(os.path.join(d, s))]
        for n in names:
            try:
                total += os.lstat(os.path.join(d, n)).st_size
            except OSError:
                pass
    return total


def leftovers(a, roots=None, soft=SOFT, adobe_roots=None):
    """Что осталось от программы: папка установки, папки с её именем в Program Files, AppData, ProgramData,
    в «Пуске», ярлыки на рабочем столе, её ключи в реестре и сама запись об установке."""
    roots = file_roots() if roots is None else roots
    names, pub = app_names(a)
    keep = {os.path.normcase(r) for r in roots}
    others = [os.path.normcase(h) for x in APPS.values() if x["id"] != a["id"] and (h := app_home(x))]

    def ok(p):  # не корень, не системное и внутри нет другой установленной программы
        n = os.path.normcase(p)
        return n not in keep and not protected(p) and not any(o == n or o.startswith(n + os.sep) for o in others)

    def ours(entry):
        if entry.is_dir(follow_symlinks=False) and not _is_link(entry.path):
            return norm(entry.name) in names
        return entry.name.lower().endswith(".lnk") and norm(entry.name[:-4]) in names

    found = {}
    if (home := app_home(a)) and os.path.isdir(home) and ok(home):
        found[os.path.normcase(home)] = home
        if _is_link(home) and os.path.isdir(real := mv_readlink(home)) and ok(real):  # перенесена Яйцечистом на другой диск
            found[os.path.normcase(real)] = real
    for root in roots:
        try:
            kids = list(os.scandir(root))
        except OSError:
            continue
        for e in kids:
            if ours(e) and ok(e.path):
                found[os.path.normcase(e.path)] = e.path
            elif pub and norm(e.name) == pub and e.is_dir(follow_symlinks=False) and not _is_link(e.path):
                try:
                    found.update((os.path.normcase(c.path), c.path) for c in os.scandir(e.path) if ours(c) and ok(c.path))
                except OSError:
                    pass
    if fam := adobe_family(a):  # папки только этой версии, общие Adobe\After Effects не трогаем
        found.update((os.path.normcase(p), p) for p, f, tok in adobe_folders(adobe_roots) if f == fam and adobe_match(tok, a) and ok(p))
    paths = sorted(found.values(), key=len)
    paths = [p for i, p in enumerate(paths) if not any(p.lower().startswith(q.lower() + os.sep) for q in paths[:i])]  # вложенное уйдёт с родителем
    items = [sized(p) for p in paths]
    regs = []
    for hive, base in soft:
        for c in reg_children(hive, base):
            if norm(c) in names:
                regs.append(rf"{hive}\{base}\{c}")
            elif pub and norm(c) == pub:
                regs += [rf"{hive}\{base}\{c}\{cc}" for cc in reg_children(hive, rf"{base}\{c}") if norm(cc) in names]
    if key_exists(a["id"]):
        regs.append(a["id"])
    return items + [{"kind": "reg", "path": r, "size": None} for r in dict.fromkeys(regs)]


# Adobe держит настройки по версиям: Adobe\After Effects\26.0, Adobe\Adobe Photoshop 2025, Adobe Illustrator 30 Settings.
# Как Creative Cloud Cleaner Tool: папка версии принадлежит программе, если совпал год из названия или первая цифра версии.
ADOBE_APPS = {"photoshop", "illustrator", "indesign", "incopy", "aftereffects", "premierepro", "premiererush", "mediaencoder",
              "audition", "animate", "dreamweaver", "bridge", "characteranimator", "lightroom", "lightroomclassic", "fresco",
              "substance3dpainter", "substance3ddesigner", "substance3dsampler", "substance3dstager", "dimension", "xd"}
ADOBE_NAMED = re.compile(r"(?i)(?:adobe\s+)?(.+?)\s+((?:19|20)\d\d|\d+(?:\.\d+)*)(?:\s+settings)?(?:\.lnk)?$")


def adobe_family(a):
    """«Adobe After Effects 2026» → aftereffects; не Adobe — пусто."""
    if "adobe" not in a["publisher"].lower():
        return ""
    return norm(re.sub(r"(?i)^adobe\s+|\b(?:19|20)\d\d\b", " ", VERSION_NOISE.sub(" ", a["name"])))


def adobe_match(token, a):
    if re.fullmatch(r"(?:19|20)\d\d", token):
        return token in a["name"]
    return token.split(".")[0] == a.get("version", "").split(".")[0]  # Premiere 26.2 хранит настройки в 26.0


def adobe_folders(roots=None):
    """(путь, программа, версия) для всех папок и ярлыков версий Adobe."""
    if roots is None:
        e, menu = lambda k: os.environ.get(k, ""), r"Microsoft\Windows\Start Menu\Programs"
        roots = [os.path.join(r, "Adobe") for r in (R, L, e("ProgramFiles"), e("ProgramFiles(x86)"), e("ProgramData"),
                                                     os.path.join(e("USERPROFILE"), "Documents"))]
        roots += [os.path.join(R, menu), os.path.join(e("ProgramData"), menu)]
    for root in roots:
        try:
            kids = list(os.scandir(root))
        except OSError:
            continue
        for k in kids:
            if _is_link(k.path):
                continue
            m = ADOBE_NAMED.match(k.name)
            family = norm(re.sub(r"(?i)^adobe\s+", "", k.name))
            if m and norm(m[1]) in ADOBE_APPS and (k.is_dir() or k.name.lower().endswith(".lnk")):
                yield k.path, norm(m[1]), m[2]
            elif family in ADOBE_APPS and k.is_dir():
                try:
                    yield from ((c.path, family, c.name) for c in os.scandir(k.path)
                                if c.is_dir() and not _is_link(c.path) and re.fullmatch(r"\d+(?:\.\d+)*", c.name))
                except OSError:
                    pass


def sized(p):
    if _is_link(p):
        return {"kind": "dir", "path": p, "size": 0}  # ссылка: размер посчитан у папки, куда она ведёт
    return {"kind": "dir" if os.path.isdir(p) else "file", "path": p, "size": dir_size(p) if os.path.isdir(p) else os.path.getsize(p)}


def adobe_leftovers(roots=None):
    """Папки версий Adobe, которых на компьютере больше нет (Photoshop 2025 при установленном 2026)."""
    have = [a for a in APPS.values() if adobe_family(a)]
    return [sized(p) for p, fam, tok in adobe_folders(roots)
            if not protected(p) and not any(adobe_family(a) == fam and adobe_match(tok, a) for a in have)]


def remove_leftover(item, roots):
    """Папки и ярлыки — в корзину, ключ реестра — сперва в .reg-копию, потом удалить."""
    p = item["path"]
    if item["kind"] == "reg":
        REG_BACKUP.mkdir(parents=True, exist_ok=True)
        run("reg", "export", p, str(REG_BACKUP / f"{time.strftime('%Y%m%d-%H%M%S')}-{norm(p)[-40:]}.reg"), "/y", "/reg:64")
        run("reg", "delete", p, "/f", "/reg:64")
        return not key_exists(p)
    if protected(p):
        return False
    if _is_link(p) and os.path.isdir(p):
        os.rmdir(p)  # junction: убрать только ссылку, а не то, на что она ведёт
    gone = not os.path.lexists(p) or recycle(p)
    parent = os.path.dirname(p)
    if gone and os.path.normcase(parent) not in {os.path.normcase(r) for r in roots} and not protected(parent):
        try:
            os.rmdir(parent)  # опустевшая папка издателя
        except OSError:
            pass
    return gone


def uninstall_cmd(cmd):
    """MSI в списке часто записан как «изменить» (/I), а нам нужно удаление (/X)."""
    return re.sub(r"(?i)(msiexec(?:\.exe)?\s+)/I\s*(\{)", r"\1/X\2", os.path.expandvars(cmd))


def resolve_lnk(p):
    if not p.lower().endswith(".lnk"):
        return p
    code, out = ps(f"(New-Object -ComObject WScript.Shell).CreateShortcut('{p.replace(chr(39), chr(39) * 2)}').TargetPath")
    return out.strip() if code == 0 and out.strip() else p


def find_app(path):
    """Какая программа стоит за ярлыком или exe: файл лежит в её папке, а если нет — совпадает имя ярлыка."""
    target, stem = os.path.normcase(resolve_lnk(path)), norm(Path(path).stem)
    by_name = None
    for a in APPS.values():
        homes = [h for h in (app_home(a), a["icon"] and os.path.dirname(a["icon"])) if h and not protected(h)]
        if any(target.startswith(os.path.normcase(h) + os.sep) for h in homes):
            return a["id"]
        if not by_name and stem in app_names(a)[0]:
            by_name = a["id"]
    return by_name


def sync_menu(on):
    """Пункт в меню Проводника для ярлыков и exe. В Windows 11 он под «Показать дополнительные параметры»."""
    for k in MENU_KEYS:
        if on:
            reg_set("HKCU", k, "", tr("Удалить через Яйцечист", "Uninstall with Yaytsechist"))
            reg_set("HKCU", k, "Icon", sys.executable if FROZEN else str(ASSETS / "icon.ico"))
            reg_set("HKCU", k + r"\command", "", f'"{EXE}" {SCRIPT}--uninstall "%1"')
        else:
            for sub in (k + r"\command", k):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass


# ---------- перенос программ на другой диск (как FolderMove, Steam Mover, Application Mover) ----------
# Папка программы копируется на другой диск, а на старом месте остаётся junction — ссылка на новую папку.
# Ярлыки, реестр, службы и обновления ходят по старому пути и попадают на новый диск: переустанавливать ничего не нужно.
# Обратно — та же операция: ссылка убирается, файлы возвращаются на старое место.

MOVED = STATE.with_name("moved.json")  # {старый путь: где программа лежит теперь}
MOVE_JOURNAL = STATE.with_name("move.json")  # перенос, который оборвался (выключили свет): при следующем поиске откатится
ICONS = STATE.with_name("icons")
MOVING = ".yaytsechist-moving"  # так на время переноса переименована исходная папка
# в корне диска: системное и служебное
MV_ROOT_SKIP = {"windows", "programdata", "recovery", "perflogs", "boot", "efi", "config.msi", "msocache", "windows.old",
                "onedrivetemp", "intel", "amd", "nvidia", "drivers", "xboxgames", "windowsapps", "documents and settings"}
# где угодно: не программы или то, что переносить нельзя (компоненты Windows, магазин, кэши разработчика)
MV_SKIP = {"node_modules", "__pycache__", "site-packages", "venv", "windowsapps", "modifiablewindowsapps", "common files",
           "windows defender", "windows defender advanced threat protection", "windows mail", "windows media player",
           "windows multimedia platform", "windows nt", "windows photo viewer", "windows portable devices", "windows security",
           "windows sidebar", "windowspowershell", "internet explorer", "microsoft update health tools", "reference assemblies",
           "msbuild", "uninstall information", "installshield installation information", "package cache", "temp", "tmp",
           "microsoft.net", "dotnet", "system volume information", "windows kits", "microsoft sdks", "microsoft",
           # не установленные программы: загрузки, установщики, кэши обновлений и сборок
           "downloads", "загрузки", "installers", "installer", "update", "updates", "pending", "obj", "go-build", "adobetemp",
           "vscache"}
MV_PROFILE_SKIP = {"default", "default user", "all users", "public", "defaultapppool"}
MV_APPDATA_SKIP = {"microsoft", "temp", "packages", "crashdumps", "d3dscache", "connecteddevicesplatform", "comms", "virtualstore",
                   "publishers", "history", "nvidia", "nvidia corporation", "amd", "intel", "squirreltemp", "pip", "npm-cache"}
# exe лежит во вложенной папке — программа это папка выше: Game\Binaries\Win64, Java\jdk\bin, Discord\app-1.0.9
MV_UP = {"bin", "bin64", "bin32", "x64", "x86", "x86_64", "amd64", "win64", "win32", "binaries", "binary", "app", "application",
         "program", "current", "release", "64bit", "32bit", "win", "support files"}
MV_UP_VERSION = re.compile(r"app-[\w.-]+|v?\d+(?:\.\d+)+")
# папки-хранилища: сами программой не бывают, даже если в них лежит exe
MV_HOLDERS = {"program files", "program files (x86)", "programs", "games", "apps", "soft", "software", "steamlibrary", "common", "portable"}
MV_NOT_MAIN = re.compile(r"(?i)^(?:vc_?redist|vcredist|dxsetup|dotnet|createdump|squirrel|crashpad|repair|bugreport|errorreport|7z|7za)")
MV_GENERIC = re.compile(r"(?i)^(?:electron|chromium|nw\.js|application|app|launcher|bootstrapper|setup|.*operating system.*|\W*)$")
MV_CORP = re.compile(r"^(?:adobe|microsoft|nvidia|google|mozilla|autodesk|corel|maxon|logitech|logi|topaz|izotope|amd|intel|asus|msi)")
MVS = MVJ = MVU = None  # последний поиск программ, последний перенос, запущенный удалитель


class MoveCancelled(Exception):
    pass


k32e = ctypes.WinDLL("kernel32", use_last_error=True)  # свой экземпляр: argtypes ниже не задевают остальной код
k32e.OpenProcess.restype = wintypes.HANDLE
k32e.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
k32e.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
k32e.K32EnumProcesses.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
k32e.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
k32e.CloseHandle.argtypes = (wintypes.HANDLE,)
k32e.GetVolumeInformationW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD)
k32e.GetFileAttributesW.restype = wintypes.DWORD
k32e.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
k32e.SetFileAttributesW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
COPY_PROGRESS = ctypes.WINFUNCTYPE(wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p)
k32e.CopyFileExW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, COPY_PROGRESS, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD)


def lp(p):
    """Путь с \\\\?\\: у программ бывают файлы глубже 260 символов, обычный путь на них ломается."""
    return p if p.startswith("\\\\?\\") else "\\\\?\\" + os.path.abspath(p)


def nc(p):
    return os.path.normcase(os.path.abspath(p.removeprefix("\\\\?\\")))


def hsize(n):
    s = human(n)
    return s if lang_of(load()) == "ru" else s.replace("ГБ", "GB").replace("МБ", "MB").replace("КБ", "KB").replace("Б", "B")


def vol_info(root):
    name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    return (name.value, fs.value) if k32e.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261) else ("", "")


k32h = ctypes.WinDLL("kernel32", use_last_error=True)
k32h.CreateFileW.restype = wintypes.HANDLE
k32h.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
k32h.DeviceIoControl.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
k32h.CloseHandle.argtypes = (wintypes.HANDLE,)
HDD = {}


def is_hdd(letter):
    """Жёсткий диск с головками (HDD): у него «штраф за поиск». С него программы запускаются заметно медленнее, чем с SSD."""
    if letter not in HDD:
        HDD[letter] = None
        h = k32h.CreateFileW(f"\\\\.\\{letter}", 0, 3, None, 3, 0, None)  # без прав на чтение: только спросить про устройство
        if h and h != wintypes.HANDLE(-1).value:
            query, out, got = (ctypes.c_uint32 * 3)(7, 0, 0), (ctypes.c_uint32 * 3)(), wintypes.DWORD()  # StorageDeviceSeekPenaltyProperty
            if k32h.DeviceIoControl(h, 0x2D1400, query, 12, out, 12, byref(got), None) and got.value >= 9:  # IOCTL_STORAGE_QUERY_PROPERTY
                HDD[letter] = bool(out[2] & 0xFF)
            k32h.CloseHandle(h)
    return HDD[letter]


def mv_drives():
    """Несъёмные диски и папка на каждом, куда переносить программы."""
    st, out, mask = load(), [], k32.GetLogicalDrives()
    for i in range(26):
        root = f"{chr(65 + i)}:\\"
        if not mask >> i & 1 or k32.GetDriveTypeW(root) != 3:  # DRIVE_FIXED: флешку могут вынуть, и программа пропадёт
            continue
        try:
            u = shutil.disk_usage(root)
        except OSError:
            continue
        letter, (label, fs) = root[:2], vol_info(root)
        system = letter.upper() == SYSTEM_DRIVE[:2].upper()
        saved = st["move_dirs"].get(letter, "")
        target = saved if saved[:2].upper() == letter else os.environ.get("ProgramFiles", root + "Program Files") if system else root + "Program Files"
        out.append({"root": root, "letter": letter, "label": label, "fs": fs, "total": u.total, "free": u.free, "system": system, "target": target,
                    "hdd": bool(is_hdd(letter))})
    return out


def mv_readlink(p):
    t = os.readlink(p)
    for pre in ("\\\\?\\", "\\??\\"):
        t = t.removeprefix(pre)
    return t


def mv_allowed(parts):
    """Заходить ли в папку. parts — путь от корня диска в нижнем регистре."""
    n = parts[-1]
    if n in MV_SKIP or n.endswith((MOVING, "-updater")) or n.startswith(("$", ".")):
        return False
    if len(parts) == 1:
        return n not in MV_ROOT_SKIP
    if parts[0] == "users":  # в профиле программы живут только в AppData\Local и AppData\Roaming
        if len(parts) == 2:
            return n not in MV_PROFILE_SKIP
        if len(parts) == 3:
            return n == "appdata"
        if len(parts) == 4:
            return n in ("local", "roaming")
        if len(parts) == 5:
            return n not in MV_APPDATA_SKIP
    return True


def mv_counts(parts):
    """Может ли эта папка быть программой: не корень, не сам профиль, не хранилище вроде Program Files или Games."""
    return bool(parts) and parts[-1] not in MV_HOLDERS and not (parts[0] == "users" and len(parts) < 5)


def mv_lift(path, parts):
    while (len(parts) > 1 and (parts[-1] in MV_UP or MV_UP_VERSION.fullmatch(parts[-1])) and parts[-2] not in MV_HOLDERS
           and not (parts[0] == "users" and len(parts) <= 5)):
        path, parts = os.path.dirname(path), parts[:-1]
    return path, parts


def mv_main(name):
    return name.lower().endswith(".exe") and not NOT_MAIN.match(name) and not MV_NOT_MAIN.match(name)


def mv_find(root, job=None, depth=7):
    """Ищет программы: папку, где лежит основной exe (не удалитель и не установщик). Внутрь найденной программы не заходит.
    Возвращает {путь: [путь, exe]} и {куда ведёт junction: где он лежит} — так видно программы, перенесённые раньше."""
    found, links, stack = {}, {}, [(root, ())]
    while stack and not (job and (job.cancel or job.dirs > 600_000)):
        path, parts = stack.pop()
        if job:
            job.dirs += 1
            job.current = path
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            continue
        if any(e.name in (".git", "CACHEDIR.TAG") for e in entries):
            continue  # исходники в репозитории или папка сборки (cargo target), а не установленная программа
        if mv_counts(parts):
            exes = []
            for e in entries:
                try:
                    if mv_main(e.name) and e.is_file(follow_symlinks=False):
                        exes.append(e.path)
                except OSError:
                    pass
            if exes:
                home, _ = mv_lift(path, parts)
                found.setdefault(os.path.normcase(home), [home, []])[1].extend(exes)
                continue
        if len(parts) >= depth:
            continue
        for e in entries:
            try:
                sub = parts + (e.name.lower(),)
                if not mv_allowed(sub):
                    continue
                if e.is_junction():
                    links[nc(mv_readlink(e.path))] = e.path
                elif e.is_dir(follow_symlinks=False) and not e.is_symlink() and e.stat(follow_symlinks=False).st_file_attributes & 6 != 6:
                    stack.append((e.path, sub))  # скрытые системные ($Recycle.Bin и подобное) пропускаем
            except OSError:
                pass
    return found, links


def mv_path_ok(p):
    parts = p[3:].lower().split(os.sep)
    return os.path.isdir(p) and not _is_link(p) and all(mv_allowed(tuple(parts[:i + 1])) for i in range(len(parts)))


def mv_exes(p):
    try:
        return [e.path for e in os.scandir(p) if mv_main(e.name) and e.is_file()]
    except OSError:
        return []


def mv_deep_exes(p, depth=2):
    """exe во вложенных папках: у NVIDIA App главный exe лежит в CEF, а в корне — только служебные."""
    out, stack = [], [(p, 0)]
    while stack and len(out) < 200:
        d, n = stack.pop()
        try:
            for e in os.scandir(d):
                if e.is_dir(follow_symlinks=False) and n < depth and mv_allowed(("x", e.name.lower())):
                    stack.append((e.path, n + 1))
                elif n and mv_main(e.name) and e.is_file(follow_symlinks=False):
                    out.append(e.path)
        except OSError:
            pass
    return out


MV_UNINST = re.compile(r"(?i)unins\d{3}|uninst(?:all(?:er)?)?|uninstall .+")


def mv_uninstaller(path):
    """Удалитель в папке программы: unins000.exe (Inno), uninstall.exe и uninst.exe (NSIS), «Uninstall Waves Central.exe», Mp3tagUninstall.exe."""
    base = norm(os.path.basename(path))
    try:
        names = [e.name for e in os.scandir(path) if e.name.lower().endswith(".exe") and e.is_file()]
    except OSError:
        return ""
    for n in sorted(names, key=str.lower):
        stem = n[:-4]
        if MV_UNINST.fullmatch(stem) or stem.lower().endswith("uninstall") and len(pre := norm(stem[:-9])) >= 3 and (pre in base or base in pre):
            return os.path.join(path, n)
    return ""


def mv_reg_for(path, apps, name):
    """Запись «Программы и компоненты», чей удалитель или папка внутри этой программы. Из нескольких (в папке Steam — игры) берём похожую по имени."""
    root = nc(path)
    hits = [a for a in apps if any(q and (nc(q) == root or nc(q).startswith(root + os.sep))
                                   for q in (exe_of(os.path.expandvars(a["cmd"])), a["location"]))]
    like = [a for a in hits if mv_like(a["name"], path) or norm(name) and norm(VERSION_NOISE.sub(" ", a["name"])) in (norm(name), norm(os.path.basename(path)))]
    if not hits:  # удалитель вне папки (NVIDIA: rundll32): только точное совпадение имени
        want = {norm(name), norm(os.path.basename(path))} - {""}
        like = [a for a in apps if norm(VERSION_NOISE.sub(" ", a["name"])) in want]
    return (like or (hits if len(hits) == 1 else [None]))[0]


def mv_main_exe(path, exes):
    """Основной exe: имя совпадает с папкой, он лежит повыше и он покрупнее."""
    corp = lambda n: MV_CORP.sub("", norm(n)) or norm(n)  # «Adobe» есть у всех exe Adobe: сравниваем то, что после
    key = corp(os.path.basename(path))

    def score(p):
        stem = corp(Path(p).stem)
        try:
            size = os.path.getsize(p)
        except OSError:
            size = 0
        common = SequenceMatcher(None, stem, key).find_longest_match().size  # AfterFX и «Adobe After Effects»: общее «after»
        return stem == key, common if common >= 3 else 0, -p.count(os.sep), size

    return max(exes, key=score, default="")


ver_dll = ctypes.WinDLL("version")
ver_dll.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.c_void_p)
ver_dll.GetFileVersionInfoW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
ver_dll.VerQueryValueW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT))


def exe_info(path):
    """Название программы и издатель из свойств exe (вкладка «Подробно» в Проводнике)."""
    n = ver_dll.GetFileVersionInfoSizeW(path, None)
    buf = ctypes.create_string_buffer(n) if n else None
    if not n or not ver_dll.GetFileVersionInfoW(path, 0, n, buf):
        return {}
    p, size, langs, out = ctypes.c_void_p(), wintypes.UINT(), [], {}
    if ver_dll.VerQueryValueW(buf, r"\VarFileInfo\Translation", byref(p), byref(size)) and size.value >= 4:
        raw = ctypes.string_at(p, size.value)
        langs = [f"{int.from_bytes(raw[i:i + 2], 'little'):04x}{int.from_bytes(raw[i + 2:i + 4], 'little'):04x}" for i in range(0, len(raw) - 3, 4)]
    for key in ("ProductName", "FileDescription", "CompanyName", "Comments"):
        for code in langs + ["040904b0", "040904e4", "041904b0"]:
            if ver_dll.VerQueryValueW(buf, rf"\StringFileInfo\{code}\{key}", byref(p), byref(size)) and size.value > 1:
                if value := ctypes.wstring_at(p, size.value).split("\0")[0].strip():
                    out[key] = value
                    break
    return out


def mv_used(path, home, exes, a, runs):
    """Когда программу запускали в последний раз (как «Давно не открывал» в удалении программ), 0 — Windows не помнит."""
    paths, lnks, pf = runs
    roots = [nc(p) + os.sep for p in (path, home) if p]
    times = [t for p, t in paths.items() if any(p.startswith(r) for r in roots)]
    times += [pf[n] for n in (os.path.basename(e).lower()[:29] for e in exes) if n in pf]
    names = app_names(a)[0] if a else {norm(os.path.basename(path))}
    times += [lnks[n] for n in names if n in lnks]
    return int(max(times, default=0))


def mv_like(name, path):
    """Похоже ли название на имя папки: «Boris FX Sapphire» и «Sapphire 2025 Adobe» — да, «TeamProjectsLocalHub» и «After Effects» — нет."""
    b, n = (MV_CORP.sub("", norm(x)) or norm(x) for x in (os.path.basename(path), VERSION_NOISE.sub(" ", name)))
    return len(b) >= 3 and len(n) >= 3 and (b in n or n in b or SequenceMatcher(None, b, n).find_longest_match().size >= 5)


def mv_name(info, path):
    for key in ("ProductName", "FileDescription"):
        if (v := info.get(key, "")) and not MV_GENERIC.match(v):
            return v
    return os.path.basename(path)


class BmiHeader(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


u32i, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
u32i.PrivateExtractIconsW.argtypes = (wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
                                      ctypes.c_void_p, wintypes.UINT, wintypes.UINT)
u32i.DrawIconEx.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int, ctypes.c_int, wintypes.UINT,
                            wintypes.HANDLE, wintypes.UINT)
u32i.DestroyIcon.argtypes = (wintypes.HICON,)
gdi.CreateCompatibleDC.restype = wintypes.HDC
gdi.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi.CreateDIBSection.restype = wintypes.HANDLE
gdi.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
gdi.SelectObject.restype = wintypes.HANDLE
gdi.SelectObject.argtypes = (wintypes.HDC, wintypes.HANDLE)
gdi.DeleteObject.argtypes = (wintypes.HANDLE,)
gdi.DeleteDC.argtypes = (wintypes.HDC,)


def icon_png(path, size=64):
    """Значок exe в PNG с прозрачностью. Рисуем дважды — на чёрном и на белом: по разнице видно прозрачность любого значка,
    и старого без альфа-канала, и нового."""
    h = wintypes.HICON()
    got = u32i.PrivateExtractIconsW(path, 0, size, size, byref(h), None, 1, 0)
    if not got or got == 0xFFFFFFFF or not h:
        return b""
    dc = gdi.CreateCompatibleDC(None)
    bmi, bits = BmiHeader(sizeof(BmiHeader), size, -size, 1, 32), ctypes.c_void_p()  # минус — строки сверху вниз
    dib = gdi.CreateDIBSection(dc, byref(bmi), 0, byref(bits), None, 0)
    try:
        old, planes = gdi.SelectObject(dc, dib), []
        for fill in (0, 255):
            ctypes.memset(bits, fill, size * size * 4)
            u32i.DrawIconEx(dc, 0, 0, h, size, size, 0, None, 3)  # DI_NORMAL
            gdi.GdiFlush()
            planes.append(ctypes.string_at(bits, size * size * 4))
        gdi.SelectObject(dc, old)
    finally:
        gdi.DeleteObject(dib)
        gdi.DeleteDC(dc)
        u32i.DestroyIcon(h)
    black, white = planes
    out = bytearray(size * size * 4)
    for i in range(0, len(out), 4):
        a = 255 - min(255, max(0, white[i + 1] - black[i + 1]))
        if a:  # на чёрном фоне цвет уже умножен на прозрачность — делим обратно
            out[i], out[i + 1], out[i + 2], out[i + 3] = (min(255, black[i + 2] * 255 // a), min(255, black[i + 1] * 255 // a),
                                                          min(255, black[i] * 255 // a), a)
    if not any(out[3::4]):
        return b""
    from PIL import Image
    buf = io.BytesIO()
    Image.frombytes("RGBA", (size, size), bytes(out)).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def icon_data(path):
    """data:-ссылка на значок для интерфейса; готовые значки лежат в кэше, пока exe не поменялся."""
    if not path or not os.path.isfile(path):
        return ""
    s = os.stat(path)
    cached = ICONS / (hashlib.sha1(f"{os.path.normcase(path)}|{s.st_mtime_ns}|{s.st_size}".encode()).hexdigest() + ".png")
    try:
        png = cached.read_bytes()
    except OSError:
        try:
            png = icon_png(path)
        except Exception:
            png = b""
        try:
            ICONS.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(png)  # и пустой: не будем каждый раз мучить exe без значка
        except OSError:
            pass
    return "data:image/png;base64," + base64.b64encode(png).decode() if png else ""


def mv_measure(p):
    """(байт, файлов) без заходов в junction и симлинки: так же их потом и копируем."""
    size = count = 0
    stack = [lp(p)]
    while stack:
        try:
            it = os.scandir(stack.pop())
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_junction() or e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        size += e.stat(follow_symlinks=False).st_size
                        count += 1
                except OSError:
                    pass
    return size, count


def mv_records():
    try:
        return json.loads(MOVED.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def mv_record(link, dest):
    m = {k: v for k, v in mv_records().items() if nc(k) != nc(link)}
    if nc(link) != nc(dest):
        m[link] = dest
    MOVED.parent.mkdir(parents=True, exist_ok=True)
    MOVED.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")


def mv_moved():
    """Переносы Яйцечиста, у которых ссылка на месте и ведёт куда надо. Остальные записи забываем."""
    m = {link: dest for link, dest in mv_records().items()
         if _is_link(link) and os.path.isdir(dest) and nc(mv_readlink(link)) == nc(dest)}
    if m != mv_records():
        MOVED.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")
    return m


MV_CACHE = STATE.with_name("programs.json")  # прошлый поиск: при запуске программы видны сразу, а поиск идёт тихо в фоне


def mv_cache_load():
    try:
        items = json.loads(MV_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {i["id"]: i for i in items if isinstance(i, dict) and i.get("id") and os.path.isdir(i.get("path", ""))}


def mv_cache_save(s=None):
    s = s or MVS
    if not s or s.running and not s.cached:
        return  # недоделанный первый поиск не сохраняем
    try:
        MV_CACHE.parent.mkdir(parents=True, exist_ok=True)
        MV_CACHE.write_text(json.dumps(list(s.apps.values()), ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


class MvScan:
    def __init__(self):
        self.running, self.cancel, self.phase, self.dirs, self.current, self.error, self.apps = True, False, "find", 0, "", "", {}
        self.gen, self.cached, self.changes = 0, False, []  # gen — номер полного списка; changes — переносы и удаления во время поиска


def mv_scan_run(s):
    """Все несъёмные диски: сначала папки с программами, потом названия и значки, потом размеры."""
    try:
        mv_recover()
        cache = mv_cache_load()
        if cache:  # показываем прошлый список сразу, новый соберём рядом и подменим целиком
            s.apps, s.cached, s.gen = dict(cache), True, s.gen + 1
        homes, drives, runs, regs = {}, mv_drives(), launches(), installed()
        for a in regs:  # у одной папки бывает несколько записей (After Effects и его TeamProjectsLocalHub): берём похожую по имени
            if (h := app_home(a)) and os.path.isdir(h):
                old, base = homes.get(nc(h)), norm(os.path.basename(h))
                if not old or base in norm(a["name"]) and base not in norm(old["name"]):
                    homes[nc(h)] = a
        found, links = {}, {}
        for d in drives:
            f, l = mv_find(d["root"], s)
            found.update(f)
            links.update(l)
        moved = mv_moved()
        links.update({nc(dest): link for link, dest in moved.items()})
        mine = {nc(l) for l in moved}
        letters = {d["letter"].upper() for d in drives}
        for key, a in homes.items():  # программы из реестра, до которых обход не дошёл
            if key not in found and mv_path_ok(h := app_home(a)):
                found[key] = [h, mv_exes(h)]
        for key, link in links.items():
            if key not in found and nc(link) in mine and os.path.isdir(dest := moved[next(k for k in moved if nc(k) == nc(link))]):
                found[key] = [dest, mv_exes(dest)]
        own = nc(os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__)))
        kept = []
        for key in sorted(found, key=len):  # вложенное — часть программы выше
            if found[key][0][:2].upper() in letters and not any(key.startswith(k + os.sep) for k in kept) \
                    and not (own == key or own.startswith(key + os.sep)):
                kept.append(key)
        s.phase = "details"
        fresh = {} if s.cached else s.apps
        for key in kept:
            path, exes = found[key]
            home = links.get(key, "")
            if home and home[:2].upper() == path[:2].upper() and nc(home) not in mine:
                home = ""  # чужая ссылка в пределах диска — не наш перенос
            a = homes.get(key) or (homes.get(nc(home)) if home else None)
            if old := cache.get(path):  # уже знакомая программа: название и значок с прошлого раза
                fresh[path] = {**old, "home": home, "used": max(old.get("used") or 0, mv_used(path, home, exes, a, runs))}
                continue
            exes = exes + [e for e in mv_deep_exes(path) if e not in exes]
            exe = mv_main_exe(path, exes)
            info = exe_info(exe) if exe else {}
            if a and info and not mv_like(a["name"], path):
                a = None  # запись реестра о соседе по папке (у After Effects — TeamProjectsLocalHub): имя берём из самого exe
            if not a:  # папка в реестре не записана или записана иначе: ищем по удалителю, который лежит в ней
                a = mv_reg_for(path, regs, mv_name(info, path))
            icon = a["icon"] if a and a["icon"].lower().endswith((".exe", ".ico")) and os.path.isfile(a["icon"]) else exe
            pic = icon_data(icon)
            for alt in sorted(exes, key=lambda e: (e.count(os.sep), -os.path.getsize(e) if os.path.isfile(e) else 0))[:4]:
                if pic:
                    break
                pic = icon_data(alt)  # у главного exe бывает пустой значок: берём у соседа
            fresh[path] = {"id": path, "path": path, "name": a["name"] if a else mv_name(info, path),
                            "publisher": (a["publisher"] if a else "") or info.get("CompanyName", ""), "version": a["version"] if a else "",
                            "drive": path[:2].upper(), "home": home, "size": None, "icon": pic, "uninst": bool(mv_uninstaller(path)),
                            "reg": a["id"] if a else "", "used": mv_used(path, home, exes, a, runs)}
        if s.cached:
            for old, new in s.changes:  # что успели перенести или удалить, пока шёл поиск
                fresh.pop(old, None)
                if new:
                    fresh[new["id"]] = new
            s.apps, s.gen = fresh, s.gen + 1
        s.phase = "sizes"
        for item in list(s.apps.values()):
            item["size"] = mv_measure(item["path"])[0]
        s.phase = "done"
        s.running = False
        mv_cache_save(s)
    except Exception as e:
        s.error, s.phase = str(e), "done"
    finally:
        s.running = False


# ---------- что это за программа: описание из самого exe и из Википедии ----------
ABOUT = STATE.with_name("about.json")
ABOUT_LOCK = threading.Lock()
SOFT_WORDS = ("программ", "приложени", "браузер", "редактор", "утилит", "компьютерн", "игр", "драйвер", "плагин", "сервис", "клиент",
              "мессенджер", "платформ", "язык программирования", "операционн", "интерпретатор", "компилятор", "эмулятор", "медиаплеер",
              "software", "application", "browser", "editor", "utility", "video game", "driver", "plug-in", "plugin", "service", "client",
              "messenger", "platform", "programming language", "interpreter", "compiler", "emulator", "media player", "tool")


def wiki(lang, **params):
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode({"format": "json", "formatversion": 2, **params})
    req = urllib.request.Request(url, headers={"User-Agent": f"Yaytsechist/{VERSION} (Windows desktop app; https://github.com/{REPO})"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def about_name(name):
    return " ".join(re.sub(r"[®™©]", " ", VERSION_NOISE.sub(" ", name)).split())


def wiki_about(name, publisher, lang):
    """Статья о программе: заголовок совпадает с названием (уточнение в скобках не в счёт: «Go (язык программирования)»),
    это не страница значений, а в начале статьи — что это программа, игра, язык и подобное.
    Название ищем целиком и без имени издателя впереди: «Mozilla Firefox» — это и «Firefox»."""
    q = about_name(name)
    first, rest = (q.split(" ", 1) + [""])[:2]
    pub = norm(about_name(CORP.sub(" ", publisher or "")))
    names = [q] + ([rest] if rest and len(norm(rest)) >= 4 and norm(rest) not in BLOCK and (norm(first) in pub or pub.startswith(norm(first)) or not pub) else [])
    names += [n for n in (re.sub(r"(?i)\s+(?:desktop|app|client|launcher|for windows)$", "", q),) if n != q and len(norm(n)) >= 3]  # Telegram Desktop
    keys = {norm(n) for n in names}
    if not any(len(k) >= 2 for k in keys):
        return None
    for lang_ in dict.fromkeys((lang, "en")):
        for query in dict.fromkeys(names):
            for hit in wiki(lang_, action="query", list="search", srsearch=query, srlimit=6)["query"]["search"]:
                if norm(re.sub(r"\s*\(.*\)$", "", hit["title"])) not in keys:
                    continue
                page = wiki(lang_, action="query", prop="extracts|pageprops", ppprop="disambiguation", exintro=1, explaintext=1,
                            exsentences=3, redirects=1, titles=hit["title"])["query"]["pages"][0]
                text = " ".join(page.get("extract", "").split())
                low = text[:400].lower()
                if page.get("pageprops") is not None or not text or not any(w in low for w in SOFT_WORDS):
                    continue
                return {"text": text, "title": page["title"],
                        "url": f"https://{lang_}.wikipedia.org/wiki/" + urllib.parse.quote(page["title"].replace(" ", "_"))}
    return None


def mv_about(a, lang):
    """Описание программы. Из exe — сразу; из Википедии — один раз, потом из кэша (неудачу помним неделю)."""
    exes = mv_exes(a["path"]) + mv_deep_exes(a["path"])
    exe = mv_main_exe(a["path"], exes)
    info = exe_info(exe) if exe else {}
    local = next((v for k in ("FileDescription", "Comments") if (v := info.get(k, "")) and norm(v) != norm(a["name"])), "")
    out = {"exe": exe, "local": local, "product": info.get("ProductName", "")}
    key = f"{lang}|{norm(about_name(a['name']))}"
    with ABOUT_LOCK:
        try:
            cache = json.loads(ABOUT.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
    hit = cache.get(key)
    if hit is None or not hit.get("text") and time.time() - hit.get("t", 0) > 7 * 86400:
        try:
            hit = {**(wiki_about(a["name"], a.get("publisher", ""), lang) or {}), "t": int(time.time())}
        except Exception:
            return {**out, "offline": True}
        with ABOUT_LOCK:
            try:
                cache = json.loads(ABOUT.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cache = {}
            cache[key] = hit
            try:
                ABOUT.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
    return {**out, **{k: hit[k] for k in ("text", "title", "url") if hit.get(k)}}


def mv_public(a):
    return {k: a.get(k) for k in ("id", "name", "publisher", "version", "path", "drive", "home", "size", "icon", "reg", "used", "uninst")}


def mv_busy(paths):
    """Запущенные из этих папок процессы: [(pid, путь к exe)]."""
    roots = {nc(x) + os.sep for p in paths if p for x in (p, os.path.realpath(p))}  # по ссылке процесс виден под настоящим путём
    arr, got, out = (wintypes.DWORD * 8192)(), wintypes.DWORD(), []
    k32e.K32EnumProcesses(arr, sizeof(arr), byref(got))
    for pid in arr[:got.value // 4]:
        h = k32e.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf, n = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if k32e.QueryFullProcessImageNameW(h, 0, buf, byref(n)) and any(nc(buf.value).startswith(r) for r in roots):
                out.append((pid, buf.value))
        finally:
            k32e.CloseHandle(h)
    return out


def mv_kill(paths):
    for pid, _ in mv_busy(paths):
        if h := k32e.OpenProcess(1, False, pid):  # PROCESS_TERMINATE
            k32e.TerminateProcess(h, 1)
            k32e.CloseHandle(h)


def mv_free_name(path):
    if not os.path.lexists(path):
        return path
    i = 2
    while os.path.lexists(f"{path} ({i})"):
        i += 1
    return f"{path} ({i})"


def mv_plan(a, letter):
    """Что и куда переносить, и можно ли. src — где файлы сейчас, link — путь, по которому программу знает Windows."""
    letter = letter.upper()[:2]
    if not a:
        return {"error": tr("Программа не найдена, обнови список", "Program not found, refresh the list")}
    d = next((x for x in mv_drives() if x["letter"] == letter), None)
    src, home = a["path"], a["home"]
    link = home or src
    if not d:
        return {"error": tr(f"Диск {letter} не найден", f"Drive {letter} not found")}
    if src[:2].upper() == letter:
        return {"error": tr(f"Программа уже на диске {letter}", f"The program is already on {letter}")}
    if not os.path.isdir(src) or _is_link(src):
        return {"error": tr("Папки программы уже нет, обнови список", "The program folder is gone, refresh the list")}
    back = bool(home) and home[:2].upper() == letter
    if back:
        dest = home
        if os.path.lexists(home) and not _is_link(home):
            return {"error": tr(f"На старом месте уже есть папка: {home}", f"There is already a folder at the old location: {home}")}
    else:
        if nc(d["target"]) == nc(W) or nc(d["target"]).startswith(nc(W) + os.sep):
            return {"error": tr("В папку Windows переносить нельзя", "You can't move programs into the Windows folder")}
        dest = mv_free_name(os.path.join(d["target"], os.path.basename(link)))
        fs = vol_info(link[:3])[1].upper()
        if fs not in ("NTFS", "REFS"):
            return {"error": tr(f"На диске {link[:2]} ({fs or '?'}) нельзя оставить ссылку на новую папку, нужен NTFS",
                                f"Drive {link[:2]} ({fs or '?'}) can't hold a link to the new folder, NTFS is required")}
    if nc(dest).startswith(nc(src) + os.sep) or nc(src).startswith(nc(dest) + os.sep):
        return {"error": tr("Папка назначения внутри папки программы", "The destination is inside the program folder")}
    if a["size"] is None:
        a["size"] = mv_measure(src)[0]
    if a["size"] + 256 * 2 ** 20 > d["free"]:
        return {"error": tr(f"На диске {letter} не хватает места: нужно {hsize(a['size'])}, свободно {hsize(d['free'])}",
                            f"Not enough space on {letter}: {hsize(a['size'])} needed, {hsize(d['free'])} free")}
    busy = sorted({os.path.basename(p) for _, p in mv_busy([src, link])}, key=str.casefold)
    return {"ok": True, "src": src, "link": link, "dest": dest, "back": back, "size": a["size"], "free": d["free"], "busy": busy,
            "to": letter, "from": src[:2].upper(), "slow": bool(is_hdd(letter)) and not is_hdd(src[:2].upper())}


class MvJob:
    def __init__(self, item, plan):
        self.item, self.plan, self.phase, self.total, self.copied, self.base = item, plan, "prepare", 0, 0, 0
        self.file, self.error, self.cancel, self.result = "", "", False, None


def mv_copy(job, src, dst):
    """Копия со всеми атрибутами и датами (CopyFileEx, как Проводник), прогресс — по байтам. Ссылки внутри копируются ссылками."""
    def progress(total, done, *_):
        job.copied = job.base + done
        return 1 if job.cancel else 0  # PROGRESS_CANCEL / PROGRESS_CONTINUE

    cb = COPY_PROGRESS(progress)
    os.mkdir(lp(dst))
    dirs, stack = [(src, dst)], [(src, dst)]
    while stack:
        s, d = stack.pop()
        with os.scandir(lp(s)) as it:
            entries = list(it)
        for e in entries:
            if job.cancel:
                raise MoveCancelled
            sp, dp = os.path.join(s, e.name), os.path.join(d, e.name)
            if e.is_junction():
                _winapi.CreateJunction(mv_readlink(e.path), dp)
            elif e.is_symlink():
                os.symlink(os.readlink(e.path), dp, target_is_directory=e.is_dir())
            elif e.is_dir(follow_symlinks=False):
                os.mkdir(lp(dp))
                stack.append((sp, dp))
                dirs.append((sp, dp))
            else:
                job.file = sp
                if not k32e.CopyFileExW(lp(sp), lp(dp), cb, None, None, 0):
                    err = ctypes.get_last_error()
                    if job.cancel or err == 1235:  # ERROR_REQUEST_ABORTED
                        raise MoveCancelled
                    raise ctypes.WinError(err, f"{ctypes.FormatError(err).strip()}: {sp}")
                job.base += e.stat(follow_symlinks=False).st_size
                job.copied = job.base
    for s, d in reversed(dirs):  # папкам — их скрытость и даты, когда внутри уже всё записано
        attrs = k32e.GetFileAttributesW(lp(s))
        if attrs != 0xFFFFFFFF and attrs & 7:
            k32e.SetFileAttributesW(lp(d), attrs & 7)
        try:
            st = os.stat(lp(s))
            os.utime(lp(d), ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass


def mv_rollback(j):
    """Вернуть как было: недокопированное удалить, исходную папку назвать обратно, ссылку — как была."""
    src, tmp, link, dest = j["src"], j["tmp"], j["link"], j["dest"]
    if not os.path.isdir(lp(tmp)):
        return
    if os.path.lexists(lp(dest)) and not _is_link(dest):
        wipe(lp(dest))
    if _is_link(link):
        os.rmdir(link)  # rmdir у junction убирает только саму ссылку
    os.rename(lp(tmp), lp(src))
    if nc(link) != nc(src) and not os.path.lexists(link):
        _winapi.CreateJunction(src, link)


def mv_recover():
    try:
        j = json.loads(MOVE_JOURNAL.read_text("utf-8"))
    except (OSError, ValueError):
        return
    try:
        if j.get("stage") == "clean":
            wipe(lp(j["tmp"]))
        else:
            mv_rollback(j)
    except OSError:
        pass
    MOVE_JOURNAL.unlink(missing_ok=True)


def mv_run(job, record=True):
    """1) исходную папку переименовать — если её держит хоть одна программа, Windows не даст, и мы ничего не тронем;
    2) скопировать на новое место и сверить; 3) на старом месте junction; 4) старую копию удалить.
    Любая ошибка или отмена до шага 4 возвращает всё как было. record=False — без журнала и списка переносов (самопроверка)."""
    p = job.plan
    src, link, dest = p["src"], p["link"], p["dest"]
    j = {"src": src, "tmp": mv_free_name(src + MOVING), "link": link, "dest": dest, "stage": "copy"}

    def journal():
        if record:
            MOVE_JOURNAL.parent.mkdir(parents=True, exist_ok=True)
            MOVE_JOURNAL.write_text(json.dumps(j, ensure_ascii=False), "utf-8")

    try:
        before = mv_measure(src)
        job.total = before[0]
        os.rename(lp(src), lp(j["tmp"]))
    except OSError as e:
        job.error = tr("Папку держит другая программа или служба. Закрой её и попробуй ещё раз",
                       "Another program or service is using the folder. Close it and try again") if isinstance(e, PermissionError) else str(e)
        job.phase = "error"
        return
    journal()
    try:
        if _is_link(link) and nc(link) == nc(dest):
            os.rmdir(link)  # возвращаемся на старое место: ссылка там больше не нужна
        os.makedirs(lp(os.path.dirname(dest)), exist_ok=True)
        job.phase = "copy"
        mv_copy(job, j["tmp"], dest)
        job.phase = "verify"
        if mv_measure(dest) != before:
            raise OSError(tr("копия не совпала с оригиналом", "the copy does not match the original"))
        if nc(dest) != nc(link):
            job.phase = "link"
            if _is_link(link):
                os.rmdir(link)
            _winapi.CreateJunction(dest, link)
    except Exception as e:
        cancelled = isinstance(e, MoveCancelled)
        job.phase = "rollback"
        try:
            mv_rollback(j)
            undo = ""
        except OSError as e2:
            undo = tr(f" Вернуть сам не смог ({e2}), исходные файлы лежат в {j['tmp']}", f" Could not undo ({e2}), the original files are in {j['tmp']}")
        if record and not undo:
            MOVE_JOURNAL.unlink(missing_ok=True)
        job.error = (tr("Перенос отменён, всё осталось как было", "Moving cancelled, nothing has changed") if cancelled
                     else tr(f"Не получилось: {e}. Всё вернул как было", f"Failed: {e}. Everything was restored")) + undo
        job.phase = "cancelled" if cancelled else "error"
        return
    if record:
        mv_record(link, dest)
        j["stage"] = "clean"
        journal()
    job.phase = "clean"
    left = not wipe(lp(j["tmp"]))
    if record:
        MOVE_JOURNAL.unlink(missing_ok=True)
    job.result = {"dest": dest, "home": "" if nc(dest) == nc(link) else link, "left": j["tmp"] if left else ""}
    job.phase = "done"


def mv_forget(app_id, new=None):
    """Программу перенесли (new — она на новом месте) или удалили: поправить список, запомнить для идущего поиска и кэш."""
    MVS.apps.pop(app_id, None)
    if new:
        MVS.apps[new["id"]] = new
    MVS.changes.append((app_id, new))
    mv_cache_save()


def mv_job(job):
    mv_run(job)
    if job.phase == "done" and MVS:
        a = MVS.apps.get(job.item["id"], job.item)
        new = {**a, "id": job.result["dest"], "path": job.result["dest"], "drive": job.result["dest"][:2].upper(), "home": job.result["home"]}
        mv_forget(a["id"], new)
        job.result["item"] = mv_public(new)


# ---------- драйверы: обновления из Windows Update и старые копии в хранилище драйверов ----------
# Обновления берём там же, где «Центр обновления Windows»: он подбирает драйвер по коду устройства, поэтому подходит именно этому железу.
# Старые копии: в C:\Windows\System32\DriverStore после каждого обновления остаётся прежняя версия (у видеокарт — по гигабайту).
# Удаляем только ту, у которой есть более новая версия того же драйвера и которой не пользуется ни одно устройство;
# pnputil без /force всё равно откажется удалять драйвер, который занят.
DRV_LOCK = threading.Lock()
DRV = {"running": False, "updates": None, "old": None, "error": "", "results": None}


def ps_utf8(script, on_line=None):
    """PowerShell с выводом в UTF-8 (в названиях драйверов бывает кириллица). on_line — для построчного хода работы."""
    p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         creationflags=subprocess.CREATE_NO_WINDOW)
    out = []
    for line in p.stdout:
        out.append(line)
        if on_line and line.startswith("@@"):
            try:
                on_line(json.loads(line[2:]))
            except ValueError:
                pass
    p.wait()
    return p.returncode, "".join(out)


WU_SEARCH = "$s=New-Object -ComObject Microsoft.Update.Session;$q=$s.CreateUpdateSearcher();$r=$q.Search(\"IsInstalled=0 and Type='Driver' and IsHidden=0\");"


def drv_updates():
    code, out = ps_utf8(WU_SEARCH + "'@@'+(@($r.Updates|%{@{id=$_.Identity.UpdateID;title=$_.Title;cls=$_.DriverClass;maker=$_.DriverManufacturer;"
                                     "model=$_.DriverModel;date=$_.DriverVerDate.ToString('yyyy-MM-dd');size=[int64]$_.MaxDownloadSize}})|ConvertTo-Json -Compress -Depth 3)")
    line = next((l for l in out.splitlines() if l.startswith("@@")), None)
    if line is None:
        raise OSError(out.strip().splitlines()[-1] if out.strip() else "Windows Update не ответил")
    data = json.loads(line[2:] or "[]")
    return data if isinstance(data, list) else [data]


def drv_install(ids):
    """Скачать и поставить выбранные обновления по одному: так в полоске видно, какое сейчас и сколько осталось."""
    results = []

    def on(m):
        n, i = max(1, m["n"]), m["i"] - 1
        if m["step"] == "result":
            results.append({"title": m["title"], "ok": m["code"] in (2, 3), "reboot": bool(m["reboot"])})
        else:
            prog(("Скачиваю: " if m["step"] == "download" else "Устанавливаю: ") + m["title"], m["i"], m["n"],
                 (i + (0.15 if m["step"] == "download" else 0.6)) / n)

    ids_ps = ",".join("'" + re.sub(r"[^0-9a-fA-F-]", "", i) + "'" for i in ids)
    ps_utf8(WU_SEARCH + f"$ids=@({ids_ps});$list=@($r.Updates|?{{$ids -contains $_.Identity.UpdateID}});$n=$list.Count;$i=0;"
            "foreach($u in $list){$i++;'@@'+(@{step='download';i=$i;n=$n;title=$u.Title}|ConvertTo-Json -Compress);"
            "$c=New-Object -ComObject Microsoft.Update.UpdateColl;[void]$c.Add($u);$d=$s.CreateUpdateDownloader();$d.Updates=$c;[void]$d.Download();"
            "'@@'+(@{step='install';i=$i;n=$n;title=$u.Title}|ConvertTo-Json -Compress);"
            "$in=$s.CreateUpdateInstaller();$in.Updates=$c;$x=$in.Install();"
            "'@@'+(@{step='result';i=$i;n=$n;title=$u.Title;code=[int]$x.ResultCode;reboot=$x.RebootRequired}|ConvertTo-Json -Compress)}", on)
    return results


def drv_ver(text):
    """«03/29/2019 7.92.0.0» → ((2019, 3, 29), (7, 92, 0, 0))."""
    m = re.match(r"\s*(\d+)/(\d+)/(\d+)\s+([\d.]+)", text or "")
    return ((int(m[3]), int(m[1]), int(m[2])), tuple(int(x) for x in m[4].split(".") if x)) if m else ((0, 0, 0), ())


def drv_packages():
    import xml.etree.ElementTree as ET
    r = subprocess.run(["pnputil", "/enum-drivers", "/format", "xml"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    root = ET.fromstring(r.stdout.decode("utf-8", "replace").lstrip("\ufeff"))
    return [{"name": d.get("DriverName", ""), "orig": d.findtext("OriginalName", ""), "provider": d.findtext("ProviderName", ""),
             "cls": d.findtext("ClassName", ""), "ver": d.findtext("DriverVersion", "")} for d in root.iter("Driver")]


def drv_in_use():
    code, out = ps_utf8("(Get-CimInstance Win32_PnPSignedDriver).InfName|Sort-Object -Unique")
    return {l.strip().lower() for l in out.splitlines() if l.strip()}


def drv_store_dirs():
    """Папки хранилища драйверов: (имя inf, дата и версия из DriverVer) → папка. По ней считаем, сколько места займёт копия."""
    repo, out = os.path.join(W, "System32", "DriverStore", "FileRepository"), {}
    try:
        dirs = list(os.scandir(repo))
    except OSError:
        return out
    for d in dirs:
        inf = d.name.split("_", 1)[0] if ".inf_" in d.name else ""
        try:
            raw = open(os.path.join(d.path, inf), "rb").read(65536)
        except OSError:
            continue
        text = raw.decode("utf-16", "replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("latin-1")
        if m := re.search(r"(?im)^\s*DriverVer\s*=\s*([\d/]+)\s*,\s*([\d.]+)", text):
            out[(inf.lower(), drv_ver(f"{m[1]} {m[2]}"))] = d.path
    return out


def drv_old():
    """Старые копии драйверов: та же исходная inf, тот же издатель и класс, есть версия новее, а устройства этой не пользуются."""
    pk, used, dirs = drv_packages(), drv_in_use(), drv_store_dirs()
    groups = {}
    for d in pk:
        groups.setdefault((d["orig"].lower(), d["provider"].lower(), d["cls"].lower()), []).append(d)
    old = []
    for items in groups.values():
        if len(items) < 2:
            continue
        items.sort(key=lambda d: drv_ver(d["ver"]), reverse=True)
        for d in items[1:]:
            if d["name"].lower() in used or drv_ver(d["ver"]) >= drv_ver(items[0]["ver"]):
                continue
            folder = dirs.get((d["orig"].lower(), drv_ver(d["ver"])))
            old.append({**d, "newest": items[0]["ver"], "size": dir_size(folder) if folder else 0, "folder": folder or ""})
    return sorted(old, key=lambda d: -d["size"])


def drv_delete(names):
    known = {d["name"].lower() for d in DRV["old"] or []}
    done, freed, failed = 0, 0, []
    todo = [n for n in names if n.lower() in known]  # удаляем только то, что сами нашли
    for i, n in enumerate(todo):
        d = next(x for x in DRV["old"] if x["name"].lower() == n.lower())
        prog("Удаляю старый драйвер: " + (d["provider"] or d["orig"]), i + 1, len(todo), i / max(1, len(todo)))
        code, out = run("pnputil", "/delete-driver", n)
        if code == 0:
            done, freed = done + 1, freed + d["size"]
        else:
            failed.append(d["orig"])
    prog("", frac=1)
    DRV["old"] = [d for d in DRV["old"] if d["name"].lower() not in {n.lower() for n in todo} or d["orig"] in failed]
    return {"done": done, "freed": freed, "failed": failed}


# ---------- состояние и окно ----------

OLD_ORDER = [c[0] for c in CATEGORIES[:8]] + ["Кэш After Effects"]


def migrate_cats(cats):
    """До 1.1 галочки хранились списком по порядку пунктов: новый пункт сдвинул бы чужие галочки."""
    return dict(zip(OLD_ORDER, cats)) if isinstance(cats, list) else cats


DEFAULTS = {"applied": None, "cats": {c[0]: c[3] for c in CATEGORIES}, "ram_mask": RAM_DEFAULT,
            "auto_on": False, "auto_pct": 90, "int_on": False, "int_min": 30, "tray_on": False, "lang": "", "ask_delete": True, "menu_on": True, "hook_on": False, "ask_left": False,
            "move_dirs": {}}


def load(fallback=None):
    try:
        st = {**DEFAULTS, **json.loads(STATE.read_text("utf-8-sig"))}  # -sig: файл мог сохранить блокнот
        st["cats"] = migrate_cats(st["cats"])
        return st
    except FileNotFoundError:
        return dict(DEFAULTS)
    except (OSError, ValueError):  # файл как раз перезаписывается — агенту лучше взять прошлое состояние
        return fallback or dict(DEFAULTS)


def save(data):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, STATE)


# ---------- обновление и язык ----------

VERSION = "1.5.0"
REPO, ASSET = "fggtf24-cyber/yaytsechist", "Yaytsechist.exe"
TITLES = {"ru": "Яйцечист", "en": "Yaytsechist"}


def lang_of(st):
    """Язык из настроек, а если его не выбирали — как у Windows."""
    return st["lang"] or ("ru" if k32.GetUserDefaultUILanguage() & 0x3FF == 0x19 else "en")


def tr(ru, en):
    return en if lang_of(load()) == "en" else ru


def make_shortcut(lnk, exe):
    """Windows ищет программы по ярлыкам в «Пуске»: без него «яйцечист» не найдётся, файл-то называется латиницей."""
    # WScript.Shell пишет путь в ANSI: с «Яйцечист» в пути цель становится пустой, и «Пуск» ярлык прячет.
    # Поэтому ярлык рождается под латинским именем, путь в него пишет юникодный Shell.Application, а имя даём уже потом.
    q = lambda s: s.replace("'", "''")
    folder, tmp = os.path.dirname(lnk), "yaytsechist-new.lnk"
    code, _ = ps(f"$a=New-Object -ComObject Shell.Application;$d=$a.NameSpace('{q(folder)}');$f=$d.ParseName('{q(os.path.basename(lnk))}');"
                 f"if($f -and $f.GetLink.Path -eq '{q(exe)}'){{exit 0}};"
                 f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(os.path.join(folder, tmp))}');$s.TargetPath=$env:SystemRoot+'\\explorer.exe';$s.Save();"
                 f"$l=$d.ParseName('{tmp}').GetLink;$l.Path='{q(exe)}';$l.WorkingDirectory='{q(os.path.dirname(exe))}';$l.SetIconLocation('{q(exe)}',0);$l.Save();exit 3")
    if code == 3:
        os.replace(os.path.join(folder, tmp), lnk)


def shortcut_name(st):
    """Имя ярлыка в «Пуске» — то, что человек наберёт в поиске: по-русски, если язык русский или есть русская раскладка."""
    layouts = (ctypes.c_void_p * 32)()
    n = ctypes.windll.user32.GetKeyboardLayoutList(32, layouts)
    ru = lang_of(st) == "ru" or any((layouts[i] or 0) & 0x3FF == 0x19 for i in range(n))
    return TITLES["ru" if ru else "en"]


def find_window():
    return next(filter(None, (ctypes.windll.user32.FindWindowW(None, t) for t in TITLES.values())), 0)


def ver(text):
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def latest_release():
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"User-Agent": "Yaytsechist", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        rel = json.load(r)
    asset = next(a for a in rel["assets"] if a["name"] == ASSET)
    return {"version": rel["tag_name"].lstrip("v"), "url": asset["browser_download_url"], "size": asset["size"],
            "sha256": (asset.get("digest") or "").removeprefix("sha256:")}


def update_download(info, dest):
    """Скачивает новый exe и сверяет размер и SHA-256 из релиза. Битый файл не оставляет."""
    h = hashlib.sha256()
    try:
        prog("Скачиваю обновление", frac=0)
        with urllib.request.urlopen(info["url"], timeout=30) as r, open(dest, "wb") as f:
            while chunk := r.read(1 << 20):
                h.update(chunk)
                f.write(chunk)
                prog("Скачиваю обновление", f.tell(), info["size"], f.tell() / max(1, info["size"]))
        if os.path.getsize(dest) != info["size"] or (info["sha256"] and h.hexdigest() != info["sha256"]):
            raise ValueError("файл обновления повреждён")
    except Exception:
        if os.path.exists(dest):
            os.remove(dest)
        raise


def drop_old(exe):
    for old in glob.glob(glob.escape(exe) + ".old*"):
        try:
            os.remove(old)
        except OSError:
            pass  # ещё занят, удалится в следующий раз


def fresh_env():
    """Без RESET новый процесс решит, что он дочерний, и возьмёт временную папку, а с ней и код, запустившей его версии."""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def swap_exe(new, exe):
    """Запущенный exe нельзя перезаписать, но можно переименовать. Если подмена сорвалась, старый возвращается на место."""
    drop_old(exe)
    old = exe + ".old"
    if os.path.exists(old):  # из него ещё работает прежний агент, а такой файл Windows удалить не даст
        old += str(int(time.time()))
    os.replace(exe, old)
    try:
        os.replace(new, exe)
    except OSError:
        os.replace(old, exe)
        raise


def update_apply(info, restart=True):
    exe = sys.executable
    update_download(info, exe + ".new")
    swap_exe(exe + ".new", exe)
    if restart:
        ps("if(Get-ScheduledTask GameBoost -EA 0){Stop-ScheduledTask GameBoost -EA 0;Start-ScheduledTask GameBoost}")
        subprocess.Popen([exe, "--updated"], env=fresh_env(), creationflags=subprocess.DETACHED_PROCESS)
        os._exit(0)


class Api:
    """Методы, которые вызывает интерфейс (ui.html) через pywebview."""

    def get(self):
        st = load()
        return {**self.sysinfo(), "applied": bool(st["applied"]), "agent": agent_alive(),
                "cats": [{"name": c[0], "note": c[4], "on": st["cats"].get(c[0], c[3])} for c in CATEGORIES],
                "areas": [{"flag": f, "name": n, "note": t} for f, n, t in RAM_AREAS],
                "kinds": [k[0] for k in KINDS] + ["Другое"], "ext_kinds": KIND_OF, "lang": lang_of(st), "version": VERSION,
                "mask": st["ram_mask"], **{k: st[k] for k in ("auto_on", "auto_pct", "int_on", "int_min", "tray_on", "ask_delete", "menu_on", "hook_on", "ask_left")}}

    def sysinfo(self):
        return {"timer": query_timer(), "plan": plan_name()}

    def agent(self):
        return agent_running()

    def auto_last(self):
        try:
            return json.loads(AUTO_LOG.read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def mem(self):
        return mem()

    def put(self, key, value):
        if key not in DEFAULTS or key == "applied":
            return
        with SAVE_LOCK:  # pywebview вызывает методы из разных потоков: две записи подряд не должны затереть друг друга
            st = load()
            st[key] = value
            save(st)
        if key in ("auto_on", "int_on", "tray_on"):
            sync_agent(st)
        if key == "menu_on":
            sync_menu(value)
        if key == "hook_on":
            sync_hooks(value)
        if key == "lang":
            import webview
            webview.windows[0].set_title(TITLES[value])

    def progress(self):
        return PROG

    def scan(self):
        prog("", frac=0)
        out = []
        for i, c in enumerate(CATEGORIES):
            prog(c[0], i, len(CATEGORIES), i / len(CATEGORIES))
            out.append(scan(c))
        return out

    def clean_disk(self):
        st = load()["cats"]
        cats, freed = [c for c in CATEGORIES if st.get(c[0], c[3])], 0
        prog("", frac=0)
        for i, c in enumerate(cats):
            base = i / max(1, len(cats))
            prog(c[0], 0, 0, base)
            freed += clean(c, lambda d, n: prog(c[0], d, n, base + d / max(1, n) / len(cats)))
        prog("", frac=1)
        return freed

    def clean_ram(self):
        prog("", frac=0)
        r = clean_ram(load()["ram_mask"])
        prog("", frac=1)
        return r

    def antilag(self):
        st, nv = load(), 0
        if st["applied"]:
            disable(st["applied"])
            st["applied"], ok = None, [True, True]
        else:
            st["applied"] = enable()
            ok = ["power" in st["applied"], "bcd" in st["applied"]]
            nv = clean(NV_CACHE)
        save(st)
        sync_agent(st)
        running = agent_running()
        return {"on": bool(st["applied"]), "ok": ok + [running == wanted(st)], "agent": running, "nv": nv}

    def drives(self):
        found, mask = [], k32.GetLogicalDrives()
        for i in range(26):
            p = f"{chr(65 + i)}:\\"
            if mask >> i & 1 and k32.GetDriveTypeW(p) in (2, 3):  # съёмный, жёсткий
                try:
                    u = shutil.disk_usage(p)
                    found.append({"path": p, "total": u.total, "free": u.free})
                except OSError:
                    pass  # кардридер без карты
        return found

    def tree_pick(self):
        import webview
        r = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        return r[0] if r else None

    def tree_start(self, path):
        global TREE
        if not (TREE and TREE.running):
            TREE = Scan(path)
            threading.Thread(target=tree_walk, args=(TREE,), daemon=True).start()

    def tree_cancel(self):
        TREE.cancel = True

    def tree_progress(self):
        t = TREE
        return {"running": t.running, "files": t.files, "bytes": t.bytes, "current": t.current, "ready": bool(t.root)}

    def tree_info(self):
        t, u = TREE, shutil.disk_usage(TREE.path)
        drive = t.path == os.path.splitdrive(t.path)[0] + os.sep
        return {"path": t.path, "size": t.root.size, "count": t.root.count, "free": u.free, "total": u.total, "denied": t.denied,
                "hidden": max(0, u.total - u.free - t.root.size) if drive else 0}  # системное и закрытое от сканера

    def tree_dir(self, path):
        d = tree_node(TREE, path)
        return tree_list(d) if d else None

    def tree_map(self, path):
        d = tree_node(TREE, path)
        return tree_map(d, d.size / 700, 3) if d else []

    def tree_files(self, query=""):
        rows = tree_search(TREE, query) if query else heapq.nlargest(300, TREE.top)
        return [{"path": p, "size": s, "mtime": m} for s, p, m in rows]

    def tree_types(self):
        kinds = [{"name": n, "size": 0, "count": 0} for n, _ in KINDS] + [{"name": "Другое", "size": 0, "count": 0}]
        for e, (size, count) in TREE.exts.items():
            k = kinds[KIND_OF.get(e, len(KINDS))]
            k["size"] += size
            k["count"] += count
        top = heapq.nlargest(60, TREE.exts.items(), key=lambda x: x[1][0])
        return {"kinds": kinds, "exts": [{"ext": e, "size": v[0], "count": v[1], "kind": KIND_OF.get(e, len(KINDS))}
                                         for e, v in top if v[1]]}

    def tree_reveal(self, path):
        subprocess.Popen(f'explorer /select,"{path}"')

    def tree_delete(self, path, forever=False):
        if protected(path):
            return {"ok": False, "error": "Это системная папка, её удалять нельзя", "freed": 0}
        if wipe(path) if forever else recycle(path):
            return {"ok": True, "freed": tree_forget(TREE, path)}
        if os.path.isdir(path):  # удалилась только часть: пересчитать папку, чтобы схема не врала
            freed = tree_refresh(TREE, path)
            if freed:
                return {"ok": False, "error": "Часть файлов занята и не удалилась", "freed": freed}
        return {"ok": False, "error": "Не получилось: файл занят или удаление отменено", "freed": 0}

    def tree_export(self):
        import webview
        r = webview.windows[0].create_file_dialog(webview.FileDialog.SAVE, save_filename="место-на-диске.csv")
        if not r:
            return None
        out = r if isinstance(r, str) else r[0]
        with open(out, "w", encoding="utf-8-sig", newline="") as f:  # -sig: иначе Excel покажет кракозябры
            w = csv.writer(f, delimiter=";")
            w.writerow(["Папка", "Байт", "Файлов", "Изменена"])
            stack = [TREE.root]
            while stack:
                d = stack.pop()
                stack += d.dirs
                w.writerow([d.path(), d.size, d.count, time.strftime("%Y-%m-%d", time.localtime(d.mtime))])
        return out

    def update_check(self):
        """Новая версия: {"version": ...}, уже последняя: {"latest": True}, нет сети: None."""
        global UPDATE
        if not FROZEN:
            return {"latest": True}  # из исходников обновлять нечего
        try:
            UPDATE = latest_release()
        except Exception:
            return None
        return {"version": UPDATE["version"]} if ver(UPDATE["version"]) > ver(VERSION) else {"latest": True}

    def update_install(self):
        try:
            update_apply(UPDATE)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def reboot(self):
        run("shutdown", "/r", "/t", "5")

    def apps(self):
        sync_hooks(load()["hook_on"])  # реестр всегда как галочка: новые, обновившиеся, отменённые; выключено — вернуть всё
        apps = installed()
        last_used(apps, launches())
        return [{k: a[k] for k in ("id", "name", "publisher", "size", "location", "used")} for a in apps]

    def app_request(self):
        """Нажали «Удалить через Яйцечист» в Проводнике: вывести окно и сказать, какую программу выделить."""
        try:
            path = UNINSTALL_REQ.read_text("utf-8")
            UNINSTALL_REQ.unlink()
        except OSError:
            return None
        u32 = ctypes.windll.user32
        if h := find_window():
            if u32.IsIconic(h):
                u32.ShowWindow(h, 9)  # SW_RESTORE, только если свёрнуто: развёрнутое окно не трогаем
            u32.SetForegroundWindow(h)
        if not APPS:
            installed()
        if path.startswith("key:"):  # нажали «Удалить» в «Параметрах» — сразу спросить про удаление
            key, (hive, _, rest) = path[4:], path[4:].partition("\\")
            name = reg_get(hive, rest, "DisplayName") if hive in HIVES else None
            found = key if key in APPS else next((a["id"] for a in APPS.values() if a["name"] == name), None)
            return {"path": name or key, "id": found, "ask": True}
        return {"path": path, "id": find_app(path)}

    def uninstall_start(self, app_id):
        global PROC
        a = APPS.get(app_id)
        if not a or is_hook(a["cmd"]):
            return tr("Не нашлась команда удаления этой программы", "This program's uninstall command was not found")
        unhook(a)  # своему удалителю программа достаётся с реестром как был; если удаление отменят — перехватим снова
        try:
            PROC = subprocess.Popen(uninstall_cmd(a["cmd"]))
        except (OSError, KeyError) as e:
            return str(e)

    def uninstall_state(self, app_id):
        """Удалители вроде NSIS сразу запускают свою копию и выходят, поэтому конец удаления — это пропавшая запись в реестре."""
        return {"running": bool(PROC and PROC.poll() is None), "gone": not key_exists(app_id)}

    def leftovers(self, app_id):
        global LEFT
        items = leftovers(APPS[app_id])
        LEFT = {i["path"]: i for i in items}
        return items

    def adobe_leftovers(self):
        global LEFT
        installed()
        items = adobe_leftovers()
        LEFT = {i["path"]: i for i in items}
        return items

    def leftovers_delete(self, paths):
        roots, done, freed = file_roots(), 0, 0
        for p in paths:
            if p in LEFT and remove_leftover(LEFT[p], roots):  # удаляем только то, что сами нашли
                done += 1
                freed += LEFT[p]["size"] or 0
        return {"done": done, "failed": len(paths) - done, "freed": freed}


    # ---------- перенос программ ----------

    def mv_drives(self):
        return mv_drives()

    def mv_scan(self):
        global MVS
        if not (MVS and MVS.running):
            MVS = MvScan()
            threading.Thread(target=mv_scan_run, args=(MVS,), daemon=True).start()

    def mv_state(self, have=0, gen=-1):
        """Ход поиска. Программы со значками приходят по мере готовности: have — сколько их уже у интерфейса.
        Если список подменили целиком (показали кэш, потом новый поиск), gen другой — отдаём весь список заново.
        Размеры — все посчитанные на сейчас."""
        s = MVS
        out = {"running": s.running, "phase": s.phase, "dirs": s.dirs, "current": s.current, "error": s.error,
               "gen": s.gen, "cached": s.cached}
        apps = list(s.apps.values())
        if gen != s.gen:
            have, out["reset"] = 0, True
        out["apps"] = [mv_public(a) for a in apps[have:]]
        if s.phase in ("sizes", "done"):
            out["sizes"] = {a["id"]: a["size"] for a in apps if a["size"] is not None}
        return out

    def mv_target(self, letter):
        """Выбрать папку, куда переносить программы на этом диске."""
        import webview
        letter = letter.upper()[:2]
        r = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER, directory=letter + "\\")
        if not r:
            return None
        path = os.path.normpath(r if isinstance(r, str) else r[0])
        if path[:2].upper() != letter:
            return {"error": tr(f"Эта папка не на диске {letter}", f"This folder is not on drive {letter}")}
        if nc(path) == nc(W) or nc(path).startswith(nc(W) + os.sep):
            return {"error": tr("В папку Windows переносить нельзя", "You can't move programs into the Windows folder")}
        with SAVE_LOCK:
            st = load()
            st["move_dirs"] = {**st["move_dirs"], letter: path}
            save(st)
        return {"target": path}

    def mv_check(self, app_id, letter):
        return mv_plan(MVS and MVS.apps.get(app_id), letter)

    def mv_go(self, app_id, letter, kill=False):
        """Запустить перенос. Вернёт текст ошибки или None."""
        global MVJ
        if MVJ and MVJ.phase not in ("done", "error", "cancelled"):
            return tr("Уже идёт перенос", "Another move is in progress")
        a = MVS and MVS.apps.get(app_id)
        plan = mv_plan(a, letter)
        if plan.get("error"):
            return plan["error"]
        if plan["busy"]:
            if not kill:
                return tr("Программа запущена", "The program is running")
            mv_kill([plan["src"], plan["link"]])
            time.sleep(1)
            if mv_busy([plan["src"], plan["link"]]):
                return tr("Не получилось закрыть программу", "Could not close the program")
        MVJ = MvJob(a, plan)
        threading.Thread(target=mv_job, args=(MVJ,), daemon=True).start()

    def mv_progress(self):
        j = MVJ
        return {"phase": j.phase, "total": j.total, "copied": j.copied, "file": j.file, "error": j.error, "result": j.result}

    def mv_uninstall(self, app_id):
        """Программа без записи в «Программах и компонентах», но со своим удалителем в папке (unins000.exe и подобные) — запустить его."""
        global MVU
        a = MVS and MVS.apps.get(app_id)
        exe = a and mv_uninstaller(a["path"])
        if not exe:
            return tr("Удалитель не нашёлся", "Uninstaller not found")
        try:
            MVU = subprocess.Popen([exe], cwd=a["path"])
        except OSError as e:
            return str(e)

    def mv_uninstall_state(self, app_id):
        """Удалитель Inno сразу копирует себя во временную папку и выходит: конец удаления — это пропавший главный exe."""
        a = MVS and MVS.apps.get(app_id)
        gone = not a or not os.path.isdir(a["path"]) or not mv_exes(a["path"])
        if gone and a:
            if a["home"] and _is_link(a["home"]) and not os.path.isdir(a["path"]):
                os.rmdir(a["home"])
            mv_forget(app_id)
        return {"running": bool(MVU and MVU.poll() is None), "gone": gone}

    def mv_delete(self, app_id, kill=False):
        """Программа без удалителя (портативная): папку удалить совсем (иначе место на диске не освободится), ссылку на старом месте — убрать."""
        a = MVS and MVS.apps.get(app_id)
        if not a or not os.path.isdir(a["path"]):
            return {"error": tr("Папки программы уже нет", "The program folder is gone")}
        if protected(a["path"]):
            return {"error": tr("Это системная папка, её удалять нельзя", "This is a system folder and cannot be deleted")}
        paths = [a["path"], a["home"]]
        if mv_busy(paths):
            if not kill:
                return {"busy": sorted({os.path.basename(p) for _, p in mv_busy(paths)}, key=str.casefold)}
            mv_kill(paths)
            time.sleep(1)
        if not recycle(a["path"], undo=False):
            return {"error": tr("Часть файлов занята и не удалилась", "Some files are in use and were not deleted")}
        if a["home"] and _is_link(a["home"]):
            os.rmdir(a["home"])
        mv_moved()  # забыть перенос, ссылки больше нет
        mv_forget(app_id)
        return {"ok": True, "freed": a["size"] or 0}

    def mv_prune(self):
        """После удаления программы: убрать из списка тех, чьих папок больше нет."""
        if not MVS:
            return []
        gone = [i for i, a in list(MVS.apps.items()) if not os.path.isdir(a["path"])]
        for i in gone:
            mv_forget(i)
        return gone

    def mv_about(self, app_id):
        a = MVS and MVS.apps.get(app_id)
        return mv_about(a, lang_of(load())) if a else {}

    def mv_reveal(self, app_id):
        a = MVS and MVS.apps.get(app_id)
        if a and os.path.isdir(a["path"]):
            subprocess.Popen(["explorer", a["path"]])

    def open_url(self, url):
        if str(url).startswith("https://") and ".wikipedia.org/wiki/" in url:
            os.startfile(url)

    # ---------- окно без системного заголовка: свои кнопки и перетаскивание ----------

    def win(self, what):
        h = MAIN_HWND or find_window()
        if not h:
            return
        u32 = ctypes.windll.user32
        if what == "drag":  # как если бы потянули за заголовок: работают прилипание к краям и встряхивание
            pt = wintypes.POINT()
            u32.GetCursorPos(byref(pt))
            u32.ReleaseCapture()
            u32.PostMessageW(h, 0xA1, 2, (pt.y & 0xFFFF) << 16 | pt.x & 0xFFFF)  # WM_NCLBUTTONDOWN, HTCAPTION
        elif what == "top":
            u32.ReleaseCapture()
            u32.PostMessageW(h, 0xA1, 12, 0)  # HTTOP: тянуть за верхний край
        elif what == "min":
            u32.ShowWindow(h, 6)
        elif what == "max":
            u32.ShowWindow(h, 9 if u32.IsZoomed(h) else 3)
        elif what == "close":
            u32.PostMessageW(h, 0x10, 0, 0)  # WM_CLOSE — как крестик Windows

    # ---------- драйверы ----------

    def drv_scan(self):
        """Долго (Windows Update ищет до минуты): идёт в фоне, интерфейс спрашивает drv_state."""
        if DRV["running"]:
            return

        def work():
            try:
                prog("Ищу старые копии драйверов", frac=.05)
                DRV["old"] = drv_old()
                prog("Спрашиваю Windows Update, какие драйверы новее", frac=.3)
                DRV["updates"] = drv_updates()
                prog("", frac=1)
            except Exception as e:
                DRV["error"] = str(e)
            finally:
                DRV["running"] = False

        DRV.update(running=True, error="", results=None)
        threading.Thread(target=work, daemon=True).start()

    def drv_state(self):
        return DRV

    def drv_install(self, ids):
        prog("", frac=0)
        res = drv_install(ids)
        prog("", frac=1)
        done = {r["title"] for r in res if r["ok"]}
        DRV["updates"] = [u for u in DRV["updates"] or [] if u["title"] not in done]
        return res

    def drv_clean(self, names):
        prog("", frac=0)
        return drv_delete(names)

    def win_move(self, dx, dy):
        """Запасной способ двигать окно, если системное перетаскивание не подхватилось: сдвиг в пикселях экрана."""
        h, r = MAIN_HWND or find_window(), wintypes.RECT()
        if h and not ctypes.windll.user32.IsZoomed(h) and ctypes.windll.user32.GetWindowRect(h, byref(r)):
            ctypes.windll.user32.SetWindowPos(h, None, r.left + int(dx), r.top + int(dy), 0, 0, 0x15)  # NOSIZE | NOZORDER | NOACTIVATE

    def mv_cancel(self):
        if MVJ:
            MVJ.cancel = True


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u32w = ctypes.WinDLL("user32")
u32w.CallWindowProcW.restype = ctypes.c_ssize_t
u32w.CallWindowProcW.argtypes = (ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u32w.SetWindowLongPtrW.restype = ctypes.c_void_p
u32w.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
u32w.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
u32w.IsZoomed.argtypes = (wintypes.HWND,)
_KEEP = []
MAIN_HWND = 0


def hide_caption(h):
    """WM_NCCALCSIZE: отдаём клиентской части и полосу заголовка. Бока и низ остаются рамкой — за них окно тянется как обычно.
    Развёрнутое окно Windows выдвигает за край экрана на толщину рамки — сверху её возвращаем, иначе срежется верх."""
    old = None

    def proc(hwnd, msg, wp, lp):
        if msg == 0x83 and wp:
            rc = ctypes.cast(lp, ctypes.POINTER(wintypes.RECT)).contents
            top = rc.top
            r = u32w.CallWindowProcW(old, hwnd, msg, wp, lp)
            rc.top = top + (ctypes.windll.user32.GetSystemMetrics(33) + ctypes.windll.user32.GetSystemMetrics(92) if u32w.IsZoomed(hwnd) else 0)
            return r
        return u32w.CallWindowProcW(old, hwnd, msg, wp, lp)

    cb = WNDPROC(proc)
    _KEEP.append(cb)  # иначе сборщик мусора уберёт функцию, а Windows продолжит её звать
    old = u32w.SetWindowLongPtrW(h, -4, ctypes.cast(cb, ctypes.c_void_p))  # GWLP_WNDPROC
    u32w.SetWindowPos(h, None, 0, 0, 0, 0, 0x27)  # SWP_FRAMECHANGED | NOMOVE | NOSIZE | NOZORDER


def gui(check=False):
    """check=True — открыть окно, убедиться, что интерфейс получил данные от Python, и выйти (код 0/1)."""
    import webview
    if "--updated" in sys.argv:
        time.sleep(2)  # старая версия ещё закрывается и держит мьютекс окна
    if FROZEN:
        drop_old(sys.executable)
    ctypes.WinDLL("kernel32", use_last_error=True).CreateMutexW(None, False, "GameBoostWindow")
    if ctypes.get_last_error() == 183 and not check:  # ERROR_ALREADY_EXISTS — окно уже открыто, показать его
        u32 = ctypes.windll.user32
        if h := find_window():
            u32.ShowWindow(h, 9)  # SW_RESTORE
            u32.SetForegroundWindow(h)
        return
    w = webview.create_window(TITLES[lang_of(load())], str(ASSETS / "ui.html"), js_api=Api(),
                              width=1120, height=720, min_size=(900, 600), background_color="#191919")

    def titlebar():
        """Окно без полосы заголовка: рамка, тень, скругления и прилипание к краям остаются системными (окно всё так же
        «с заголовком» для Windows), а место заголовка отдаём интерфейсу — там свои кнопки, как в macOS."""
        global MAIN_HWND
        w.events.shown.wait(10)
        try:
            h = MAIN_HWND = int(w.native.Handle.ToInt64())  # своё окно, а не первое попавшееся с таким заголовком
        except Exception:
            h = find_window()
        for attr, value in ((20, 1), (34, 0x1B1B1E), (33, 2)):  # тёмная тема, цвет рамки, скруглённые углы
            ctypes.windll.dwmapi.DwmSetWindowAttribute(h, attr, byref(ctypes.c_int(value)), 4)
        hide_caption(h)

    def probe():
        for _ in range(60):
            time.sleep(0.5)
            try:
                if w.evaluate_js("typeof S != 'undefined' && !!S && document.querySelectorAll('#cats .row').length > 0"):
                    os._exit(0)
            except Exception:
                pass
        os._exit(1)

    def started():
        # из Temp нас запускает чужой установщик (копия exe как old-uninstaller.exe): этот путь в реестр и ярлык писать нельзя
        if FROZEN and not os.path.normcase(os.path.realpath(sys.executable)).startswith(os.path.normcase(os.path.realpath(tempfile.gettempdir())) + os.sep):
            programs = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            name = shortcut_name(load())
            for other in TITLES.values():  # ярлык под другим именем — от прошлых версий, второй в поиске не нужен
                if other != name:
                    (programs / f"{other}.lnk").unlink(missing_ok=True)
            threading.Thread(target=lambda: (make_shortcut(str(programs / f"{name}.lnk"), sys.executable),
                                             sync_menu(load()["menu_on"]), sync_hooks(load()["hook_on"])), daemon=True).start()
        titlebar()
        if check:
            probe()

    webview.start(started)


# ---------- самопроверка ----------

def mv_selftest():
    """Перенос программ: поиск, перенос туда и обратно, занятая папка и отмена ничего не портят."""
    with tempfile.TemporaryDirectory() as root:  # временная папка играет роль корня диска
        for d in (r"Program Files\Foo\bin", r"Games\Bar\Binaries\Win64", r"Data\photos", r"node_modules\x", r"Program Files\Baz",
                  r"Games\Solo", r"Users\me\AppData\Local\Discord\app-1.0.9", r"Users\me\Documents\Tool"):
            os.makedirs(os.path.join(root, d))
        for f in (r"Program Files\Foo\bin\foo.exe", r"Games\Bar\Binaries\Win64\bar.exe", r"Games\Bar\unins000.exe", r"node_modules\x\y.exe",
                  r"Program Files\Baz\setup.exe", r"Games\loose.exe", r"Games\Solo\solo.exe", r"Users\me\AppData\Local\Discord\Update.exe",
                  r"Users\me\AppData\Local\Discord\app-1.0.9\Discord.exe", r"Users\me\Documents\Tool\tool.exe"):
            Path(root, f).write_bytes(b"MZ")
        found, _ = mv_find(root)
        want = {r"Program Files\Foo", r"Games\Bar", r"Games\Solo", r"Users\me\AppData\Local\Discord"}
        assert {v[0] for v in found.values()} == {os.path.join(root, p) for p in want}, found
        assert mv_main_exe(os.path.join(root, "Foo"), [os.path.join(root, "a", "zzz.exe"), os.path.join(root, "foo.exe")]).endswith("foo.exe")
        os.makedirs(os.path.join(root, "dev", "target", "release"))  # папка сборки Rust — не программа
        Path(root, "dev", "target", "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55")
        Path(root, "dev", "target", "release", "hello.exe").write_bytes(b"MZ")
        assert not any("target" in v[0] for v in mv_find(root)[0].values()), "кэш сборки принят за программу"
        nv = os.path.join(root, "NVIDIA App")  # главный exe во вложенной папке, удалители разных видов
        os.makedirs(os.path.join(nv, "CEF"))
        for f in (os.path.join("CEF", "NVIDIA App.exe"), "DarkModeCheck.exe", "NetFltUninstall.exe"):
            Path(nv, f).write_bytes(b"MZ")
        assert mv_main_exe(nv, mv_exes(nv) + mv_deep_exes(nv)).endswith("NVIDIA App.exe")
        assert not mv_uninstaller(nv), "чужой удалитель драйвера принят за удалитель программы"
        for f in ("unins000.exe", "Uninstall NVIDIA App.exe", "NVIDIAAppUninstall.exe", "uninst.exe"):
            Path(nv, f).write_bytes(b"MZ")
            assert mv_uninstaller(nv), f
            os.remove(os.path.join(nv, f))
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        src, dest = os.path.join(a, "App"), os.path.join(b, "Program Files", "App")
        os.makedirs(os.path.join(src, "sub"))
        Path(src, "app.exe").write_bytes(b"x" * 1000)
        Path(src, "sub", "data.bin").write_bytes(b"y" * 500)
        k32e.SetFileAttributesW(os.path.join(src, "sub"), 2)  # скрытая папка останется скрытой
        job = MvJob({}, {"src": src, "link": src, "dest": dest})
        mv_run(job, record=False)
        assert job.phase == "done" and job.copied == 1500, job.error
        assert _is_link(src) and Path(src, "sub", "data.bin").read_bytes() == b"y" * 500, "по старому пути программа не открывается"
        assert os.path.isfile(os.path.join(dest, "app.exe")) and not glob.glob(glob.escape(src) + MOVING + "*"), "старая копия осталась"
        assert k32e.GetFileAttributesW(os.path.join(dest, "sub")) & 2, "потерялась скрытость папки"
        job = MvJob({}, {"src": dest, "link": src, "dest": src})  # обратно на старое место
        mv_run(job, record=False)
        assert job.phase == "done" and not _is_link(src) and os.path.isfile(os.path.join(src, "app.exe")) and not os.path.exists(dest), job.error
        with open(os.path.join(src, "sub", "data.bin")):  # программа запущена и держит файл
            job = MvJob({}, {"src": src, "link": src, "dest": dest})
            mv_run(job, record=False)
        assert job.phase == "error" and not _is_link(src) and not os.path.exists(dest), "занятую папку начали переносить"
        job = MvJob({}, {"src": src, "link": src, "dest": dest})
        job.cancel = True
        mv_run(job, record=False)
        assert job.phase == "cancelled" and os.path.isfile(os.path.join(src, "sub", "data.bin")) and not _is_link(src) and not os.path.exists(dest)
        assert not mv_busy([src]) and mv_busy([os.path.dirname(sys.executable)]), "не видно запущенных процессов"
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:  # остатки перенесённой программы
        real, link = os.path.join(b, "App"), os.path.join(a, "App")
        os.makedirs(real)
        Path(real, "keep.txt").write_text("x")
        _winapi.CreateJunction(real, link)
        assert sized(link)["size"] == 0
        assert remove_leftover({"kind": "dir", "path": link, "size": 0}, [a])
        assert not os.path.lexists(link) and os.path.exists(os.path.join(real, "keep.txt")), "удаление ссылки задело папку на другом диске"
        runs = ({nc(os.path.join(real, "app.exe")): 50.0}, {}, {"app.exe": 70.0})
        assert mv_used(real, "", [os.path.join(real, "app.exe")], None, runs) == 70
    assert icon_png(sys.executable).startswith(b"\x89PNG"), "значок exe не достался"
    assert exe_info(os.path.join(W, "explorer.exe")).get("CompanyName"), "не прочитались свойства exe"
    assert mv_allowed(("program files",)) and not mv_allowed(("windows",)) and not mv_allowed(("users", "me", "documents"))



def selftest():
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
        old, new = os.path.join(tmp, "old.tmp"), os.path.join(tmp, "new.tmp")
        os.makedirs(os.path.join(tmp, "sub"))
        deep = os.path.join(tmp, "sub", "deep.tmp")
        precious = os.path.join(outside, "precious.txt")
        for p in (old, new, deep, precious):
            Path(p).write_text("x" * 100)
        for p in (old, deep, precious):
            os.utime(p, (time.time() - 2 * DAY,) * 2)
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(tmp, "link"), outside], capture_output=True)
        cat = ("test", [tmp], DAY, True)
        assert scan(cat) == 200, scan(cat)
        assert clean(cat) == 200
        assert not os.path.exists(old) and not os.path.exists(os.path.join(tmp, "sub")), "старое не удалено"
        assert os.path.exists(new), "удалён свежий файл"
        assert os.path.exists(precious), "очистка прошла через junction!"
    assert not wanted(DEFAULTS) and wanted({**DEFAULTS, "tray_on": True})
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
        os.makedirs(os.path.join(tmp, "a", "b"))
        Path(tmp, "a", "b", "film.mp4").write_bytes(b"x" * 1000)
        Path(tmp, "a", "note.txt").write_bytes(b"x" * 10)
        Path(outside, "big.bin").write_bytes(b"x" * 5000)
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(tmp, "link"), outside], capture_output=True)
        t = Scan(tmp)
        tree_walk(t)
        assert (t.root.size, t.root.count) == (1010, 2), "сканер посчитал не то или прошёл через junction"
        assert tree_node(t, os.path.join(tmp, "a", "b")).size == 1000
        assert [k[0] for k in tree_map(t.root, 0, 6)] == ["a"] and tree_list(t.root)["items"][0]["name"] == "a"
        assert tree_search(t, "FILM")[0][0] == 1000 and t.exts["mp4"] == [1000, 1]
        assert tree_forget(t, os.path.join(tmp, "a", "b")) == 1000 and t.root.size == 10 and t.exts["mp4"] == [0, 0]
        assert not t.top[0][1].endswith("film.mp4") and tree_forget(t, os.path.join(tmp, "a", "note.txt")) == 10
        assert t.root.size == 0 and t.root.count == 0 and not protected(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "d"))
        Path(tmp, "d", "free.bin").write_bytes(b"x" * 300)
        Path(tmp, "d", "busy.mp4").write_bytes(b"x" * 20)
        t = Scan(tmp)
        tree_walk(t)
        with open(os.path.join(tmp, "d", "busy.mp4")):  # занят: Windows не даст удалить
            assert not wipe(os.path.join(tmp, "d"))
        assert not os.path.exists(os.path.join(tmp, "d", "free.bin")), "свободный файл не удалился навсегда"
        assert tree_refresh(t, os.path.join(tmp, "d")) == 300 and t.root.size == 20 and t.exts["mp4"] == [20, 1]
        assert wipe(os.path.join(tmp, "d")) and not os.path.exists(os.path.join(tmp, "d"))
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
        Path(outside, "precious.txt").write_text("x")
        os.makedirs(os.path.join(tmp, "d"))
        subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(tmp, "d", "link"), outside], capture_output=True)
        assert wipe(os.path.join(tmp, "d")) and os.path.exists(os.path.join(outside, "precious.txt")), "удаление прошло через junction!"
    assert protected("C:\\") and protected(W) and protected(W + r"\System32\x.dll") and protected(os.environ["ProgramFiles"])
    assert tree_map(Dir("x", None), 1, 3) == [] and kind("a.MKV") == 0 and kind("нет расширения") == len(KINDS)
    assert ver("v1.10.0") > ver("1.9.9") and not ver("1.0.0") > ver(VERSION) and lang_of({"lang": "en"}) == "en"
    with tempfile.TemporaryDirectory() as tmp:
        src, dest, exe = (os.path.join(tmp, n) for n in ("src.bin", "new.bin", "app.exe"))
        Path(src).write_bytes(b"new")
        Path(exe).write_bytes(b"old")
        good = {"url": Path(src).as_uri(), "size": 3, "sha256": hashlib.sha256(b"new").hexdigest()}
        try:
            update_download({**good, "sha256": "0" * 64}, dest)
            assert False, "принят файл с чужой контрольной суммой"
        except ValueError:
            assert not os.path.exists(dest), "битое обновление осталось на диске"
        update_download(good, dest)
        swap_exe(dest, exe)
        assert Path(exe).read_bytes() == b"new" and Path(exe + ".old").read_bytes() == b"old" and not os.path.exists(dest)
        Path(dest).write_bytes(b"newer")
        with open(exe + ".old"):  # занят, как файл работающей программы
            swap_exe(dest, exe)
        assert Path(exe).read_bytes() == b"newer" and len(glob.glob(glob.escape(exe) + ".old*")) == 2, "занятый .old сорвал обновление"
        drop_old(exe)
        assert not glob.glob(glob.escape(exe) + ".old*")
    prefs = '["Disk Cache Controls"]\n\t"Enabled 2" = "1"\n\t"Folder 7" = "D:\\Кэш"\n\t"Max Size 3" = "94"\n\n["Other"]\n\t"Folder 1" = "C:\\no"\n'
    assert ae_prefs_folders(prefs) == ["D:\\Кэш"], ae_prefs_folders(prefs)
    hexed = '["Disk Cache Controls"]\n\t"Folder 9" = "E:\\"D09AD18D"\\a"\\\n\t\t"bc"\n\t"Max Size 3" = "94"\n'
    assert ae_prefs_folders(hexed) == ["E:\\Кэ\\abc"], ae_prefs_folders(hexed)
    assert ae_prefs_folders('["Disk Cache Controls"]\n\t"Enabled 2" = "0"\n') == []
    pats = cache_patterns(["D:\\Работа", "D:\\Работа\\", "E:\\X\\Media Cache Files", None, "F:\\"])
    assert "D:\\Работа\\Media Cache" in pats and "E:\\X\\Media Cache Files" in pats and "F:\\Peak Files" in pats
    assert len(pats) == 9 and "D:\\Работа" not in pats, pats
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "Media Cache Files"))
        Path(tmp, "Media Cache Files", "a.cfa").write_bytes(b"x" * 7)
        os.utime(os.path.join(tmp, "Media Cache Files", "a.cfa"), (time.time() - 60,) * 2)  # time.time() грубее файловых часов
        Path(tmp, "project.aep").write_bytes(b"x" * 100)
        cat = ("ae", cache_patterns([tmp]), 0, False)
        assert scan(cat) == 7 and clean(cat) == 7
        assert os.path.exists(os.path.join(tmp, "project.aep")), "очистка кэша удалила файл пользователя"
    with tempfile.TemporaryDirectory() as tmp:
        lnk = os.path.join(tmp, "Яйцечист.lnk")
        exe = os.path.join(tmp, "Яйцечист", "Yaytsechist.exe")
        os.makedirs(os.path.dirname(exe))
        shutil.copy(r"C:\Windows\notepad.exe", exe)
        make_shortcut(lnk, exe)
        code, out = ps(f"$a=New-Object -ComObject Shell.Application;$a.NameSpace('{tmp}').ParseName('Яйцечист.lnk').GetLink.Path -eq '{exe}'")
        assert "True" in out, "ярлык с русским путём вышел пустым"
        make_shortcut(lnk, exe)  # второй раз ничего не трогает
        assert sorted(os.listdir(tmp)) == ["Яйцечист", "Яйцечист.lnk"], os.listdir(tmp)
    old = migrate_cats([True] * 8 + [False])
    assert old["Корзина"] and old["Кэш After Effects"] is False and "Предыдущая версия Windows" not in old
    assert migrate_cats({"Корзина": False}) == {"Корзина": False} and scan(CATEGORIES[-1]) == -1
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "Windows.old")
        os.makedirs(os.path.join(d, "sub"))
        Path(d, "sub", "a.dll").write_bytes(b"x" * 90)
        os.utime(os.path.join(d, "sub", "a.dll"), (time.time() - 60,) * 2)  # time.time() грубее файловых часов
        os.chmod(os.path.join(d, "sub", "a.dll"), stat.S_IREAD)  # только чтение, как многое в Windows.old
        Path(tmp, "keep.txt").write_text("x")
        assert clean(("w", [d], 0, False, "", clean_winold)) == 90 and not os.path.exists(d) and os.path.exists(os.path.join(tmp, "keep.txt"))
    app = {"id": r"HKCU\Software\нет-такого-ключа", "name": "Foo Bar 1.2.3 (x64)", "publisher": "Acme Inc.", "location": "", "icon": "", "cmd": ""}
    assert app_names(app) == ({"foobar"}, "acme"), app_names(app)
    guid_ = "{12345678-1234-1234-1234-123456789012}"
    assert uninstall_cmd("MsiExec.exe /I" + guid_) == "MsiExec.exe /X" + guid_ and exe_of('"C:\\a b\\u.exe" /S') == "C:\\a b\\u.exe"
    assert exe_of("C:\\a b\\unins000.exe /S") == "C:\\a b\\unins000.exe"
    with tempfile.TemporaryDirectory() as root:
        for d in ("Foo Bar", r"Acme\FooBar", r"Acme\Other\x", "Foo Barn", r"Games\Foo Bar"):
            os.makedirs(os.path.join(root, d))
        Path(root, "Foo Bar.lnk").write_text("x")
        Path(root, "Games", "Foo Bar", "unins000.exe").write_text("x")
        other = {**app, "id": r"HKCU\Software\нет-other", "name": "Other", "location": os.path.join(root, "Acme", "Other")}
        shared = {**app, "id": r"HKCU\Software\нет-shared", "location": os.path.join(root, "Games"), "cmd": os.path.join(root, "Games", "Foo Bar", "unins000.exe")}
        APPS.clear()
        APPS.update((x["id"], x) for x in (app, other, shared))
        found = {i["path"] for i in leftovers(app, roots=[root], soft=[])}
        assert found == {os.path.join(root, p) for p in ("Foo Bar", r"Acme\FooBar", "Foo Bar.lnk")}, found
        assert app_home(shared) == "" and app_home(other) == other["location"], "общую папку Games приняли за папку программы"
        assert not any(i["path"].endswith("Games") for i in leftovers(shared, roots=[root], soft=[])), "предложено удалить общую папку"
        assert find_app(os.path.join(root, "Acme", "Other", "x", "run.exe")) == other["id"] and find_app(r"C:\Foo Bar.exe") == app["id"]
        # Ample Sound: папка с удалителем названа по издателю, в ней и в AppData\Ample Sound живут и другие его плагины
        for d in (r"Ample Sound", r"Plugins\Ample Sound"):
            os.makedirs(os.path.join(root, d))
        Path(root, "Plugins", "Ample Sound", "unins.exe").write_text("x")
        bass = {**app, "id": r"HKCU\Software\нет-bass", "name": "Ample Bass J", "publisher": "Ample Sound Technology Co., Ltd.",
                "location": os.path.join(root, "Plugins", "Ample Sound"), "cmd": os.path.join(root, "Plugins", "Ample Sound", "unins.exe")}
        APPS[bass["id"]] = bass
        assert app_home(bass) == "" and not leftovers(bass, roots=[root], soft=[]), "предложена общая папка издателя"
        APPS.clear()
    test_key = r"HKCU\Software\YaytsechistSelftest"  # подмена кнопки «Удалить» и возврат как было — на своём ключе
    t_app = {"id": test_key}
    reg_set("HKCU", test_key[5:], "UninstallString", '"C:\\x\\unins000.exe" /S')
    try:
        hook(t_app)
        assert is_hook(reg_get("HKCU", test_key[5:], "UninstallString")) and reg_get("HKCU", test_key[5:], HOOK_VALUE) == '"C:\\x\\unins000.exe" /S'
        hook(t_app)  # повторно — копия не затирается нашей же строкой
        reg_set("HKCU", test_key[5:], "UninstallString", '"C:\\x\\new.exe"')  # программа обновилась
        hook(t_app)
        assert reg_get("HKCU", test_key[5:], HOOK_VALUE) == '"C:\\x\\new.exe"', "после обновления программы сохранилась старая команда"
        unhook(t_app)
        assert reg_get("HKCU", test_key[5:], "UninstallString") == '"C:\\x\\new.exe"' and reg_get("HKCU", test_key[5:], HOOK_VALUE) is None
        reg_set("HKCU", test_key[5:], "WindowsInstaller", 1)  # MSI: флаг снимается на время подмены и возвращается
        hook(t_app)
        assert reg_get("HKCU", test_key[5:], "WindowsInstaller") == 0 and reg_get("HKCU", test_key[5:], MSI_VALUE) == 1
        unhook(t_app)
        assert reg_get("HKCU", test_key[5:], "WindowsInstaller") == 1 and reg_get("HKCU", test_key[5:], MSI_VALUE) is None
        if not FROZEN:  # «удалитель» — тот же python, проверяет, что аргументы установщика дошли как есть
            reg_set("HKCU", test_key[5:], HOOK_VALUE, f'"{EXE}" -c "import sys; sys.exit(7 if sys.argv[1:] == [\'/S\', \'_?=D:/a\', \'b\'] else 1)"')
            assert passthrough(test_key, ["/S", "_?=D:/a", "b"]) == 7, "аргументы установщика не дошли до настоящего удалителя"
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_key[5:])
    with tempfile.TemporaryDirectory() as root:  # последний запуск: путь из UserAssist, ярлык, имя exe из Prefetch
        for d in ("Foo", "Bar", "Baz"):
            os.makedirs(os.path.join(root, d))
            Path(root, d, "Update.exe").write_text("x")
        mk = lambda n, **k: {"id": n, "name": n, "publisher": "", "location": os.path.join(root, n), "icon": os.path.join(root, n, n + ".exe"), "cmd": "", **k}
        apps = [mk("Foo"), mk("Bar"), mk("Baz")]
        runs = ({os.path.normcase(os.path.join(root, "Foo", "sub", "foo.exe")): 100.0}, {"bar": 200.0}, {"baz.exe": 300.0, "update.exe": 999.0})
        last_used(apps, runs)
        assert [a["used"] for a in apps] == [100, 200, 300], [a["used"] for a in apps]
        assert launches(os.path.join(root, "нет"))[2] == {}
    with tempfile.TemporaryDirectory() as root:  # Adobe: удаляем только папки своей версии и версий, которых уже нет
        for d in (r"After Effects\26.0", r"After Effects\25.6", r"After Effects\Logs", "Adobe Photoshop 2025", "Adobe Photoshop 2026", "Common"):
            os.makedirs(os.path.join(root, d))
        ae = {"id": r"HKCU\Software\нет-ae", "name": "Adobe After Effects 2026", "publisher": "Adobe Inc.", "version": "26.2.1",
              "location": "", "icon": "", "cmd": ""}
        ps26 = {**ae, "id": r"HKCU\Software\нет-ps", "name": "Adobe Photoshop 2026", "version": "27.8"}
        APPS.update((x["id"], x) for x in (ae, ps26))
        assert adobe_family(ae) == "aftereffects" and adobe_family({**ae, "publisher": "Acme"}) == ""
        assert {i["path"] for i in adobe_leftovers([root])} == {os.path.join(root, p) for p in (r"After Effects\25.6", "Adobe Photoshop 2025")}
        assert {i["path"] for i in leftovers(ae, roots=[], soft=[], adobe_roots=[root])} == {os.path.join(root, r"After Effects\26.0")}
        APPS.clear()
    mv_selftest()
    assert human(1536) == "2 КБ" and human(5 * 1024 ** 3) == "5.0 ГБ"
    bcd = "identifier              {current}\nuseplatformtick         Yes\ndisabledynamictick      Да\nnx  OptIn\n"
    assert parse_bcd(bcd) == {"useplatformtick": "yes", "disabledynamictick": "yes"}, parse_bcd(bcd)
    assert all(len(t) == 3 for t in POWER_TWEAKS) and all(h in HIVES for h, *_ in REG_TWEAKS)
    assert plan_name() not in ("—", "") and "?" not in plan_name(), plan_name()
    assert 0.4 < set_timer(True) <= 1.0 and query_timer() <= 1.0, "таймер не встал"
    set_timer(False)
    m = mem()
    assert 0 < m["load"] <= 100 and 0 < m["virt"] <= 100 and m["total"] > 0, m
    assert clean_ram(RAM_DEFAULT) >= 0  # без админа Windows отклонит вызовы — проверяем, что не падает
    print("selftest OK", m)


if __name__ == "__main__":
    # из меню Проводника (--uninstall путь) или кнопкой «Удалить» в «Параметрах» (--uninstall-key ключ):
    # запомнить, что удалять, а дальше обычный запуск без лишних аргументов
    if flag := next((f for f in ("--uninstall", "--uninstall-key") if f in sys.argv), None):
        i = sys.argv.index(flag)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        arg = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
        if flag == "--uninstall-key" and sys.argv[i + 2:]:  # мы дописываем только ключ; всё, что после, — от установщика
            sys.exit(passthrough(arg, sys.argv[i + 2:]))
        UNINSTALL_REQ.write_text(("key:" if flag == "--uninstall-key" else "") + arg, "utf-8")
        del sys.argv[i:i + 2]
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: окно само выйдет вперёд
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        if k.OpenMutexW(0x100000, False, "GameBoostWindow") or ctypes.get_last_error() == 5:
            sys.exit()  # окно уже открыто и через секунду само подхватит путь — без второго запроса прав
    if "--selftest" in sys.argv:
        selftest()
    elif "--scan" in sys.argv:
        for cat in CATEGORIES:
            print(f"{human(scan(cat)):>10}  {cat[0]}")
    elif "--agent" in sys.argv:
        agent()
    elif "--uicheck" in sys.argv:
        gui(check=True)
    elif "--update" in sys.argv:  # обновиться без окна и перезапуска; код 0 — файл заменён
        info = latest_release()
        if ver(info["version"]) <= ver(VERSION):
            sys.exit(2)
        update_apply(info, restart=False)
    elif not {"--window", "--updated"} & set(sys.argv) and agent_alive():
        wake_agent()
    elif not ctypes.windll.shell32.IsUserAnAdmin():
        ctypes.windll.shell32.ShellExecuteW(None, "runas", EXE, SCRIPT + " ".join(sys.argv[1:]), None, 1)  # флаги вроде --window не теряются
    else:
        gui()
