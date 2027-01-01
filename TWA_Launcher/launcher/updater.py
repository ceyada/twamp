"""
GitHub Releases Auto-Updater for Total War: Arena Open Launcher (`launcher/updater.py`)

Checks `https://api.github.com/repos/ceyada/twamp/releases/latest`, verifies semver,
downloads `TWA_Launcher.exe` safely with size & PE header validation, and performs
a clean atomic self-swap + relaunch on Windows (PyInstaller `--onefile` safe,
handles parent bootloader lock, strips `_PYI_*`/`_MEI*`/`TCL_LIBRARY` env vars,
and automatically requests UAC elevation if installed in a protected folder like
`Program Files`).
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Callable

APP_VERSION = "1.7.5"
DEFAULT_GITHUB_REPO = "ceyada/twamp"

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?")

_STRIP_ENV_PREFIXES = ("_PYI_", "_MEI")
_STRIP_ENV_EXACT = {"TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH"}


def parse_semver(tag: str | None) -> tuple[int, int, int]:
    m = _SEMVER_RE.search(str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(latest_tag: str | None, current_ver: str = APP_VERSION) -> bool:
    return parse_semver(latest_tag) > parse_semver(current_ver)


def clean_relaunch_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Returns an environment dict stripped of PyInstaller `--onefile` internal variables
    (`_PYI_*`, `_MEI*`, `TCL_LIBRARY`, `TK_LIBRARY`, `PYTHONHOME`, `PYTHONPATH`) and
    any `sys._MEIPASS` entries in `PATH`, so a newly spawned PyInstaller `.exe` boots
    with its own fresh extraction directory instead of inheriting a deleted `_MEIxxxx`!
    """
    src = dict(os.environ if base_env is None else base_env)
    cleaned: dict[str, str] = {}
    meipass = getattr(sys, "_MEIPASS", None)
    mei_norm = os.path.normcase(os.path.abspath(meipass)) if meipass else ""

    for k, v in src.items():
        ku = k.upper()
        if any(ku.startswith(p) for p in _STRIP_ENV_PREFIXES) or ku in _STRIP_ENV_EXACT:
            continue
        if ku == "PATH" and mei_norm:
            parts = [
                p for p in v.split(os.pathsep)
                if p and not os.path.normcase(os.path.abspath(p)).startswith(mei_norm)
            ]
            cleaned[k] = os.pathsep.join(parts)
        else:
            cleaned[k] = v
    return cleaned


