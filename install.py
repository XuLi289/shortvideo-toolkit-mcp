#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-click installer for shortvideo-toolkit-mcp (Agent Skill + Stdio MCP Server).

Supports Windows / macOS / Linux and auto-installs for:
  - Antigravity (~/.gemini/config/skills + optional mcpServers registration)
  - Claude Code (~/.claude/skills + `claude mcp add` hint or JSON snippet)
  - Cursor / Windsurf / any custom Agent skills directory

Usage:
  python install.py                         # Install Skill + check environment + run MCP smoke test
  python install.py --with-matting          # Also install optional AI matting packages (rembg/cv2/onnxruntime)
  python install.py --target ~/.claude/skills
  python install.py --mcp-config ~/.gemini/antigravity/mcp_config.json
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _run_pip(packages: list[str]) -> bool:
    print(f"[INFO] Installing Python packages: {' '.join(packages)} ...")
    res = subprocess.run([sys.executable, "-m", "pip", "install", *packages], capture_output=True, text=True)
    if res.returncode == 0:
        print(f"[OK] Installed: {', '.join(packages)}")
        return True
    print(f"[WARN] pip install failed for {', '.join(packages)}:")
    print((res.stderr or res.stdout)[-400:])
    return False


def _smoke_test_mcp(mcp_script: Path) -> bool:
    reqs = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "check_environment", "arguments": {}}}),
    ]
    proc = subprocess.run(
        [sys.executable, str(mcp_script)],
        input="\n".join(reqs) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    if proc.returncode != 0:
        print("[ERROR] MCP smoke test exited with code", proc.returncode)
        print(proc.stderr)
        return False
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(lines) < 3:
        print("[ERROR] Unexpected MCP stdout:", proc.stdout[:300])
        return False
    tools_resp = json.loads(lines[1])
    tool_names = [t["name"] for t in tools_resp.get("result", {}).get("tools", [])]
    print(f"[OK] MCP JSON-RPC handshake & tools/list passed: {tool_names}")
    return len(tool_names) == 4


def _register_mcp_config(config_path: Path, mcp_script: Path) -> bool:
    config_path = config_path.expanduser().resolve()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    if config_path.is_file():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[WARN] Existing MCP config is not valid JSON ({config_path}): {exc}")
            return False
    if not isinstance(data, dict):
        data = {}
    servers = data.setdefault("mcpServers", {})
    servers["shortvideo-toolkit"] = {
        "command": sys.executable,
        "args": [str(mcp_script)],
    }
    config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Registered MCP server 'shortvideo-toolkit' in: {config_path}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="One-click installer for shortvideo-toolkit-mcp.")
    parser.add_argument(
        "--target",
        default=None,
        help="Target Agent skills root directory (default: ~/.gemini/config/skills).",
    )
    parser.add_argument(
        "--with-pillow",
        action="store_true",
        help="Auto-install Pillow for 4x4 contact sheets and AI visual clip washing.",
    )
    parser.add_argument(
        "--with-ytdlp",
        action="store_true",
        help="Auto-install yt-dlp as fallback video downloader.",
    )
    parser.add_argument(
        "--with-matting",
        action="store_true",
        help="Auto-install AI video matting dependencies (opencv-python-headless, numpy, pillow, rembg, onnxruntime).",
    )
    parser.add_argument(
        "--mcp-config",
        default=None,
        help="Optional path to an MCP JSON config file (e.g. ~/.cursor/mcp.json) to register the server automatically.",
    )
    args = parser.parse_args()

    src_skill = HERE / "shortvideo-toolkit"
    if not (src_skill / "SKILL.md").is_file():
        print(f"[ERROR] Skill source not found: {src_skill}")
        return 1

    target_root = Path(args.target).expanduser().resolve() if args.target else (Path.home() / ".gemini" / "config" / "skills")
    target_skill = target_root / "shortvideo-toolkit"
    target_root.mkdir(parents=True, exist_ok=True)

    # Copy SKILL.md + self-contained runtime scripts so the installed Skill is fully portable
    if target_skill.exists():
        shutil.rmtree(target_skill)
    target_skill.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_skill / "SKILL.md", target_skill / "SKILL.md")
    shutil.copy2(HERE / "mcp_server.py", target_skill / "mcp_server.py")
    shutil.copy2(HERE / "cli.py", target_skill / "cli.py")
    shutil.copytree(HERE / "toolkit", target_skill / "toolkit", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"[OK] Skill & standalone runtime installed to: {target_skill}")

    if args.with_pillow and not args.with_matting:
        _run_pip(["pillow"])
    if args.with_ytdlp:
        _run_pip(["yt-dlp"])
    if args.with_matting:
        _run_pip(["pillow", "numpy", "opencv-python-headless", "rembg", "onnxruntime"])

    installed_mcp = target_skill / "mcp_server.py"
    installed_cli = target_skill / "cli.py"

    if args.mcp_config:
        _register_mcp_config(Path(args.mcp_config), installed_mcp)

    if not _smoke_test_mcp(installed_mcp):
        return 1

    # Print environment doctor summary
    sys.path.insert(0, str(target_skill))
    from toolkit.common import check_environment  # noqa: E402
    env_info = check_environment()

    mcp_snippet = {
        "mcpServers": {
            "shortvideo-toolkit": {
                "command": sys.executable,
                "args": [str(installed_mcp)],
            }
        }
    }

    print("\n========================================")
    print("INSTALL_OK: shortvideo-toolkit Skill & MCP Server are ready!")
    print(f"SKILL_MD={target_skill / 'SKILL.md'}")
    print(f"MCP_SERVER={installed_mcp}")
    print(f"CLI_SCRIPT={installed_cli}")
    print(f"CAPABILITIES={json.dumps(env_info['capabilities'], ensure_ascii=False)}")
    if env_info["hints"]:
        print("\nOptional recommendations:")
        for h in env_info["hints"]:
            print(f"  - {h}")
    print("\nMCP Client JSON snippet (paste into Claude Desktop / Cursor / Antigravity / Windsurf):")
    print(json.dumps(mcp_snippet, ensure_ascii=False, indent=2))
    print("========================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
