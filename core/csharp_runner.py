import os
import sys
import re
import shlex
import shutil
import hashlib
import asyncio
import tempfile

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _build_dotnet_env():
    """Builds environment dict with cross-platform PATH including dotnet and dotnet-tools."""
    env = os.environ.copy()
    extra_paths = [
        os.path.join(os.path.expanduser("~"), ".dotnet", "tools"),
        os.path.join(os.path.expanduser("~"), ".dotnet"),
    ]
    if os.name == "nt":
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        extra_paths.append(os.path.join(prog_files, "dotnet"))
        extra_paths.append(os.path.join(prog_files_x86, "dotnet"))

    current_path = env.get("PATH", "")
    path_parts = current_path.split(os.pathsep) if current_path else []
    for p in extra_paths:
        if p and os.path.isdir(p) and p not in path_parts:
            path_parts.append(p)
    env["PATH"] = os.pathsep.join(path_parts)
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["DOTNET_NOLOGO"] = "1"
    env["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"
    if "XDG_RUNTIME_DIR" in env and not os.path.isdir(env["XDG_RUNTIME_DIR"]):
        env["XDG_RUNTIME_DIR"] = tempfile.gettempdir()
    return env


def _find_windows_csc():
    """Finds built-in Windows .NET Framework csc.exe compiler (pre-installed on Windows 10/11)."""
    if os.name != "nt":
        return None
    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates = [
        os.path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe"),
        os.path.join(windir, "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("csc") or shutil.which("csc.exe")


def _wrap_top_level_csharp(raw_code):
    """
    Converts top-level C# script statements (like .csx snippets) into a standard compilable
    C# program with Main(string[] args) if no class/Main definition is present.
    """
    if re.search(r"\bclass\s+\w+", raw_code) and re.search(r"\bMain\s*\(", raw_code):
        return raw_code

    default_usings = {
        "using System;",
        "using System.IO;",
        "using System.Collections.Generic;",
        "using System.Linq;",
        "using System.Text;",
        "using System.Threading;",
        "using System.Threading.Tasks;",
    }
    user_usings = []
    body_lines = []

    for line in raw_code.splitlines():
        stripped = line.strip()
        if stripped.startswith("#r ") or stripped.startswith("#load "):
            continue
        if re.match(r"^using\s+[A-Za-z0-9_.]+\s*;$", stripped):
            if stripped not in default_usings and stripped not in user_usings:
                user_usings.append(stripped)
        else:
            body_lines.append(line)

    all_usings = sorted(default_usings) + user_usings
    usings_block = "\n".join(all_usings)
    indented_body = "\n".join("        " + l for l in body_lines)

    wrapped = f"""{usings_block}

public class OpenStreamBotDynamicScript
{{
    public static void Main(string[] args)
    {{
{indented_body}
    }}
}}
"""
    return wrapped


class CSharpRunner:
    """
    Cross-platform C# execution engine for OpenStreamBot.
    Supports:
    - Windows built-in csc.exe compilation with binary caching (.csharp_cache/)
    - .NET SDK (dotnet build / exec) compilation with binary caching
    - dotnet-script fallback for .csx files
    - .csproj projects and pre-compiled binaries
    """

    def __init__(self, base_dir="."):
        self.base_dir = os.path.abspath(base_dir)
        self.cache_dir = os.path.join(self.base_dir, ".csharp_cache")
        self._detected_tfm = None

    async def _run_proc(self, cmd, env):
        kwargs = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "env": env,
            "cwd": self.base_dir,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)
        stdout, stderr = await proc.communicate()
        return proc.returncode, stdout, stderr

    async def _detect_dotnet_tfm(self, env):
        if self._detected_tfm:
            return self._detected_tfm
        try:
            rc, out, _ = await self._run_proc(["dotnet", "--list-runtimes"], env)
            if rc == 0 and out:
                text = out.decode(errors="ignore")
                versions = re.findall(r"Microsoft\.NETCore\.App\s+(\d+)\.(\d+)", text)
                if versions:
                    major = max(int(v[0]) for v in versions)
                    self._detected_tfm = f"net{major}.0"
                    return self._detected_tfm
        except Exception:
            pass
        self._detected_tfm = "net8.0"
        return self._detected_tfm

    def _parse_args(self, args_str):
        if not args_str or not args_str.strip():
            return []
        try:
            return shlex.split(args_str, posix=(os.name != "nt"))
        except Exception:
            return [a for a in args_str.split(" ") if a]

    async def _compile_and_run_cached(self, raw_code, args_list, env):
        """
        Compiles raw_code once into .csharp_cache and executes the cached binary.
        Tries Windows csc.exe first on Windows, then dotnet build, then dotnet-script.
        """
        os.makedirs(self.cache_dir, exist_ok=True)
        wrapped_cs = _wrap_top_level_csharp(raw_code)
        code_hash = hashlib.sha256(wrapped_cs.encode("utf-8")).hexdigest()[:16]

        # 1. Windows Native csc.exe (Zero external dependencies on Windows 10/11)
        csc_path = _find_windows_csc()
        if csc_path:
            exe_path = os.path.join(self.cache_dir, f"script_{code_hash}.exe")
            cs_path = os.path.join(self.cache_dir, f"script_{code_hash}.cs")
            if not os.path.isfile(exe_path):
                with open(cs_path, "w", encoding="utf-8") as f:
                    f.write(wrapped_cs)
                compile_cmd = [csc_path, "/nologo", "/optimize+", f"/out:{exe_path}", cs_path]
                rc, c_out, c_err = await self._run_proc(compile_cmd, env)
                if rc != 0 or not os.path.isfile(exe_path):
                    err_msg = (c_out.decode(errors="ignore") + "\n" + c_err.decode(errors="ignore")).strip()
                    print(f"[C# csc.exe Notice] Compilation fallback (trying dotnet if available): {err_msg}")
            if os.path.isfile(exe_path):
                return await self._run_proc([exe_path] + args_list, env)

        # 2. .NET SDK (dotnet build -> cached .dll)
        dotnet_bin = shutil.which("dotnet", path=env.get("PATH"))
        if dotnet_bin:
            proj_dir = os.path.join(self.cache_dir, f"dotnet_{code_hash}")
            out_dir = os.path.join(proj_dir, "bin")
            dll_path = os.path.join(out_dir, f"script_{code_hash}.dll")
            if not os.path.isfile(dll_path):
                os.makedirs(proj_dir, exist_ok=True)
                tfm = await self._detect_dotnet_tfm(env)
                csproj_content = f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{tfm}</TargetFramework>
    <AssemblyName>script_{code_hash}</AssemblyName>
    <ImplicitUsings>disable</ImplicitUsings>
    <Nullable>disable</Nullable>
  </PropertyGroup>
</Project>
"""
                with open(os.path.join(proj_dir, f"script_{code_hash}.csproj"), "w", encoding="utf-8") as f:
                    f.write(csproj_content)
                with open(os.path.join(proj_dir, "Program.cs"), "w", encoding="utf-8") as f:
                    f.write(wrapped_cs)
                build_cmd = [
                    dotnet_bin, "build",
                    os.path.join(proj_dir, f"script_{code_hash}.csproj"),
                    "-c", "Release",
                    "-o", out_dir,
                    "--nologo", "-v", "q"
                ]
                rc, b_out, b_err = await self._run_proc(build_cmd, env)
                if rc != 0 or not os.path.isfile(dll_path):
                    err_msg = (b_out.decode(errors="ignore") + "\n" + b_err.decode(errors="ignore")).strip()
                    print(f"[C# dotnet build Notice] {err_msg}")
            if os.path.isfile(dll_path):
                return await self._run_proc([dotnet_bin, dll_path] + args_list, env)

            # 3. Fallback to dotnet-script if installed
            fd, tmp_csx = tempfile.mkstemp(suffix=".csx", text=True)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(raw_code)
                cmd = [dotnet_bin, "script", tmp_csx]
                if args_list:
                    cmd.append("--")
                    cmd.extend(args_list)
                return await self._run_proc(cmd, env)
            finally:
                if os.path.exists(tmp_csx):
                    try:
                        os.remove(tmp_csx)
                    except Exception:
                        pass

        raise FileNotFoundError("Weder Windows csc.exe noch das .NET SDK (dotnet) wurde auf dem System gefunden.")

    async def execute(self, config, ctx, replace_vars_fn, variable_manager=None):
        """
        Executes a C# sub-action config and processes SetVar / SetGlobalVar / SetSessionVar / SetUserVar output.
        """
        path = replace_vars_fn(config.get("path", ""), ctx)
        code = replace_vars_fn(config.get("code", ""), ctx)
        mode = config.get("csharp_mode", "File")
        args_str = replace_vars_fn(config.get("args", ""), ctx)
        args_list = self._parse_args(args_str)

        env = _build_dotnet_env()
        # Pass context and global variables as OSB_VAR_<NAME> environment variables
        if isinstance(ctx, dict):
            for k, v in ctx.items():
                if not str(k).startswith("_"):
                    env_key = "OSB_VAR_" + re.sub(r"[^A-Za-z0-9_]", "_", str(k)).upper()
                    env[env_key] = str(v)

        try:
            if mode == "Code" and code.strip():
                print("[ActionEngine] Executing inline C# script (cached compiler runner)...")
                rc, stdout, stderr = await self._compile_and_run_cached(code, args_list, env)
            else:
                if not path:
                    print("[ActionEngine] C# Error: Empty script path.")
                    return
                resolved_path = path if os.path.isabs(path) else os.path.join(self.base_dir, path)
                if not os.path.exists(resolved_path):
                    print(f"[ActionEngine] C# Error: Path not found: {resolved_path}")
                    return

                if resolved_path.lower().endswith((".csx", ".cs")):
                    with open(resolved_path, "r", encoding="utf-8") as f:
                        file_code = f.read()
                    print(f"[ActionEngine] Executing C# script file: {resolved_path}")
                    rc, stdout, stderr = await self._compile_and_run_cached(file_code, args_list, env)
                elif resolved_path.lower().endswith(".csproj"):
                    dotnet_bin = shutil.which("dotnet", path=env.get("PATH")) or "dotnet"
                    cmd = [dotnet_bin, "run", "--project", resolved_path]
                    if args_list:
                        cmd.append("--")
                        cmd.extend(args_list)
                    print(f"[ActionEngine] Executing C# project: {' '.join(cmd)}")
                    rc, stdout, stderr = await self._run_proc(cmd, env)
                elif resolved_path.lower().endswith(".dll"):
                    dotnet_bin = shutil.which("dotnet", path=env.get("PATH")) or "dotnet"
                    cmd = [dotnet_bin, resolved_path] + args_list
                    print(f"[ActionEngine] Executing C# DLL: {' '.join(cmd)}")
                    rc, stdout, stderr = await self._run_proc(cmd, env)
                else:
                    cmd = [resolved_path] + args_list
                    print(f"[ActionEngine] Executing C# binary: {' '.join(cmd)}")
                    rc, stdout, stderr = await self._run_proc(cmd, env)

            if stdout:
                decoded = stdout.decode(errors="replace").strip()
                if decoded:
                    print(f"[C# Output] {decoded}")
                    for line in decoded.splitlines():
                        line_str = line.strip()
                        if line_str.startswith(("SetVar:", "SetGlobalVar:", "SetSessionVar:", "SetUserVar:")):
                            try:
                                prefix, rest = line_str.split(":", 1)
                                parts = rest.split("=", 1)
                                if len(parts) == 2:
                                    key = parts[0].strip()
                                    val = parts[1].strip()
                                    ctx[key] = val
                                    if variable_manager:
                                        if prefix == "SetGlobalVar":
                                            variable_manager.set_var(key, val, scope="global", persisted=True)
                                        elif prefix == "SetSessionVar":
                                            variable_manager.set_var(key, val, scope="global", persisted=False)
                                        elif prefix == "SetUserVar":
                                            u_name = ctx.get("user", "default_user")
                                            if ":" in key:
                                                u_name, key = key.split(":", 1)
                                            variable_manager.set_var(key.strip(), val, scope="user", user=u_name.strip(), persisted=True)
                                        elif prefix == "SetVar":
                                            # Sync with VariableManager if counter_<key>.txt exists or variable is already tracked
                                            cfile = os.path.join(self.base_dir, f"counter_{key}.txt")
                                            if os.path.isfile(cfile) or key in variable_manager.persisted_global:
                                                variable_manager.set_var(key, val, scope="global", persisted=True)
                                    print(f"[ActionEngine] Captured Variable ({prefix}): {key}={val}")
                            except Exception as pe:
                                print(f"[ActionEngine] Variable Parse Error: {pe}")

            if stderr:
                err_txt = stderr.decode(errors="replace").strip()
                if err_txt:
                    print(f"[C# Error] {err_txt}")

        except FileNotFoundError as fnf:
            print(f"[ActionEngine] C# Error: {fnf}")
        except Exception as e:
            print(f"[ActionEngine] C# Execution Failed: {e}")