def cleanup_old_update_artifacts(exe_path: str | None = None) -> int:
    """
    Silently removes leftover `.old`, `.new`, `.swap.bat`, `.swap.ps1` files next to
    `TWA_Launcher.exe` (and stale swap helper scripts in `%TEMP%`) on startup.
    """
    removed = 0
    target = exe_path
    if not target and getattr(sys, "frozen", False):
        target = os.path.abspath(sys.executable)
    if target:
        for suffix in (".old", ".new", ".swap.bat", ".swap.ps1"):
            cand = target + suffix
            if os.path.isfile(cand):
                try:
                    os.remove(cand)
                    removed += 1
                except OSError:
                    pass
    try:
        tmp = tempfile.gettempdir()
        now = time.time()
        for fname in os.listdir(tmp):
            low = fname.lower()
            if (low.startswith("twa_swap_") and (low.endswith(".ps1") or low.endswith(".bat"))) or (
                low.startswith("twa_launcher_update_") and low.endswith(".exe")
            ):
                full = os.path.join(tmp, fname)
                try:
                    if os.path.isfile(full) and (now - os.path.getmtime(full)) > 300:
                        os.remove(full)
                        removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def _is_windows_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _dir_needs_uac(target_exe: str) -> bool:
    """
    Returns True if updating `target_exe` requires Administrator (UAC) privileges,
    e.g., when installed inside `C:\\Program Files` or another write-protected folder.
    """
    if sys.platform != "win32":
        return False
    if _is_windows_admin():
        return False
    app_dir = os.path.dirname(os.path.abspath(target_exe))
    probe = os.path.join(app_dir, f".twa_upd_probe_{os.getpid()}")
    try:
        with open(probe, "wb") as pf:
            pf.write(b"ok")
        os.remove(probe)
        return False
    except OSError:
        return True


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _find_powershell_exe() -> str | None:
    if sys.platform != "win32":
        return None
    sys_root = os.environ.get("SystemRoot") or r"C:\Windows"
    cand = os.path.join(sys_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(cand):
        return cand
    return shutil.which("powershell.exe") or shutil.which("pwsh.exe")


def _build_ps_swap_script(
    staged_exe: str,
    target_exe: str,
    child_pid: int,
    parent_pid: int,
) -> str:
    app_dir = os.path.dirname(os.path.abspath(target_exe))
    return (
        "$ErrorActionPreference = 'Stop'\r\n"
        f"$src = {_ps_quote(staged_exe)}\r\n"
        f"$dst = {_ps_quote(target_exe)}\r\n"
        "$old = $dst + '.old'\r\n"
        f"$appDir = {_ps_quote(app_dir)}\r\n"
        f"$childPid = {int(child_pid)}\r\n"
        f"$parentPid = {int(parent_pid)}\r\n"
        "$logFile = Join-Path $env:TEMP 'twa_launcher_update.log'\r\n"
        "\r\n"
        "function Write-Log([string]$msg) {\r\n"
        "  try {\r\n"
        "    $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')\r\n"
        "    Add-Content -LiteralPath $logFile -Value \"[$ts] $msg\" -Encoding UTF8\r\n"
        "  } catch {}\r\n"
        "}\r\n"
        "\r\n"
        "# Strip any PyInstaller / Tcl / Tk env vars before relaunching the updated binary\r\n"
        "foreach ($k in @([System.Environment]::GetEnvironmentVariables().Keys)) {\r\n"
        "  if ($k -match '^(?i)(_PYI_|_MEI|TCL_LIBRARY|TK_LIBRARY|PYTHONHOME|PYTHONPATH)') {\r\n"
        "    Remove-Item -Path ('Env:' + $k) -ErrorAction SilentlyContinue\r\n"
        "  }\r\n"
        "}\r\n"
        "\r\n"
        "Write-Log \"Swap started: src=$src dst=$dst child=$childPid parent=$parentPid\"\r\n"
        "\r\n"
        "# Wait for BOTH child Python process (P2) AND PyInstaller parent bootloader (P1, only if same exe)\r\n"
        "$waitPids = New-Object System.Collections.Generic.List[int]\r\n"
        "$waitPids.Add($childPid)\r\n"
        "if ($parentPid -gt 0 -and $parentPid -ne $childPid) {\r\n"
        "  try {\r\n"
        "    $pp = Get-Process -Id $parentPid -ErrorAction SilentlyContinue\r\n"
        "    if ($pp -and $pp.Path -and ($pp.Path.ToLowerInvariant() -eq $dst.ToLowerInvariant())) {\r\n"
        "      $waitPids.Add($parentPid)\r\n"
        "    }\r\n"
        "  } catch {}\r\n"
        "}\r\n"
        "for ($i = 0; $i -lt 40; $i++) {\r\n"
        "  $alive = $false\r\n"
        "  foreach ($wp in $waitPids) {\r\n"
        "    if (Get-Process -Id $wp -ErrorAction SilentlyContinue) { $alive = $true; break }\r\n"
        "  }\r\n"
        "  if (-not $alive) { break }\r\n"
        "  Start-Sleep -Milliseconds 500\r\n"
        "}\r\n"
        "Start-Sleep -Milliseconds 350\r\n"
        "\r\n"
        "try {\r\n"
        "  if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue }\r\n"
        "  if (Test-Path -LiteralPath $dst) {\r\n"
        "    $it = Get-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue\r\n"
        "    if ($it -and $it.IsReadOnly) { $it.IsReadOnly = $false }\r\n"
        "  }\r\n"
        "} catch {}\r\n"
        "\r\n"
        "# Retry loop (up to 25s): rename running/locked dst -> .old first, then place src -> dst\r\n"
        "$swapped = $false\r\n"
        "$lastErr = ''\r\n"
        "for ($attempt = 1; $attempt -le 50; $attempt++) {\r\n"
        "  try {\r\n"
        "    if (Test-Path -LiteralPath $dst) {\r\n"
        "      try {\r\n"
        "        if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue }\r\n"
        "        Move-Item -LiteralPath $dst -Destination $old -Force\r\n"
        "      } catch {}\r\n"
        "    }\r\n"
        "    Move-Item -LiteralPath $src -Destination $dst -Force\r\n"
        "    $swapped = $true\r\n"
        "    break\r\n"
        "  } catch {\r\n"
        "    $lastErr = $_.Exception.Message\r\n"
        "    try {\r\n"
        "      Copy-Item -LiteralPath $src -Destination $dst -Force\r\n"
        "      Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue\r\n"
        "      $swapped = $true\r\n"
        "      break\r\n"
        "    } catch {\r\n"
        "      $lastErr = $_.Exception.Message\r\n"
        "    }\r\n"
        "    Start-Sleep -Milliseconds 500\r\n"
        "  }\r\n"
        "}\r\n"
        "\r\n"
        "if ($swapped) {\r\n"
        "  Write-Log \"Swap succeeded on attempt $attempt\"\r\n"
        "  for ($j = 0; $j -lt 6; $j++) {\r\n"
        "    if (-not (Test-Path -LiteralPath $old)) { break }\r\n"
        "    Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue\r\n"
        "    Start-Sleep -Milliseconds 300\r\n"
        "  }\r\n"
        "  try {\r\n"
        "    Start-Process -FilePath $dst -WorkingDirectory $appDir -WindowStyle Normal\r\n"
        "    Write-Log \"Relaunched $dst\"\r\n"
        "  } catch {\r\n"
        "    Write-Log \"Relaunch error: $($_.Exception.Message)\"\r\n"
        "  }\r\n"
        "} else {\r\n"
        "  Write-Log \"Swap FAILED after retries: $lastErr\"\r\n"
        "  if ((-not (Test-Path -LiteralPath $dst)) -and (Test-Path -LiteralPath $old)) {\r\n"
        "    try { Move-Item -LiteralPath $old -Destination $dst -Force } catch {}\r\n"
        "  }\r\n"
        "}\r\n"
        "\r\n"
        "try { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue } catch {}\r\n"
    )


def _spawn_windows_swap_helper(staged_exe: str, target_exe: str, needs_elevation: bool) -> None:
    """
    Spawns an independent background helper script in `%TEMP%` that waits for both the
    Python child (`P2`) and PyInstaller parent bootloader (`P1`) to exit, atomically swaps
    `staged_exe` -> `target_exe` with retry + `.old` rename fallback, and relaunches
    `target_exe` with a clean environment (never combining `CREATE_NO_WINDOW` with
    `DETACHED_PROCESS`, which breaks `CreateProcessW`!).
    """
    child_pid = os.getpid()
    parent_pid = os.getppid()
    app_dir = os.path.dirname(os.path.abspath(target_exe))
    tmp_dir = tempfile.gettempdir()
    clean_env = clean_relaunch_env()
    ps_exe = _find_powershell_exe()

    if ps_exe:
        script_path = os.path.join(tmp_dir, f"twa_swap_{child_pid}_{int(time.time())}.ps1")
        body = _build_ps_swap_script(staged_exe, target_exe, child_pid, parent_pid)
        # UTF-8 with BOM ensures Windows PowerShell 5.1 parses Unicode / Cyrillic / Spanish paths cleanly!
        with open(script_path, "w", encoding="utf-8-sig", newline="") as sf:
            sf.write(body)

        ps_args = [
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            script_path,
        ]
        if needs_elevation:
            param_str = (
                f'-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{script_path}"'
            )
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", ps_exe, param_str, tmp_dir, 0)
            if int(rc) <= 32:
                for p in (script_path, staged_exe):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                raise PermissionError(
                    "Administrator permission (UAC) is required to replace TWA_Launcher.exe in this folder."
                )
            return

        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        subprocess.Popen(
            [ps_exe, *ps_args],
            cwd=tmp_dir,
            env=clean_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
        return

    # Fallback: cmd.exe `.bat` helper with retry loop (NO DETACHED_PROCESS combined with CREATE_NO_WINDOW!)
    bat_path = os.path.join(tmp_dir, f"twa_swap_{child_pid}_{int(time.time())}.bat")
    old_exe = target_exe + ".old"
    bat_body = (
        "@echo off\r\n"
        "chcp 65001 >NUL\r\n"
        "setlocal EnableDelayedExpansion\r\n"
        f"set \"SRC={staged_exe}\"\r\n"
        f"set \"DST={target_exe}\"\r\n"
        f"set \"OLD={old_exe}\"\r\n"
        f"set \"DIR={app_dir}\"\r\n"
        "for /L %%i in (1,1,50) do (\r\n"
        "  ping -n 2 127.0.0.1 >NUL\r\n"
        "  if exist \"%OLD%\" del /F /Q \"%OLD%\" >NUL 2>&1\r\n"
        "  if exist \"%DST%\" move /Y \"%DST%\" \"%OLD%\" >NUL 2>&1\r\n"
        "  move /Y \"%SRC%\" \"%DST%\" >NUL 2>&1\r\n"
        "  if not errorlevel 1 if exist \"%DST%\" goto relaunch\r\n"
        "  copy /Y \"%SRC%\" \"%DST%\" >NUL 2>&1\r\n"
        "  if not errorlevel 1 if exist \"%DST%\" (\r\n"
        "    del /F /Q \"%SRC%\" >NUL 2>&1\r\n"
        "    goto relaunch\r\n"
        "  )\r\n"
        ")\r\n"
        "if not exist \"%DST%\" if exist \"%OLD%\" move /Y \"%OLD%\" \"%DST%\" >NUL 2>&1\r\n"
        "goto cleanup\r\n"
        ":relaunch\r\n"
        "del /F /Q \"%OLD%\" >NUL 2>&1\r\n"
        "start \"\" /D \"%DIR%\" \"%DST%\"\r\n"
        ":cleanup\r\n"
        "del /F /Q \"%~f0\" >NUL 2>&1\r\n"
    )
    with open(bat_path, "w", encoding="utf-8", newline="") as bf:
        bf.write(bat_body)

    if needs_elevation:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/c "{bat_path}"', tmp_dir, 0)
        if int(rc) <= 32:
            for p in (bat_path, staged_exe):
                try:
                    os.remove(p)
                except OSError:
                    pass
            raise PermissionError(
                "Administrator permission (UAC) is required to replace TWA_Launcher.exe in this folder."
            )
        return

    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    )
    subprocess.Popen(
        ["cmd.exe", "/c", bat_path],
        cwd=tmp_dir,
        env=clean_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )


def check_github_release(repo: str = DEFAULT_GITHUB_REPO, timeout: float = 6.0) -> dict[str, Any]:
    clean_repo = (repo or DEFAULT_GITHUB_REPO).strip().strip("/")
    url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"TWALauncher/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as he:
        return {"ok": False, "current_version": f"v{APP_VERSION}", "update_available": False, "error": f"GitHub HTTP {he.code}"}
    except Exception as ex:
        return {"ok": False, "current_version": f"v{APP_VERSION}", "update_available": False, "error": str(ex)}

    tag = str(data.get("tag_name") or "").strip()
    assets = data.get("assets") or []
    exe_url = ""
    exe_size = 0
    for a in assets:
        if isinstance(a, dict) and str(a.get("name") or "").lower() == "twa_launcher.exe":
            exe_url = str(a.get("browser_download_url") or "")
            exe_size = int(a.get("size") or 0)
            break

    return {
        "ok": True,
        "current_version": f"v{APP_VERSION}",
        "latest_tag": tag,
        "update_available": bool(tag and is_newer_version(tag, APP_VERSION)),
        "release_name": str(data.get("name") or tag),
        "release_url": str(data.get("html_url") or f"https://github.com/{clean_repo}/releases/latest"),
        "release_notes": str(data.get("body") or "")[:2500],
        "published_at": str(data.get("published_at") or ""),
        "exe_url": exe_url,
        "exe_size": exe_size,
        "error": "",
    }


def download_and_install_launcher_update(
    exe_url: str,
    expected_size: int = 0,
    progress_cb: Callable[[int, int], None] | None = None,
) -> str:
    """
    Downloads the new `TWA_Launcher.exe`, validates PE header (`MZ`) and byte count,
    and spawns a PyInstaller-safe Windows swap+relaunch helper when running frozen (`.exe`).
    Returns `"restarting"` (caller should exit immediately) or `"saved:<path>"` (when running from `.py` source).
    """
    if not exe_url:
        raise ValueError("Missing TWA_Launcher.exe download URL in GitHub Release.")

    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        target_exe = os.path.abspath(sys.executable)
    else:
        app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target_exe = os.path.join(app_root, "TWA_Launcher.exe")

    needs_elevation = bool(frozen and sys.platform == "win32" and _dir_needs_uac(target_exe))
    if needs_elevation:
        staged_path = os.path.join(tempfile.gettempdir(), f"TWA_Launcher_update_{os.getpid()}.exe")
    else:
        staged_path = target_exe + ".new"

    req = urllib.request.Request(exe_url, headers={"User-Agent": f"TWALauncher/{APP_VERSION}"})
    written = 0
    try:
        with urllib.request.urlopen(req, timeout=120.0) as resp, open(staged_path, "wb") as out:
            total = int(resp.headers.get("Content-Length") or expected_size or 0)
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if progress_cb:
                    progress_cb(written, total)
    except Exception:
        try:
            if os.path.isfile(staged_path):
                os.remove(staged_path)
        except OSError:
            pass
        raise

    # Validate PE executable header (`MZ`) and expected byte count
    with open(staged_path, "rb") as chk:
        sig = chk.read(2)
    if sig != b"MZ" or written < 100_000:
        try:
            os.remove(staged_path)
        except OSError:
            pass
        raise RuntimeError("Downloaded file is not a valid Windows executable.")
    if expected_size > 0 and written != expected_size:
        try:
            os.remove(staged_path)
        except OSError:
            pass
        raise RuntimeError(f"Download size mismatch ({written} != {expected_size}).")

    if not frozen:
        os.replace(staged_path, target_exe)
        return f"saved:{target_exe}"

    if sys.platform != "win32":
        os.replace(staged_path, target_exe)
        return "restarting"

    _spawn_windows_swap_helper(staged_path, target_exe, needs_elevation=needs_elevation)
    return "restarting"
